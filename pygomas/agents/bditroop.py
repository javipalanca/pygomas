import json
import random
import time
from collections import deque

import agentspeak as asp
from loguru import logger
from numpy import arctan2, cos, sin
from pygomas.behaviours import OneShotBehaviour, PeriodicBehaviour, CyclicBehaviour
from spade.message import Message
from spade.template import Template
from spade_bdi.bdi import BDIAgent

from pygomas.algorithms.jps import JPSAlgorithm
from pygomas.config import (
    Config,
    MIN_POWER,
    MAX_POWER,
    POWER_UNIT,
    MIN_STAMINA,
    MAX_STAMINA,
    STAMINA_UNIT,
    MIN_AMMO,
    MAX_AMMO,
    MIN_HEALTH,
    MAX_HEALTH,
    TEAM_NONE,
    TEAM_ALLIED,
    TEAM_AXIS,
    PRECISION_Z,
    PRECISION_X,
)
from pygomas.map import TerrainMap
from pygomas.ontology import Action, Belief, Performative, Service
from pygomas.protocol import REPLY_TIMEOUT, parse_body, sent_by
from pygomas.packs.pack import PACK_MEDICPACK, PACK_AMMOPACK, PACK_OBJPACK, PACK_NONE
from pygomas.utils.mobile import Mobile
from pygomas.utils.sight import Sight
from pygomas.utils.threshold import Threshold
from pygomas.utils.vector import Vector3D
from .agent import AbstractAgent, LONG_RECEIVE_WAIT

DEFAULT_RADIUS = 20
ESCAPE_RADIUS = 50

INTERVAL_TO_MOVE = 0.05
# Seconds without an answer to DATA before sending it again
DATA_REPLY_TIMEOUT = 1.0
# Seconds between INIT messages while the troop waits for the match to start
JOIN_RETRY = 2.0

ARG_TEAM = 0

from pygomas.config import (  # noqa: E402,F401  (re-exported: old imports)
    CLASS_NONE,
    CLASS_SOLDIER,
    CLASS_MEDIC,
    CLASS_ENGINEER,
    CLASS_FIELDOPS,
)

