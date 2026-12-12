"""The troop agent: a BDI mind that plays in a world kept by the manager.

Since 0.7.0 the manager is the referee: it moves the troops, counts their health and ammo
and decides what their shots hit. A troop sends **commands** (``.goto``, ``.shoot``...)
and receives **perceptions**; its body (``health``, ``ammo``, ``movement``,
``destinations``, ``fov_objects``) is a read-only copy of what the manager says.
"""

import asyncio
import json
import random
from collections import deque

import agentspeak as asp
from loguru import logger
from spade.message import Message
from spade.template import Template
from spade_bdi.bdi import BDIAgent

from pygomas.agents.inspection import MindTracer, mind
from pygomas.algorithms.jps import JPSAlgorithm
from pygomas.behaviours import CyclicBehaviour, OneShotBehaviour, PeriodicBehaviour
from pygomas.config import (  # noqa: F401  (CLASS_* re-exported: old imports)
    CLASS_ENGINEER,
    CLASS_FIELDOPS,
    CLASS_MEDIC,
    CLASS_NONE,
    CLASS_SOLDIER,
    Config,
    MAX_AMMO,
    MAX_HEALTH,
    MIN_AMMO,
    PACK_MEDICPACK,
    PACK_NONE,
    TEAM_ALLIED,
    TEAM_NONE,
)
from pygomas.map import TerrainMap
from pygomas.ontology import Action, Belief, Performative, Service
from pygomas.protocol import REPLY_TIMEOUT, parse_body, sent_by, sight
from pygomas.utils.mobile import Mobile
from pygomas.utils.sight import Sight
from pygomas.utils.threshold import Threshold
from pygomas.utils.vector import Vector3D
from .agent import AbstractAgent, LONG_RECEIVE_WAIT

DEFAULT_RADIUS = 20
ESCAPE_RADIUS = 50

# Seconds between INIT messages while the troop waits for the match to start
JOIN_RETRY = 2.0

ARG_TEAM = 0

# Troops started by one process read the same map: load it and build its path
# finder once. Both are only read after loading, so sharing them is safe.
_shared_maps = {}


def load_shared_map(map_name, map_path=None):
    """Return the (TerrainMap, JPSAlgorithm) of a map, loading it once per process."""
    key = (map_name, map_path)
    shared = _shared_maps.get(key)
    if shared is None:
        terrain = TerrainMap()
        terrain.load_map(map_name, Config(map_path))
        shared = (terrain, JPSAlgorithm(terrain.cost_terrain[:, :, 1]))
        _shared_maps[key] = shared
    return shared


def _vector(values):
    return Vector3D(x=float(values[0]), y=float(values[1]), z=float(values[2]))


def _tuple(v):
    return (v.x, v.y, v.z)


def _belief_args(args):
    return [tuple(a) if isinstance(a, list) else a for a in args]


class ReadOnlyBody(AttributeError):
    """Raised when a troop tries to change what only the manager decides."""


# More pending intentions and belief changes than this: the troop is behind (see
# apply_field_of_view)
MAX_BACKLOG = 10