MV_OK = 0
MV_CANNOT_GET_POSITION = 1
MV_ALREADY_IN_DEST = 2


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
        **kwargs,
    ):
        AbstractAgent.__init__(self, jid, team=team, service_jid=service_jid)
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

        # Variable indicating if this agent is carrying the objective pack (flag)
        self.is_objective_carried = False

        # List of objects in the agent's Field Of Vision
        self.fov_objects = []

        # Current aimed enemy
        self.aimed_agent = None  # Sight

        self.eclass = 0
        self.health = 0
        self.protection = 0
        self.stamina = 0
        self.power = 0
        self.ammo = 0

        # Variable indicating if agent is fighting at this moment
        self.is_fighting = False

        # Variable indicating if agent is escaping at this moment
        self.is_escaping = False

        # Current position, direction, and so on...
        self.movement = Mobile()
        self.velocity_value = velocity_value

        self.soldiers_count = 0
        self.medics_count = 0
        self.engineers_count = 0
        self.fieldops_count = 0
        self.team_count = 0

        # Limits of some variables (to trigger some events)
        self.threshold = Threshold()

        # Current Map
        self.map = None  # TerrainMap

        # Destination Queue
        self.destinations = deque()

        # Requests to the service agent made so far (each one has its own thread)
        self.service_requests = 0

        # DATA request in flight (its thread) and when it was sent
        self.data_seq = 0
        self.data_pending = None
        self.data_sent_at = 0.0
        # Load figures: answers received, their total and worst round trip, requests resent
        self.data_answers = 0
        self.data_rtt_total = 0.0
        self.data_rtt_max = 0.0
        self.data_resent = 0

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

            possible_positions = []

            for i in range(center_x - radius, center_x + radius):
                for j in range(center_z - radius, center_z + radius):
                    if self.map.can_walk(i, j):
                        possible_positions.append((i, 0, j))

            control_points = random.sample(possible_positions, n)

            logger.info(
                "[{}] Control points: {}".format(self.jid.local, control_points)
            )
            return tuple(control_points)

        @actions.add_function(".shuffle", (tuple))
        def _shuffle(a_tuple):
            """
            Randomly shuffle a tuple
            """
            a_list = [i for i in a_tuple]
            random.shuffle(a_list)
            return tuple(a_list)

        @actions.add_function(".random_shift", (tuple))
        def _random_shift(a_tuple):
            """
            Randomly shift a tuple
            """
            rotated = deque(a_tuple)
            rotated.rotate(random.randint(-10, 10))
            return tuple(rotated)

        @actions.add(".goto", 1)
        def _goto(agent, term, intention):
            """Sets the PyGomas destination. Expects args to be (x,y,z)"""
            args = asp.grounded(term.args, intention.scope)
            self.movement.destination.x = args[0][0]
            self.movement.destination.y = args[0][1]
            self.movement.destination.z = args[0][2]
            start = (self.movement.position.x, self.movement.position.z)
            end = (self.movement.destination.x, self.movement.destination.z)

            if self.check_static_position(x=end[0], z=end[1]):
                path = self.path_finder.get_path(start, end)
                if path:
                    self.destinations = deque(path)
                    x, z = path[0]
                    self.movement.calculate_new_orientation(Vector3D(x=x, y=0, z=z))
                    self.bdi.set_belief(
                        Belief.DESTINATION, tuple((args[0][0], args[0][1], args[0][2]))
                    )
                    self.bdi.set_belief(
                        Belief.VELOCITY,
                        tuple(
                            (
                                self.movement.velocity.x,
                                self.movement.velocity.y,
                                self.movement.velocity.z,
                            )
                        ),
                    )
                    self.bdi.set_belief(
                        Belief.HEADING,
                        tuple(
                            (
                                self.movement.heading.x,
                                self.movement.heading.y,
                                self.movement.heading.z,
                            )
                        ),
                    )
                else:
                    self.destinations = deque()
                    self.movement.destination.x = self.movement.position.x
                    self.movement.destination.y = self.movement.position.y
                    self.movement.destination.z = self.movement.position.z
            else:
                logger.warning(f"[{self.jid.local}] goto: can't walk to {end}")
            yield

        @actions.add(".shoot", 2)
        def _shoot(agent, term, intention):
            """
            The agent shoots in the direction at which he is aiming.

            This method sends a FIPA INFORM message to Manager.
            Once message is sent, the variable ammo is decremented.

            :param shot_num: number of shots
            :param X,Y,Z: position at which to shoot
            :type shot_num: int
            :type X,Y,Z: list of float
            :returns True (shot done) | False (cannot shoot, has no ammo)
            :rtype bool
            """
            args = asp.grounded(term.args, intention.scope)

            shot_num = args[0]
            victim_x = args[1][0]
            victim_y = args[1][1]
            victim_z = args[1][2]

            class ShootBehaviour(OneShotBehaviour):
                async def run(self):
                    if self.agent.ammo <= MIN_AMMO:
                        return False

                    shots = min(self.agent.threshold.get_shot(), shot_num)
                    # Fill the REQUEST message
                    msg = Message()
                    msg.to = self.agent.manager
                    msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.SHOOT))
                    content = {
                        Belief.NAME: self.agent.name,
                        Action.AIM: self.agent.threshold.get_aim(),
                        Action.SHOTS: shots,
                        Action.X: victim_x,
                        Action.Y: victim_y,
                        Action.Z: victim_z,
                    }
                    logger.info("{} shot!".format(content[Belief.NAME]))
                    msg.body = json.dumps(content)
                    if self.agent.is_alive():
                        await self.send(msg)

                    self.agent.decrease_ammo(shots)
                    return True

            b = ShootBehaviour()
            self.add_behaviour(b)
            yield

        @actions.add(".register_service", 1)
        def _register_service(agent, term, intention):
            """Register the service specified by <service>.

            :param service: service to register
            :type service: str

            """
            args = asp.grounded(term.args, intention.scope)
            service = str(args[0])
            self.register_service(service)
            yield

        @actions.add(".get_service", 1)
        def _get_service(agent, term, intention):
            """Request for troop agents that offer the service specified by
            <service>. This action sends a FIPA REQUEST
            message to the service agent asking for those who offer the
            <service> service.

            :param service: service requested
            :type service: str

            """
            args = asp.grounded(term.args, intention.scope)
            service = str(args[0])
            self.request_service(service, belief=service)
            yield

        @actions.add(".get_medics", 0)
        def _get_medics(agent, term, intention):
            """Request for medic agents. This action sends a FIPA REQUEST
            message to the service agent asking for those who offer the
            Medic service.
            """
            self.request_service(Service.MEDIC, Belief.MY_MEDICS, count_attr="medics_count")
            yield

        @actions.add(".get_fieldops", 0)
        def _get_fieldops(agent, term, intention):
            """Request for fieldop agents. This action sends a FIPA REQUEST
            message to the service agent asking for those who offer the
            Ammo service.
            """
            self.request_service(Service.AMMO, Belief.MY_FIELDOPS, count_attr="fieldops_count")
            yield

        @actions.add(".get_backups", 0)
        def _get_backups(agent, term, intention):
            """Request for backup agents. This action sends a FIPA REQUEST
            message to the service agent asking for those who offer the
            Backup service.
            """
            self.request_service(Service.BACKUP, Belief.MY_BACKUPS, count_attr="soldiers_count")
            yield

        @actions.add(".look_at", 1)
        def _look_at(agent, term, intention):
            """
            Look at a point.

            :param position: Point to look at.
            :type position: tuple (x,y,z)

            """

            args = asp.grounded(term.args, intention.scope)
            point = args[0]

            point_x = point[0]
            point_z = point[2]

            look_at_z, look_at_x = (
                point_z - self.movement.position.z,
                point_x - self.movement.position.x,
            )

            self.movement.heading = Vector3D(x=look_at_x, y=0, z=look_at_z)
            self.movement.heading.normalize()
            self.bdi.set_belief(
                Belief.HEADING,
                tuple(
                    (
                        self.movement.heading.x,
                        self.movement.heading.y,
                        self.movement.heading.z,
                    )
                ),
            )
            yield

        @actions.add(".turn", 1)
        def _turn(agent, term, intention):
            """
            Turns an agent orientation given an angle.

            :param angle: angle to turn, in radians.
            :type angle: float (from -pi to pi)

            """

            args = asp.grounded(term.args, intention.scope)
            angle = args[0]
            z = self.movement.heading.z
            x = self.movement.heading.x
            if z == 0 and x == 0:
                self.movement.heading.z = random.random()
                self.movement.heading.x = random.random()
            atan_angle = arctan2(z, x)
            atan_angle += angle
            norm = self.movement.heading.length()
            self.movement.heading.x = norm * cos(atan_angle)
            self.movement.heading.z = norm * sin(atan_angle)
            self.bdi.set_belief(
                Belief.HEADING,
                tuple(
                    (
                        self.movement.heading.x,
                        self.movement.heading.y,
                        self.movement.heading.z,
                    )
                ),
            )
            yield

        @actions.add(".stop", 0)
        def _stop(agent, term, intention):
            """Stops the PyGomas agent."""
            self.destinations = deque()
            self.movement.destination.x = self.movement.position.x
            self.movement.destination.y = self.movement.position.y
            self.movement.destination.z = self.movement.position.z
            yield

        @actions.add_function(
            ".delete",
            (
                int,
                tuple,
            ),
        )
        def _delete(index, tuple_):
            if index == 0:
                return tuple_[1:]
            elif index == len(tuple_) - 1:
                return tuple_[:index]
            else:
                return tuple_[0:index] + tuple_[index + 1 :]

        super().add_custom_actions(actions)

    async def start(self, auto_register=True, **kwargs):
        self.health = MAX_HEALTH
        self.protection = 25
        self.stamina = MAX_STAMINA
        self.power = MAX_POWER
        self.ammo = MAX_AMMO

        # Send a welcome message, and wait for the beginning of match
        self.join_behaviour = self.CreateBasicTroopBehaviour(period=JOIN_RETRY)
        self.add_behaviour(self.join_behaviour)

        # Behaviour to get the objective of the game, to create the corresponding task
        t = Template()
        t.set_metadata(str(Performative.PERFORMATIVE), str(Performative.OBJECTIVE))
        self.add_behaviour(self.ObjectiveBehaviour(), t)

        t = Template()
        t.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INIT))
        self.add_behaviour(self.InitResponderBehaviour(), t)

        # Behaviour to listen to manager if game has finished
        t = Template()
        t.set_metadata(str(Performative.PERFORMATIVE), str(Performative.GAME))
        self.add_behaviour(self.GameFinishedBehaviour(), t)

        # Behaviour to handle Shot messages
        t = Template()
        t.set_metadata(str(Performative.PERFORMATIVE), str(Performative.SHOOT))
        self.add_behaviour(self.ShootResponderBehaviour(period=0), t)

        # Behaviours to inform manager our position, status, and so on, and get its answers
        self.add_behaviour(self.DataFromTroopBehaviour(period=INTERVAL_TO_MOVE))
        t = Template()
        t.set_metadata(str(Performative.PERFORMATIVE), str(Performative.DATA))
        self.add_behaviour(self.DataReplyBehaviour(), t)

        # Behaviour to increment inner variables (Power, Stamina and Health Bars)
        # self.agent.Launch_BarsAddOn_InnerBehaviour()
        self.add_behaviour(self.RestoreBehaviour(period=1))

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

    class MoveBehaviour(PeriodicBehaviour):
        async def run(self):
            if len(self.agent.destinations) > 0:
                absx = abs(
                    self.agent.destinations[0][0] - self.agent.movement.position.x
                )
                absz = abs(
                    self.agent.destinations[0][1] - self.agent.movement.position.z
                )
                if (absx < PRECISION_X) and (absz < PRECISION_Z):
                    x, z = self.agent.destinations.popleft()
                    self.agent.movement.position = Vector3D(x=x, y=0, z=z)
                    self.agent.bdi.set_belief(
                        Belief.POSITION,
                        tuple(
                            (
                                self.agent.movement.position.x,
                                self.agent.movement.position.y,
                                self.agent.movement.position.z,
                            )
                        ),
                    )

                    if len(self.agent.destinations) == 0:
                        self.agent.bdi.set_belief(
                            Belief.TARGET_REACHED,
                            tuple(
                                (
                                    self.agent.movement.destination.x,
                                    self.agent.movement.destination.y,
                                    self.agent.movement.destination.z,
                                )
                            ),
                        )
                    else:
                        x, z = self.agent.destinations[0]
                    self.agent.compare_orientation(x, z)
                else:
                    move_result = self.agent.move(INTERVAL_TO_MOVE)
                    if move_result == MV_CANNOT_GET_POSITION:
                        self.agent.escape_barrier()

    class InitResponderBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if not self.agent.from_manager(msg):
                return
            content = parse_body(msg, Action.MAP)
            if content:
                map_name = content[Action.MAP]
                self.agent.join_behaviour.kill()
                logger.info("[" + self.agent.name + "]: Beginning to fight")
                self.agent.map, self.agent.path_finder = load_shared_map(
                    map_name, self.agent.map_path
                )
                self.agent.movement = Mobile(self.agent.velocity_value)
                self.agent.movement.set_size(
                    self.agent.map.get_size_x(), self.agent.map.get_size_z()
                )
                self.agent.generate_spawn_position()

                t = Template()
                t.set_metadata(str(Performative.PERFORMATIVE), str(Performative.MOVE))
                self.agent.add_behaviour(
                    self.agent.MoveBehaviour(period=INTERVAL_TO_MOVE), t
                )

                self.kill()
                self.agent.resume_bdi()

    # Behaviour to get the objective of the game, to create the corresponding task
    class ObjectiveBehaviour(CyclicBehaviour):
        async def run(self):
            logger.info("{} waiting for objective.".format(self.agent.name))
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if not self.agent.from_manager(msg):
                return
            content = parse_body(msg, Action.X, Action.Y, Action.Z)
            if content:
                if self.agent.bdi_enabled:
                    if self.agent.team == TEAM_ALLIED:
                        x = (
                            (
                                self.agent.map.allied_base.get_end_x()
                                - self.agent.map.allied_base.get_init_x()
                            )
                            / 2
                        ) + self.agent.map.allied_base.get_init_x()
                        y = (
                            (
                                self.agent.map.allied_base.get_end_y()
                                - self.agent.map.allied_base.get_init_y()
                            )
                            / 2
                        ) + self.agent.map.allied_base.get_init_y()
                        z = (
                            (
                                self.agent.map.allied_base.get_end_z()
                                - self.agent.map.allied_base.get_init_z()
                            )
                            / 2
                        ) + self.agent.map.allied_base.get_init_z()
                    elif self.agent.team == TEAM_AXIS:
                        x = (
                            (
                                self.agent.map.axis_base.get_end_x()
                                - self.agent.map.axis_base.get_init_x()
                            )
                            / 2
                        ) + self.agent.map.axis_base.get_init_x()
                        y = (
                            (
                                self.agent.map.axis_base.get_end_y()
                                - self.agent.map.axis_base.get_init_y()
                            )
                            / 2
                        ) + self.agent.map.axis_base.get_init_y()
                        z = (
                            (
                                self.agent.map.axis_base.get_end_z()
                                - self.agent.map.axis_base.get_init_z()
                            )
                            / 2
                        ) + self.agent.map.axis_base.get_init_z()
                    self.agent.bdi.set_belief(Belief.NAME, self.agent.name)
                    self.agent.bdi.set_belief(Belief.TEAM, self.agent.team)
                    self.agent.bdi.set_belief(Belief.CLASS, self.agent.eclass)
                    self.agent.bdi.set_belief(Belief.BASE, tuple((x, y, z)))
                    self.agent.bdi.set_belief(
                        Belief.POSITION,
                        tuple(
                            (
                                self.agent.movement.position.x,
                                self.agent.movement.position.y,
                                self.agent.movement.position.z,
                            )
                        ),
                    )
                    self.agent.bdi.set_belief(Belief.HEALTH, self.agent.health)
                    self.agent.bdi.set_belief(Belief.AMMO, self.agent.ammo)
                    self.agent.bdi.set_belief(
                        Belief.THRESHOLD_HEALTH, self.agent.threshold.health
                    )
                    self.agent.bdi.set_belief(Belief.THRESHOLD_AMMO, self.agent.threshold.ammo)
                    self.agent.bdi.set_belief(Belief.THRESHOLD_AIM, self.agent.threshold.aim)
                    self.agent.bdi.set_belief(
                        Belief.THRESHOLD_SHOTS, self.agent.threshold.shot
                    )
                    self.agent.bdi.set_belief(
                        Belief.FLAG, tuple((content[Action.X], content[Action.Y], content[Action.Z]))
                    )
                logger.info(
                    "Team: {}, agent: {}, has its objective at {}".format(
                        self.agent.team, self.agent.name, content
                    )
                )
                self.kill()

    # Behaviour to listen to manager if game has finished
    class GameFinishedBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if self.agent.from_manager(msg):
                logger.info("[" + self.agent.name + "]: Bye!")
                await self.agent.die()
                self.kill()

    # Behaviour to handle Shot messages
    class ShootResponderBehaviour(PeriodicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if not self.agent.from_manager(msg):
                return
            content = parse_body(msg, Action.DEC_HEALTH)
            if content:
                decrease_health = int(content[Action.DEC_HEALTH])
                self.agent.decrease_health(decrease_health)
                logger.info(
                    "Agent {} has been hit by a shot! Loses {} health points ({}).".format(
                        self.agent.name, decrease_health, self.agent.health
                    )
                )

                if self.agent.health <= 0:
                    logger.success(self.agent.name + ": DEAD!!")
                    if self.agent.is_objective_carried:
                        self.agent.bdi.remove_belief(Belief.FLAG_TAKEN)
                        self.agent.is_objective_carried = False
                        logger.info(
                            "Agent {} loses the objective.".format(self.agent.name)
                        )
                    await self.agent.die()

                self.agent.perform_injury_action()

    # Behaviour to inform the manager of our position, status, and so on
    class DataFromTroopBehaviour(PeriodicBehaviour):
        """Sends ``DATA`` to the manager every ``INTERVAL_TO_MOVE``.

        Only one request is in flight: a new one is sent when the answer of the previous one
        arrived (``DataReplyBehaviour``) or after ``DATA_REPLY_TIMEOUT`` without an answer
        (the manager ignores the ``DATA`` of troops it has not registered yet; before, the
        troop waited for that answer for the rest of the game).
        """

        async def run(self):
            agent = self.agent
            if not agent.movement or not agent.is_alive():
                return
            now = time.monotonic()
            if agent.data_pending is not None:
                if now - agent.data_sent_at < DATA_REPLY_TIMEOUT:
                    return
                agent.data_resent += 1
            agent.data_seq += 1
            thread = "{}#data{}".format(agent.jid.local, agent.data_seq)
            msg = Message(to=agent.manager, thread=thread)
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.DATA))
            msg.body = json.dumps(
                {
                    Belief.NAME: agent.name,
                    Action.X: agent.movement.position.x,
                    Action.Y: agent.movement.position.y,
                    Action.Z: agent.movement.position.z,
                    Action.VEL_X: agent.movement.velocity.x,
                    Action.VEL_Y: agent.movement.velocity.y,
                    Action.VEL_Z: agent.movement.velocity.z,
                    Action.HEAD_X: agent.movement.heading.x,
                    Action.HEAD_Y: agent.movement.heading.y,
                    Action.HEAD_Z: agent.movement.heading.z,
                    Belief.HEALTH: agent.health,
                    Belief.AMMO: agent.ammo,
                }
            )
            agent.data_pending = thread
            agent.data_sent_at = now
            await self.send(msg)

    class DataReplyBehaviour(CyclicBehaviour):
        """Receives the answers to ``DATA``: packs taken and objects in the field of view."""

        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if msg is None:
                return
            if not sent_by(msg, self.agent.manager):
                logger.warning("{} ignores DATA from {}".format(self.agent.name, msg.sender))
                return
            if msg.thread is None or msg.thread != self.agent.data_pending:
                return  # the late answer of a request that was already sent again
            self.agent.data_pending = None
            rtt = time.monotonic() - self.agent.data_sent_at
            self.agent.data_answers += 1
            self.agent.data_rtt_total += rtt
            self.agent.data_rtt_max = max(self.agent.data_rtt_max, rtt)
            info = parse_body(msg, Action.PACKS, Action.FOV)
            if info is not None:
                self.agent.process_data_reply(info)

    # Behaviour to increment inner variables (Power, Stamina and Health Bars)
    class RestoreBehaviour(PeriodicBehaviour):
        async def run(self):
            if self.agent.stamina < MAX_STAMINA:
                self.agent.stamina = self.agent.stamina + 1

            if self.agent.power < MAX_POWER:
                self.agent.power = self.agent.power + 1

            if self.agent.eclass == CLASS_MEDIC and self.agent.health > MIN_HEALTH:
                if self.agent.health < MAX_HEALTH:
                    self.agent.health = self.agent.health + 1

    def generate_spawn_position(self):
        base = self.map.allied_base if self.team == TEAM_ALLIED else self.map.axis_base
        cells = [
            (x, z)
            for x in range(int(base.init.x), int(base.end.x))
            for z in range(int(base.init.z), int(base.end.z))
            # Cells next to a wall are obstacles for the path finder: avoid them.
            if self.map.can_walk(x, z) and self.map.cost_terrain[x, z, 1]
        ]
        if cells:
            x, z = random.choice(cells)
        else:
            logger.warning("Base of team {} has no free cell to spawn".format(self.team))
            x = int((random.random() * (base.end.x - base.init.x)) + base.init.x)
            z = int((random.random() * (base.end.z - base.init.z)) + base.init.z)

        logger.info("Spawn position for agent {} is ({}, {})".format(self.name, x, z))

        self.movement.position.x = x
        self.movement.position.y = 0
        self.movement.position.z = z

    def move(self, dt):
        new_position = Vector3D(self.movement.calculate_position(dt))
        if not self.check_static_position(new_position.x, new_position.z):
            logger.info(
                self.name
                + ": Can't walk to {} with velocity {}. I stay at {}".format(
                    new_position, self.movement.velocity, self.movement.position
                )
            )
            return MV_CANNOT_GET_POSITION
        else:
            if self.movement.position != new_position:
                self.movement.position = Vector3D(new_position)
                self.bdi.set_belief(
                    Belief.POSITION,
                    tuple(
                        (
                            self.movement.position.x,
                            self.movement.position.y,
                            self.movement.position.z,
                        )
                    ),
                )
            x, z = self.destinations[0]
            self.compare_orientation(x, z)
            return MV_OK

    def compare_orientation(self, x, z):
        last_velocity = Vector3D(self.movement.velocity)
        last_heading = Vector3D(self.movement.heading)
        self.movement.calculate_new_orientation(Vector3D(x=x, y=0, z=z))
        if last_velocity != self.movement.velocity:
            self.bdi.set_belief(
                Belief.VELOCITY,
                tuple(
                    (
                        self.movement.velocity.x,
                        self.movement.velocity.y,
                        self.movement.velocity.z,
                    )
                ),
            )
        if last_heading != self.movement.heading:
            self.bdi.set_belief(
                Belief.HEADING,
                tuple(
                    (
                        self.movement.heading.x,
                        self.movement.heading.y,
                        self.movement.heading.z,
                    )
                ),
            )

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

    def process_data_reply(self, info):
        """Apply the answer of the manager to ``DATA``: packs taken, field of view."""
        for pack in info[Action.PACKS] or []:
            if isinstance(pack, str):  # managers before 0.6.0 encoded every pack again
                pack = json.loads(pack)
            self.pack_taken(pack_type=pack[Action.TYPE], quantity=pack[Action.QTY])

        self.fov_objects = []
        fovs = info[Action.FOV] or []
        seen = {Belief.PACKS_IN_FOV: [], Belief.FRIENDS_IN_FOV: [], Belief.ENEMIES_IN_FOV: []}
        for idx, obj in enumerate(fovs):
            s = Sight()
            s.sight_id = idx
            s.team = int(obj[Belief.TEAM])
            s.type = int(obj[Action.TYPE])
            s.angle = float(obj[Action.ANGLE])
            s.distance = float(obj[Action.DISTANCE])
            s.health = int(obj[Belief.HEALTH])
            s.position.x = float(obj[Action.X])
            s.position.y = float(obj[Action.Y])
            s.position.z = float(obj[Action.Z])
            self.fov_objects.append(s)
            if s.team == TEAM_NONE:
                belief = Belief.PACKS_IN_FOV
            elif s.team == self.team:
                belief = Belief.FRIENDS_IN_FOV
            else:
                belief = Belief.ENEMIES_IN_FOV
            position = (s.position.x, s.position.y, s.position.z)
            seen[belief].append((idx, s.type, s.angle, s.distance, s.health, position))
        if not fovs:
            self.aimed_agent = None
        for belief, values in seen.items():
            self.perceive(belief, values)

    async def drop_pack(self, pack_type, name, x, z):
        """Ask the manager to put a medic or ammo pack at (x, z).

        The manager keeps the pack (no XMPP agent per pack): it is shown in the renders and
        the fields of view, it is given to the first troop that steps on it, and it
        disappears after ``PACK_AUTODESTROY_TIMEOUT`` seconds.

        Args:
            pack_type: ``PACK_MEDICPACK`` or ``PACK_AMMOPACK``.
            name: an identifier for the pack, unique in the game.
            x, z: the position of the pack.
        """
        msg = Message(to=self.manager)
        msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.PACK))
        msg.body = json.dumps(
            {
                Belief.NAME: name,
                Belief.TEAM: self.team,
                Action.ACTION: Action.CREATE,
                Action.TYPE: pack_type,
                Action.X: x,
                Action.Y: 0,
                Action.Z: z,
            }
        )
        await self.send(msg)

    def perceive(self, name, values):
        """Replace the beliefs ``name`` with one belief per value, perceived again.

        Every value is removed and added again, so the ``+name(...)`` plans run for each
        visible object on every perception (every ``INTERVAL_TO_MOVE``), even when it did
        not change; objects no longer visible are removed. ``set_belief`` cannot be used
        for this: it keeps a single belief per name.
        """
        self.bdi.set_beliefs(name, [])
        if values:
            self.bdi.set_beliefs(name, values)

    def pack_taken(self, pack_type, quantity):
        if pack_type == PACK_MEDICPACK:
            self.bdi.set_belief(Belief.PACK_TAKEN, Service.MEDIC, quantity)
            self.increase_health(quantity)
        elif pack_type == PACK_AMMOPACK:
            self.bdi.set_belief(Belief.PACK_TAKEN, Service.AMMO, quantity)
            self.increase_ammo(quantity)
        elif pack_type == PACK_OBJPACK and self.team == TEAM_ALLIED:
            self.is_objective_carried = True
            self.bdi.set_belief(Belief.FLAG_TAKEN)

    def get_health(self):
        """
        Get the current health of the agent.

        :returns current value for health
        :rtype int
        """
        return self.health

    def increase_health(self, quantity):
        """
        Increments the current health of the agent.

        :param quantity: positive quantity to increment
        """
        self.health += quantity
        if self.health > MAX_HEALTH:
            self.health = MAX_HEALTH
        self.bdi.set_belief(Belief.HEALTH, self.health)

    def decrease_health(self, quantity):
        """
        Decrements the current health of the agent.

        :param quantity: negative quantity to decrement
        """
        self.health -= quantity
        if self.health < MIN_HEALTH:
            self.health = MIN_HEALTH
        self.bdi.set_belief(Belief.HEALTH, self.health)

    def get_ammo(self):
        """
        Get the current ammunition of the agent.

        :returns: current value for ammo
        """
        return self.ammo

    def increase_ammo(self, quantity):
        """
        Increments the current ammunition of the agent.

        :param quantity: positive quantity to increment
        """
        self.ammo += quantity
        if self.ammo > MAX_AMMO:
            self.ammo = MAX_AMMO
        self.bdi.set_belief(Belief.AMMO, self.ammo)

    def decrease_ammo(self, quantity):
        """
        Decrements the current ammunition of the agent.

        :param quantity: negative quantity to decrement
        """
        self.ammo -= quantity
        if self.ammo < MIN_AMMO:
            self.ammo = MIN_AMMO
        self.bdi.set_belief(Belief.AMMO, self.ammo)

    def get_stamina(self):
        """
        Get the current stamina of the agent.

        :returns: current value for stamina bar
        """
        return self.stamina

    def use_stamina(self):
        """
        Use stamina from the stamina bar if possible (there is at least 5 units).
        """
        self.stamina -= STAMINA_UNIT
        if self.stamina <= MIN_STAMINA:
            self.stamina = MIN_STAMINA

    def get_power(self):
        """
        Get the current power of the agent.

        :returns: current value for power bar
        """
        return self.power

    def use_power(self):
        """
        Use power from the power bar if possible (there is at least 25 units).

        Power bar is reduced in 25 units.
        """
        self.power -= POWER_UNIT
        if self.power <= MIN_POWER:
            self.power = MIN_POWER

    def add_service_type(self, service_list):
        """
        Adds a type of service to the service type list.

        This method registers all types of services to offer in a list, excluding repeated services.

        :param service_list
        """

        if not self.service_types:
            self.service_types = []

        if service_list.lower() not in self.service_types:
            self.service_types.append(service_list.lower())

    def check_static_position(self, x=None, z=None):
        """
        Checks a position on the static map.

        This method checks if a position on the static map is valid to walk on, and returns the result.

        :param x:
        :param z:
        :returns True (agent can walk on) | False (agent cannot walk on)
        :rtype bool
        """
        if x is None:
            x = self.movement.position.x
        if z is None:
            z = self.movement.position.z

        x = int(x)
        z = int(z)
        return self.map.can_walk(x, z)

    def perform_aim_action(self):
        """
        Action to do when agent has an enemy at sight.

        This method is called when agent has looked and has found an enemy,
        calculating (in agreement to the enemy position) the new direction where is aiming.
        """

        if self.aimed_agent is None:
            return

        if self.team == self.aimed_agent.get_team():
            logger.warning("Same team in PerformAimAction!")

        self.movement.destination.x = self.aimed_agent.position.x
        self.movement.destination.y = self.aimed_agent.position.y
        self.movement.destination.z = self.aimed_agent.position.z
        self.movement.calculate_new_orientation(self.movement.destination)

    def have_agent_to_shot(self):
        """
        To know if an enemy is aimed.

        This method is called just before agent can shoot.
        If an enemy is aimed, a value of <tt> TRUE</tt> is returned. Otherwise, the return value is <tt> FALSE</tt>.
        The result is used to decide if agent must shoot.

        :returns True(aimed enemy) | False (no aimed enemy)
        :rtype bool
        """
        return self.aimed_agent is not None

    # End of non-overloadable Methods

    # Methods to overload

    def generate_escape_position(self):
        """
        Calculates a new destiny position to escape.
        This method is called before the agent creates a task for escaping. It generates a valid random point in a radius of 50 units.
        Once position is calculated, agent updates its destiny to the new position, and automatically calculates the new direction.

        It's very useful to overload this method. </em>
        """

        for _ in range(100):
            destination = self.movement.calculate_new_destination(
                radius_x=ESCAPE_RADIUS, radius_y=ESCAPE_RADIUS
            )
            if self.check_static_position(destination.x, destination.z):
                self.movement.destination = destination
                self.movement.calculate_new_orientation(self.movement.destination)
                return
        logger.warning("{}: could not find an escape position".format(self.name))

    def escape_barrier(self):
        """
        Escape a barrier. Sets the agent's velocity vector
        highest component to zero, forcing it to move only
        along the other component.
        """
        """
        if abs(self.movement.velocity.x) == abs(self.movement.velocity.z):
            self.movement.velocity.x += random.gauss(0, 0.1)
            self.movement.velocity.z += random.gauss(0, 0.1)
        elif abs(self.movement.velocity.x) > abs(self.movement.velocity.z):
            self.movement.velocity.x = 0.0
            self.movement.velocity.z = float(1 * sign(self.movement.velocity.z))
        elif abs(self.movement.velocity.x) < abs(self.movement.velocity.z):
            self.movement.velocity.z = 0.0
            self.movement.velocity.x = float(1 * sign(self.movement.velocity.x))
        """
        gx, gz = random.gauss(0, 0.1), random.gauss(0, 0.1)
        self.movement.velocity.x += gx
        self.movement.velocity.z += gz
        if random.randint(0, 1) == 0:
            self.movement.velocity.x *= -1
        else:
            self.movement.velocity.z *= -1
        logger.trace(
            self.name
            + ": New velocity is <{},{}>".format(
                self.movement.velocity.x, self.movement.velocity.z
            )
        )

    def perform_escape_action(self):
        """
        Action to do when the agent tries to escape.

        This method is just called before this agent creates a TASK_RUN_AWAY task. By default, the only thing it
        does is to reset its aimed enemy: aimed_agent = null. If it's overloaded, it's convenient to call
        parent's method.

        It's very useful to overload this method.
        """
        self.aimed_agent = None

    def perform_injury_action(self):
        """
        Action to do when an agent is being shot.

        This method is called every time this agent receives a messager from agent Manager informing it is being shot.

        It's very useful to overload this method.
        """
        pass

    def get_agent_to_aim(self):
        """
        Calculates if there is an enemy at sight.

        This method scans the list fov_objects (objects in the Field Of View of the agent) looking for an enemy.
        If an enemy agent is found, a value of True is returned and variable aimed_agent is updated.
        Note that there is no criterion (proximity, etc.) for the enemy found.
        Otherwise, the return value is False.

        It's very useful to overload this method.

        :returns True: enemy found / False: enemy not found
        """

        if not self.fov_objects:
            self.aimed_agent = None
            return False

        for tracked_object in self.fov_objects:
            if tracked_object.get_type() >= PACK_NONE:
                continue

            if self.team == tracked_object.get_team():
                continue

            self.aimed_agent = tracked_object
            return True
        self.aimed_agent = None
        return False

    def perform_look_action(self):
        """
        Action to do when the agent is looking at.

        This method is called just after Look method has ended.

        It's very useful to overload this method.
        """
        pass

    # End of Methods to overload