class BDITroop(AbstractAgent, BDIAgent):
    def __init__(
        self,
        jid,
        passwd,
        asl,
        team=TEAM_NONE,
        map_path=None,
        manager_jid="cmanager@localhost",
        service_jid="cservice@localhost",
        velocity_value=3,
        *args,
        seed=None,
        **kwargs,
    ):
        AbstractAgent.__init__(self, jid, team=team, service_jid=service_jid)
        # Random numbers of this troop (ASL .shuffle, control points, escapes...). With a seed
        # each troop gets its own sequence, whatever the other troops do.
        self.rng = random.Random("{}:{}".format(seed, jid)) if seed is not None else random.Random()
        # The bdi.* events (BDI inspector of the web interface) cost time in every cycle:
        # off unless asked for with trace=True.
        kwargs.setdefault("trace", False)
        BDIAgent.__init__(self, jid=jid, password=passwd, asl=asl, **kwargs)
        self.pause_bdi()

        self.service_types = []

        # Variable used to store the AID of Manager
        self.manager = manager_jid
        self.service = service_jid
        self.map_path = map_path

        # The body, as the manager last described it (read-only: see the properties)
        self._health = MAX_HEALTH
        self._ammo = MAX_AMMO
        self._power = 0
        self._carrying = False
        self.movement = Mobile(velocity_value)
        self.velocity_value = velocity_value
        # Cells of the path the troop is walking (from the manager)
        self.destinations = deque()
        # List of objects in the agent's Field Of Vision (Sight objects)
        self.fov_objects = []
        # Game time of the last perception
        self.game_time = 0.0
        # The mind of the troop for the web viewer (traced only while somebody looks at it)
        self.mind_tracer = MindTracer(self)

        # Current aimed enemy
        self.aimed_agent = None  # Sight

        self.eclass = 0
        self.is_fighting = False
        self.is_escaping = False

        self.soldiers_count = 0
        self.medics_count = 0
        self.engineers_count = 0
        self.fieldops_count = 0
        self.team_count = 0

        # Limits of some variables (to trigger some events)
        self.threshold = Threshold()

        # Current Map (read it to plan; the manager decides where troops can walk)
        self.map = None  # TerrainMap
        self.path_finder = None

        # Requests to the service agent made so far (each one has its own thread)
        self.service_requests = 0

        # Commands for the manager, sent in order by CommandSenderBehaviour
        self._commands = asyncio.Queue()
        self.perceptions = 0

    # ------------------------------------------------------------------ the body (read-only)

    @property
    def health(self):
        """Current health, as the manager says. Troops cannot change it."""
        return self._health

    @health.setter
    def health(self, value):
        raise ReadOnlyBody("the health of a troop is decided by the manager")

    @property
    def ammo(self):
        """Current ammunition, as the manager says. Troops cannot change it."""
        return self._ammo

    @ammo.setter
    def ammo(self, value):
        raise ReadOnlyBody("the ammo of a troop is decided by the manager")

    @property
    def power(self):
        """Power to drop packs, as the manager says."""
        return self._power

    @property
    def is_objective_carried(self):
        """Whether this troop carries the flag."""
        return self._carrying

    def get_health(self):
        return self._health

    def get_ammo(self):
        return self._ammo

    def get_power(self):
        return self._power

    # ------------------------------------------------------------------ commands

    def command(self, cmd, **args):
        """Send a command to the manager (it decides what happens). Returns at once."""
        if self.is_alive():
            self._commands.put_nowait(dict(args, cmd=cmd))

    def goto(self, x, y, z):
        """Walk to (x, y, z): the manager finds the path and moves the troop."""
        self.command("goto", x=float(x), y=float(y), z=float(z))

    def stop_moving(self):
        self.command("stop")

    def look_at(self, x, y, z):
        self.command("look_at", x=float(x), y=float(y), z=float(z))

    def turn(self, angle):
        self.command("turn", angle=float(angle))

    def shoot(self, shots, x, y, z):
        """Shoot at (x, y, z). False if the troop has no ammo left (as far as it knows)."""
        if self._ammo <= MIN_AMMO:
            return False
        shots = min(self.threshold.get_shot(), int(shots))
        logger.info("{} shot!".format(self.name))
        self.command("shoot", shots=shots, x=float(x), y=float(y), z=float(z))
        return True

    def drop_packs(self):
        """Drop the packs of this troop's class (medics: medic packs, field ops: ammo)."""
        self.command("drop")

    class CommandSenderBehaviour(CyclicBehaviour):
        async def run(self):
            # Wake up now and then: SPADE waits for running behaviours when it stops an
            # agent, and Ctrl+C took 5 s while this one waited for a command.
            try:
                command = await asyncio.wait_for(self.agent._commands.get(), timeout=0.5)
            except asyncio.TimeoutError:
                return
            msg = Message(to=self.agent.manager)
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.COMMAND))
            msg.body = json.dumps(command)
            await self.send(msg)

    # ------------------------------------------------------------------ ASL actions

    def add_custom_actions(self, actions):
        @actions.add_function(".create_control_points", (tuple, float, int))
        def _create_control_points(center, radius, n):
            """
            Calculates an array of positions for patrolling.
            When this action is called, it creates an array of n random positions.
            Expects args to be [x,y,z],radius and number of points
            """
            center_x = int(center[0])
            center_z = int(center[2])
            radius = int(radius)
            possible_positions = [
                (i, 0, j)
                for i in range(center_x - radius, center_x + radius)
                for j in range(center_z - radius, center_z + radius)
                if self.map.can_walk(i, j)
            ]
            control_points = self.rng.sample(possible_positions, n)
            logger.info("[{}] Control points: {}".format(self.jid.local, control_points))
            return tuple(control_points)

        @actions.add_function(".shuffle", (tuple))
        def _shuffle(a_tuple):
            """Randomly shuffle a tuple"""
            a_list = list(a_tuple)
            self.rng.shuffle(a_list)
            return tuple(a_list)

        @actions.add_function(".random_shift", (tuple))
        def _random_shift(a_tuple):
            """Randomly shift a tuple"""
            rotated = deque(a_tuple)
            rotated.rotate(self.rng.randint(-10, 10))
            return tuple(rotated)

        @actions.add(".goto", 1)
        def _goto(agent, term, intention):
            """Go to (x, y, z). The manager finds the path; target_reached(...) is added
            when the troop arrives."""
            args = asp.grounded(term.args, intention.scope)
            self.goto(args[0][0], args[0][1], args[0][2])
            yield

        @actions.add(".shoot", 2)
        def _shoot(agent, term, intention):
            """Shoot ``shots`` shots at (x, y, z). The manager decides what they hit."""
            args = asp.grounded(term.args, intention.scope)
            self.shoot(args[0], args[1][0], args[1][1], args[1][2])
            yield

        @actions.add(".register_service", 1)
        def _register_service(agent, term, intention):
            """Register the service specified by <service>."""
            args = asp.grounded(term.args, intention.scope)
            self.register_service(str(args[0]))
            yield

        @actions.add(".get_service", 1)
        def _get_service(agent, term, intention):
            """Ask the service agent which troops of our team offer <service>."""
            args = asp.grounded(term.args, intention.scope)
            service = str(args[0])
            self.request_service(service, belief=service)
            yield

        @actions.add(".get_medics", 0)
        def _get_medics(agent, term, intention):
            """Ask the service agent for the medics of our team."""
            self.request_service(Service.MEDIC, Belief.MY_MEDICS, count_attr="medics_count")
            yield

        @actions.add(".get_fieldops", 0)
        def _get_fieldops(agent, term, intention):
            """Ask the service agent for the field ops of our team."""
            self.request_service(Service.AMMO, Belief.MY_FIELDOPS, count_attr="fieldops_count")
            yield

        @actions.add(".get_backups", 0)
        def _get_backups(agent, term, intention):
            """Ask the service agent for the soldiers of our team."""
            self.request_service(Service.BACKUP, Belief.MY_BACKUPS, count_attr="soldiers_count")
            yield

        @actions.add(".look_at", 1)
        def _look_at(agent, term, intention):
            """Look at a point (x, y, z)."""
            args = asp.grounded(term.args, intention.scope)
            self.look_at(args[0][0], args[0][1], args[0][2])
            yield

        @actions.add(".turn", 1)
        def _turn(agent, term, intention):
            """Turn the heading by an angle in radians (from -pi to pi)."""
            args = asp.grounded(term.args, intention.scope)
            self.turn(args[0])
            yield

        @actions.add(".stop", 0)
        def _stop(agent, term, intention):
            """Stop walking."""
            self.stop_moving()
            yield

        @actions.add_function(".delete", (int, tuple))
        def _delete(index, tuple_):
            if index == 0:
                return tuple_[1:]
            elif index == len(tuple_) - 1:
                return tuple_[:index]
            else:
                return tuple_[0:index] + tuple_[index + 1 :]

        super().add_custom_actions(actions)

    # ------------------------------------------------------------------ lifecycle

    async def start(self, auto_register=True, **kwargs):
        # Send a welcome message, and wait for the beginning of match
        self.join_behaviour = self.CreateBasicTroopBehaviour(period=JOIN_RETRY)
        self.add_behaviour(self.join_behaviour)

        for performative, behaviour in (
            (Performative.INIT, self.InitResponderBehaviour()),
            (Performative.OBJECTIVE, self.ObjectiveBehaviour()),
            (Performative.PERCEPTION, self.PerceptionBehaviour()),
            (Performative.GAME, self.GameFinishedBehaviour()),
            (Performative.INSPECT, self.InspectBehaviour()),
        ):
            t = Template()
            t.set_metadata(str(Performative.PERFORMATIVE), str(performative))
            self.add_behaviour(behaviour, t)
        self.add_behaviour(self.CommandSenderBehaviour())

        await super().start(auto_register, **kwargs)

    class CreateBasicTroopBehaviour(PeriodicBehaviour):
        """Register the services and send INIT to the manager until the match starts.

        Messages to an agent that is not connected yet are lost, so a troop started
        before the manager (or its service agent) would wait forever: it repeats both
        every ``JOIN_RETRY`` seconds until the manager sends the map. Repeats are
        ignored by the manager and the service agent.
        """

        async def run(self):
            if self.agent.service_types is not None:
                for service in self.agent.service_types:
                    self.agent.register_service(str(service))
            if self.agent.team == TEAM_ALLIED:
                self.agent.register_service("allied")
            else:
                self.agent.register_service("axis")

            msg = Message(to=self.agent.manager)
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INIT))
            msg.body = json.dumps(
                {
                    Belief.NAME: self.agent.name,
                    Action.TYPE: str(self.agent.eclass),
                    Belief.TEAM: str(self.agent.team),
                }
            )
            logger.trace(f"Sending init message: {msg}")
            await self.send(msg)

    class InitResponderBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if not self.agent.from_manager(msg):
                return
            content = parse_body(msg, Action.MAP)
            if content:
                self.agent.join_behaviour.kill()
                logger.info("[" + self.agent.name + "]: Beginning to fight")
                self.agent.map, self.agent.path_finder = load_shared_map(
                    content[Action.MAP], self.agent.map_path
                )
                self.agent.movement.set_size(
                    self.agent.map.get_size_x(), self.agent.map.get_size_z()
                )
                self.kill()

    class ObjectiveBehaviour(CyclicBehaviour):
        """The match starts: the initial beliefs of the game mode and the first perception."""

        async def run(self):
            logger.info("{} waiting for objective.".format(self.agent.name))
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if not self.agent.from_manager(msg):
                return
            content = parse_body(msg, "beliefs", "perception")
            if content is None:
                return
            agent = self.agent
            if agent.bdi is not None:
                agent.bdi.set_belief(Belief.NAME, agent.name)
                agent.bdi.set_belief(Belief.TEAM, agent.team)
                agent.bdi.set_belief(Belief.CLASS, agent.eclass)
                agent.bdi.set_belief(Belief.THRESHOLD_HEALTH, agent.threshold.health)
                agent.bdi.set_belief(Belief.THRESHOLD_AMMO, agent.threshold.ammo)
                agent.bdi.set_belief(Belief.THRESHOLD_AIM, agent.threshold.aim)
                agent.bdi.set_belief(Belief.THRESHOLD_SHOTS, agent.threshold.shot)
            agent.apply_perception(content["perception"], initial=True)
            if agent.bdi is not None:
                # The mode's beliefs last: flag(F) starts the plans of the default ASL
                for name, value in content["beliefs"].items():
                    value = tuple(value) if isinstance(value, list) else value
                    agent.bdi.set_belief(name, value)
            logger.info(
                "Team: {}, agent: {}, has its objective: {}".format(
                    agent.team, agent.name, content["beliefs"]
                )
            )
            agent.resume_bdi()
            self.kill()

    class PerceptionBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if not self.agent.from_manager(msg):
                return
            perception = parse_body(msg, "body", "fov", "events")
            # A perception is the whole state of the troop: if more arrived while it was
            # busy, only the newest one matters (with the events of all of them). Reading
            # them one by one, a slow troop (hundreds of troops in a process) fell further
            # and further behind, reacting to what happened a minute ago.
            events = list(perception["events"]) if perception is not None else []
            while self.mailbox_size() > 0:
                newer = await self.receive(timeout=0)
                if not self.agent.from_manager(newer):
                    continue
                newer = parse_body(newer, "body", "fov", "events")
                if newer is not None:
                    events += newer["events"]
                    perception = newer
            if perception is not None:
                perception["events"] = events
                await self.agent.process_perception(perception)

    class InspectBehaviour(CyclicBehaviour):
        """Answer the manager with the BDI state of the troop (the web viewer shows it)."""

        async def run(self):
            msg = await self.receive(timeout=2)
            tracer = self.agent.mind_tracer
            if msg is None:
                tracer.idle()
                return
            if not self.agent.from_manager(msg):
                return
            content = parse_body(msg)
            if content is None:
                return
            try:
                since = int(content.get("since", 0))
            except (TypeError, ValueError):
                since = 0
            data = mind(self.agent, since=since, plans=bool(content.get("plans", True)))
            reply = Message(to=str(msg.sender), thread=msg.thread)
            reply.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INSPECTION))
            reply.body = json.dumps(data, separators=(",", ":"), default=str)
            await self.send(reply)

    class GameFinishedBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if self.agent.from_manager(msg):
                logger.info("[" + self.agent.name + "]: Bye!")
                await self.agent.die()
                self.kill()

    async def die(self):
        if not self.is_alive():
            return
        if self.perceptions:
            logger.info("[{}] {} perceptions received".format(self.name, self.perceptions))
        await super().die()

    # ------------------------------------------------------------------ perceptions

    async def process_perception(self, perception):
        if self.apply_perception(perception):
            logger.success(self.name + ": DEAD!!")
            await self.die()

    def apply_perception(self, perception, initial=False):
        """Update the body and the beliefs from a perception of the manager.

        Returns True if the troop died. Beliefs are only set when they change (except the
        field of view, perceived again every time).
        """
        self.perceptions += 1
        self.game_time = float(perception.get("t", self.game_time))
        body = perception["body"]
        movement = self.movement

        changes = []
        for attr, belief in (
            ("position", Belief.POSITION),
            ("velocity", Belief.VELOCITY),
            ("heading", Belief.HEADING),
        ):
            value = _vector(body[attr])
            if initial or getattr(movement, attr) != value:
                setattr(movement, attr, value)
                changes.append((belief, _tuple(value)))
        destination = body.get("destination")
        movement.destination = _vector(destination) if destination else Vector3D(movement.position)
        self.destinations = deque(tuple(c) for c in body.get("path", []))

        health, ammo = int(body["health"]), int(body["ammo"])
        if initial or health != self._health:
            self._health = health
            changes.append((Belief.HEALTH, health))
        if initial or ammo != self._ammo:
            self._ammo = ammo
            changes.append((Belief.AMMO, ammo))
        self._power = int(body.get("power", self._power))
        self._carrying = bool(body.get("carrying", False))

        if self.bdi is not None:
            for belief, value in changes:
                self.bdi.set_belief(belief, value)

        died = False
        for event in perception["events"]:
            died = self.apply_event(event) or died
        self.apply_field_of_view(perception["fov"])
        return died

    def apply_event(self, event):
        """React to one event of a perception. Returns True if it is the troop's death."""
        kind = event.get("kind")
        if kind == "hit":
            logger.info(
                "Agent {} has been hit by a shot! Loses {} health points ({}).".format(
                    self.name, event.get("damage"), self._health
                )
            )
            self.perform_injury_action()
            return False
        if kind == "died":
            return True
        if self.bdi is None:
            return False
        bdi = self.bdi
        if kind == "destination":
            bdi.set_belief(Belief.DESTINATION, tuple(event["position"]))
        elif kind == "target_reached":
            bdi.set_belief(Belief.TARGET_REACHED, tuple(event["position"]))
        elif kind == "pack_taken":
            service = Service.MEDIC if event.get("type") == PACK_MEDICPACK else Service.AMMO
            bdi.set_belief(Belief.PACK_TAKEN, service, int(event.get("qty", 0)))
        elif kind == "belief":
            bdi.set_belief(str(event["name"]), *_belief_args(event.get("args", [])))
        elif kind == "belief_removed":
            bdi.remove_belief(str(event["name"]), *_belief_args(event.get("args", [])))
        return False

    def apply_field_of_view(self, fovs):
        """Turn the field of view into ``fov_objects`` and the ``*_in_fov`` beliefs."""
        self.fov_objects = []
        # enemies first: their changes are handled before the (many) changes of friends
        seen = {Belief.ENEMIES_IN_FOV: [], Belief.PACKS_IN_FOV: [], Belief.FRIENDS_IN_FOV: []}
        for idx, entry in enumerate(fovs or []):
            obj = sight(entry)
            s = Sight()
            s.sight_id = idx
            s.team = int(obj["team"])
            s.type = int(obj["type"])
            s.angle = float(obj["angle"])
            s.distance = float(obj["distance"])
            s.health = int(obj["health"])
            s.position.x = float(obj["x"])
            s.position.y = float(obj["y"])
            s.position.z = float(obj["z"])
            self.fov_objects.append(s)
            # Packs are packs, whoever dropped them (0.6 classified the pack of a team as a
            # friend or an enemy, so the default soldier shot at enemy packs).
            if s.type >= PACK_NONE:
                belief = Belief.PACKS_IN_FOV
            elif s.team == self.team:
                belief = Belief.FRIENDS_IN_FOV
            else:
                belief = Belief.ENEMIES_IN_FOV
            position = (s.position.x, s.position.y, s.position.z)
            seen[belief].append((idx, s.type, s.angle, s.distance, s.health, position))
        if not self.fov_objects:
            self.aimed_agent = None
        if self.bdi is not None:
            # Enemies are perceived again every time (their + plans run on each perception:
            # the soldiers keep shooting at an enemy that stands still). Friends and packs
            # change only when they change: in a crowd, perceiving again a hundred friends
            # ten times per second was most of the work of a troop.
            # A troop that has not yet finished what the previous perceptions asked (e.g. a
            # .shoot per enemy, every time) is not given the same enemies again, only the
            # new ones: else the work piles up and it shoots at enemies long gone.
            again = self.reasoning_backlog() <= MAX_BACKLOG
            for belief, values in seen.items():
                if belief == Belief.ENEMIES_IN_FOV and again:
                    self.perceive(belief, values)
                else:
                    self.bdi.set_beliefs(belief, values)

    def reasoning_backlog(self):
        """Intentions and belief changes the BDI reasoning of the troop has not handled yet."""
        agent = getattr(self, "bdi_agent", None)
        if agent is None:
            return 0
        return len(getattr(agent, "intentions", ())) + len(getattr(self, "bdi_intention_buffer", ()))

    def perceive(self, name, values):
        """Replace the beliefs ``name`` with one belief per value, perceived again.

        Every value is removed and added again, so the ``+name(...)`` plans run for each
        visible object on every perception, even when it did not change; objects no longer
        visible are removed. ``set_belief`` cannot be used for this: it keeps a single
        belief per name.
        """
        self.bdi.set_beliefs(name, [])
        if values:
            self.bdi.set_beliefs(name, values)

    # ------------------------------------------------------------------ messages

    def from_manager(self, msg):
        """Whether ``msg`` was sent by the manager (other senders are logged and ignored)."""
        if msg is None:
            return False
        if sent_by(msg, self.manager):
            return True
        logger.warning(
            "{} ignores a {} message from {}".format(
                self.name, msg.get_metadata(str(Performative.PERFORMATIVE)), msg.sender
            )
        )
        return False

    def request_service(self, service, belief, count_attr=None):
        """Ask the service agent which troops of our team offer ``service``.

        The answer (a list of JIDs) becomes the belief ``belief`` (empty if the service agent
        does not answer within ``REPLY_TIMEOUT``) and, if given, its length is stored in the
        attribute ``count_attr``. Each request has its own thread, so two requests running
        at the same time never take each other's answer.
        """
        self.service_requests += 1
        thread = "{}#svc{}".format(self.jid.local, self.service_requests)

        class ServiceRequestBehaviour(OneShotBehaviour):
            async def run(self):
                agent = self.agent
                if not agent.is_alive():
                    return
                msg = Message(to=agent.service_jid, thread=thread)
                msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.GET))
                msg.body = json.dumps({Belief.NAME: service, Belief.TEAM: agent.team})
                await self.send(msg)
                names = []
                reply = await self.receive(timeout=REPLY_TIMEOUT)
                if reply is None:
                    logger.warning("{}: no answer for the {} service".format(agent.name, service))
                elif sent_by(reply, agent.service_jid):
                    names = [str(name) for name in parse_body(reply, kind=list) or []]
                logger.info(
                    "{} got {} troops that offer {} service: {}".format(
                        agent.name, len(names), service, names
                    )
                )
                if count_attr is not None:
                    setattr(agent, count_attr, len(names))
                agent.bdi.set_belief(belief, tuple(names))

        self.add_behaviour(ServiceRequestBehaviour(), Template(thread=thread))

    # ------------------------------------------------------------------ helpers

    def add_service_type(self, service_list):
        """Add a type of service to offer (repeated services are ignored)."""
        if not self.service_types:
            self.service_types = []
        if service_list.lower() not in self.service_types:
            self.service_types.append(service_list.lower())

    def check_static_position(self, x=None, z=None):
        """Whether (x, z) (default: the troop's position) is walkable on the map."""
        if x is None:
            x = self.movement.position.x
        if z is None:
            z = self.movement.position.z
        return self.map.can_walk(int(x), int(z))

    def have_agent_to_shot(self):
        """Whether an enemy is aimed (``aimed_agent``)."""
        return self.aimed_agent is not None

    # Methods to overload

    def generate_escape_position(self):
        """Walk to a random walkable point at most ``ESCAPE_RADIUS`` away.

        It's very useful to overload this method.
        """
        for _ in range(100):
            destination = self.movement.calculate_new_destination(
                radius_x=ESCAPE_RADIUS, radius_y=ESCAPE_RADIUS, rng=self.rng
            )
            if self.check_static_position(destination.x, destination.z):
                self.goto(destination.x, destination.y, destination.z)
                return destination
        logger.warning("{}: could not find an escape position".format(self.name))
        return None

    def perform_escape_action(self):
        """Called before escaping. By default it forgets the aimed enemy."""
        self.aimed_agent = None

    def perform_injury_action(self):
        """Called every time the troop is hit by a shot. Useful to overload."""

    def get_agent_to_aim(self):
        """Aim the first enemy in the field of view (``aimed_agent``). True if any.

        It's very useful to overload this method.
        """
        for tracked_object in self.fov_objects:
            if tracked_object.get_type() >= PACK_NONE:
                continue
            if self.team == tracked_object.get_team():
                continue
            self.aimed_agent = tracked_object
            return True
        self.aimed_agent = None
        return False

    def perform_aim_action(self):
        """Look at the aimed enemy (if any)."""
        if self.aimed_agent is not None:
            p = self.aimed_agent.position
            self.look_at(p.x, p.y, p.z)

    def perform_look_action(self):
        """Called after each perception of the field of view. Useful to overload."""
