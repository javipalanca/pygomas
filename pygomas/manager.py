"""The manager agent: the referee of a match.

It owns the :class:`~pygomas.game.world.GameWorld` and runs it at a fixed tick. Troops send
commands (``command`` messages) and receive perceptions (``perception`` messages); the
manager never takes a troop's word for its position, health or ammo. Viewers get a snapshot
of the world every frame.
"""

import asyncio
import json
import os
import time
import uuid

import spade
from loguru import logger
from spade.agent import Agent
from spade.message import Message
from spade.template import Template

from pygomas.agents.agent import AbstractAgent, LONG_RECEIVE_WAIT
from pygomas.agents.service import ServiceAgent
from pygomas.behaviours import CyclicBehaviour, OneShotBehaviour, PeriodicBehaviour
from pygomas.game import GameWorld, Rules
from pygomas.game.modes import TEAM_NAMES
from pygomas.game import replay
from pygomas.game.results import match_results
from . import __version__
from .config import Config, TEAM_ALLIED, TEAM_AXIS
from .map import TerrainMap
from .ontology import Action, Belief, Performative, Service as ServiceOnto
from .protocol import bare, parse_body, sent_by, wire_perception
from .server import DEFAULT_HOST as DEFAULT_RENDER_HOST, Msg, Server, TCP

ARG_PLAYERS: int = 0
ARG_MAP_NAME: int = 1
ARG_FPS: int = 2
ARG_MATCH_TIME: int = 3
ARG_MAP_PATH: int = 4


def render_message(snapshot):
    """A world snapshot in the format of the TCP render protocol (pygame, Unity...)."""
    return {
        Msg.AGENTS: [
            {
                Msg.CONTENT_NAME: a["name"],
                Msg.CONTENT_TYPE: a["type"],
                Msg.CONTENT_TEAM: a["team"],
                Msg.CONTENT_HEALTH: a["health"],
                Msg.CONTENT_AMMO: a["ammo"],
                Msg.CONTENT_CARRYINGFLAG: a["carrying"],
                Msg.CONTENT_POSITION: a["position"],
                Msg.CONTENT_VELOCITY: a["velocity"],
                Msg.CONTENT_HEADING: a["heading"],
            }
            for a in snapshot["agents"]
        ],
        Msg.PACKS: [
            {
                Msg.CONTENT_NAME: p["id"],
                Msg.CONTENT_TYPE: p["type"],
                Msg.CONTENT_POSITION: p["position"],
            }
            for p in snapshot["packs"]
        ],
    }


def winner_name(team):
    return TEAM_NAMES.get(team, "NOBODY") if team is not None else "NOBODY"


class Manager(AbstractAgent, Agent):
    def __init__(
        self,
        name="cmanager@localhost",
        passwd="secret",
        players=10,
        fps=33,
        match_time=380,
        map_name="map_01",
        map_path=None,
        service_jid="cservice@localhost",
        service_passwd="secret",
        port=8001,
        stats_file="pygomas_stats.txt",
        render_host=None,
        xmpp_port=5222,
        rules=None,
        seed=None,
        mode=None,
        replay_path=None,
        web_viewer=None,
        results_file=None,
    ):
        AbstractAgent.__init__(self, name, service_jid=service_jid)
        Agent.__init__(self, name, passwd, port=xmpp_port)

        self.max_total_agents = players
        self.fps = 1 / fps
        self.map_name = str(map_name)
        self.port = port
        self.stats_file = stats_file
        self.config = Config(data_path=map_path)
        self.xmpp_port = xmpp_port
        self.service_agent = ServiceAgent(
            jid=self.service_jid, password=service_passwd, port=xmpp_port
        )
        self.render_server = Server(
            map_name=self.map_name,
            port=self.port,
            host=DEFAULT_RENDER_HOST if render_host is None else render_host,
        )
        self.rules = rules if rules is not None else Rules()
        self.rules.match_time = float(match_time)
        self.seed = seed
        self.mode = mode
        self.map = TerrainMap()
        self.world = None
        # Replay file (written if replay_path is given) and web viewer (if any)
        self.replay_path = replay_path
        self.replay = None
        self.web_viewer = web_viewer
        if web_viewer is not None:
            web_viewer.inspector = self.inspect_troop
            web_viewer.speed_setter = self.set_troop_speed
        self._inspections = {}  # thread -> (troop, future of its answer)
        self._minds = {}  # troop -> its last answer (shown when it cannot answer anymore)
        self.results_file = results_file
        self._viewer_events = []  # events since the last recorded frame
        self.match_init = 0.0  # wall clock when the match started
        self.game_finished = False
        self._last_frame = 0.0
        # Load figures: ticks run, seconds spent in them, worst tick, perceptions sent
        self.ticks = 0
        self.tick_seconds = 0.0
        self.tick_max = 0.0
        self.perceptions_sent = 0

    @property
    def agents(self):
        """The troops of the world (name -> TroopState)."""
        return self.world.troops if self.world is not None else {}

    @property
    def number_of_agents(self):
        return len(self.agents)

    async def stop(self):
        self.close_replay()
        if self.render_server is not None:
            await self.render_server.stop()
            self.render_server = None
        if self.web_viewer is not None:
            await self.web_viewer.stop()
            self.web_viewer = None
        coros = [super().stop()]
        if self.service_agent is not None:
            coros.append(self.service_agent.stop())
        await asyncio.gather(*coros)

    def create_world(self):
        self.map.load_map(self.map_name, self.config)
        self.world = GameWorld(self.map, self.rules, mode=self.mode, seed=self.seed)
        return self.world

    async def setup(self):
        logger.success(
            "pygomas {} (c) VRAIN 2005-{} (VRAIN/UPV)".format(__version__, time.strftime("%Y"))
        )
        logger.success("Powered by SPADE {}".format(spade.__version__))
        self.create_world()

        template = Template()
        template.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INIT))
        self.add_behaviour(self.InitBehaviour(), template)

        template = Template()
        template.set_metadata(str(Performative.PERFORMATIVE), str(Performative.COMMAND))
        self.add_behaviour(self.CommandBehaviour(), template)

        template = Template()
        template.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INSPECTION))
        self.add_behaviour(self.InspectionBehaviour(), template)

        await self.service_agent.start(auto_register=True)
        self.register_service(ServiceOnto.MANAGEMENT)
        await self.render_server.start()
        if self.web_viewer is not None:
            await self.web_viewer.start()

    # ------------------------------------------------------------------ joining

    class InitBehaviour(OneShotBehaviour):
        """Waits for every troop (``INIT``), then starts the match."""

        async def run(self):
            agent = self.agent
            world = agent.world
            logger.success("Manager (Expected Agents): {}".format(agent.max_total_agents))
            while len(world.troops) < agent.max_total_agents:
                msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
                if msg is None:
                    logger.warning("Manager: Still waiting for agents...")
                    continue
                agent.handle_init(msg)
            logger.success("Manager (Accepted Agents): {}".format(len(world.troops)))
            await agent.start_match(self)

    def handle_init(self, msg):
        content = parse_body(msg, Belief.NAME, Action.TYPE, Belief.TEAM)
        if content is None:
            return None
        name = str(content[Belief.NAME])
        try:
            type_ = int(content[Action.TYPE])
            team = int(content[Belief.TEAM])
        except (TypeError, ValueError):
            logger.warning("Ignoring INIT with a bad type/team: {}".format(content))
            return None
        if not sent_by(msg, name):
            logger.warning("Ignoring INIT of {} sent by {}".format(name, msg.sender))
            return None
        if name in self.world.troops:
            logger.debug("Ignoring a repeated INIT of {}".format(name))  # troops resend it
            return None
        troop = self.world.join(name, type_, team)
        if troop is not None:
            logger.success("Manager: [" + name + "] is Ready!")
        return troop

    async def start_match(self, behaviour):
        world = self.world
        for troop in world.troops.values():
            msg = Message(to=troop.name)
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INIT))
            msg.body = json.dumps({Action.MAP: self.map_name})
            await behaviour.send(msg)
            logger.success("Manager: Sending notification to fight to: " + troop.name)
        world.start()
        self.open_replay()
        for troop in world.troops.values():
            msg = Message(to=troop.name)
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.OBJECTIVE))
            msg.body = json.dumps(
                {
                    "beliefs": world.mode.initial_beliefs(world, troop),
                    "perception": wire_perception(world.perception(troop.name)),
                }
            )
            await behaviour.send(msg)
        self.match_init = time.time()
        self.add_behaviour(self.TickBehaviour(period=self.rules.dt))
        logger.success(
            "Manager: match started ({} seconds, {} ticks per second)".format(
                self.rules.match_time, self.rules.tick_rate
            )
        )

    # ------------------------------------------------------------------ minds (web viewer)

    class InspectionBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if msg is not None:
                self.agent.handle_inspection(msg)

    def handle_inspection(self, msg):
        pending = self._inspections.get(msg.thread)
        if pending is None:
            return  # too late: nobody waits for it
        troop, future = pending
        if not sent_by(msg, troop) or future.done():
            return
        content = parse_body(msg, "troop")
        if content is not None:
            future.set_result(content)

    async def inspect_troop(self, name, since=0, plans=True):
        """The BDI state of a troop (local name), asked to the troop. Returns (status, data)."""
        world = self.world
        if world is None or not world.started:
            return 409, {"error": "the match has not started"}
        troop = next((t for t in world.troops.values() if t.local == name), None)
        if troop is None:
            return 404, {"error": "no troop called {}".format(name)}
        last = self._minds.get(troop.name)
        if not troop.alive or self.game_finished:
            if last is None:
                return 410, {"error": "{} is not playing".format(name)}
            return 200, dict(last, stale=True, alive=troop.alive)
        thread = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self._inspections[thread] = (troop.name, future)
        try:
            msg = Message(to=troop.name, thread=thread)
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INSPECT))
            msg.body = json.dumps({"since": int(since), "plans": bool(plans)})
            await self.send(msg)
            data = await asyncio.wait_for(future, timeout=3.0)
        except asyncio.TimeoutError:
            if last is None:
                return 504, {"error": "{} does not answer".format(name)}
            return 200, dict(last, stale=True, alive=troop.alive)
        finally:
            self._inspections.pop(thread, None)
        self._minds[troop.name] = dict(data, trace=[])
        return 200, dict(data, alive=True)

    # ------------------------------------------------------------------ commands

    class CommandBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=LONG_RECEIVE_WAIT)
            if msg is not None:
                self.agent.handle_command(msg)

    def handle_command(self, msg):
        """Apply a troop's command to the world. Returns the world's answer (or None)."""
        content = parse_body(msg, "cmd")
        if content is None:
            return None
        name = bare(msg.sender)
        if name not in self.world.troops:
            logger.warning("Ignoring a command from {}, not a troop of this game".format(name))
            return None
        cmd = content["cmd"]
        world = self.world
        try:
            if cmd == "goto":
                return world.goto(name, *_point(content))
            if cmd == "stop":
                return world.stop(name)
            if cmd == "look_at":
                return world.look_at(name, *_point(content))
            if cmd == "turn":
                return world.turn(name, _finite(content["angle"]))
            if cmd == "shoot":
                return world.shoot(name, int(content["shots"]), *_point(content))
            if cmd == "drop":
                return world.drop_packs(name)
        except (KeyError, TypeError, ValueError):
            logger.warning("Ignoring a bad command from {}: {}".format(name, content))
            return None
        logger.warning("Ignoring an unknown command from {}: {}".format(name, cmd))
        return None

    # ------------------------------------------------------------------ the tick

    class TickBehaviour(PeriodicBehaviour):
        async def run(self):
            await self.agent.tick(self)

    async def tick(self, behaviour):
        world = self.world
        if self.game_finished:
            return
        started = time.perf_counter()
        events = world.step()
        if world.perception_due() or world.finished:
            await self.send_perceptions(behaviour)
        elapsed = time.perf_counter() - started
        self.ticks += 1
        self.tick_seconds += elapsed
        self.tick_max = max(self.tick_max, elapsed)
        self.send_frame()
        self.record_frame(events, force=world.finished)
        if world.finished:
            await self.inform_game_finished(winner_name(world.result["winner"]), behaviour)

    async def send_perceptions(self, behaviour):
        for troop in self.world.troops.values():
            if not troop.alive and not troop.pending:
                continue  # dead troops get one last perception (with their death)
            msg = Message(to=troop.name)
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.PERCEPTION))
            perception = wire_perception(self.world.perception(troop.name))
            msg.body = json.dumps(perception, separators=(",", ":"))
            await behaviour.send(msg)
            self.perceptions_sent += 1

    def send_frame(self, force=False):
        server = self.render_server
        if server is None or not server.get_connections():
            return
        now = time.monotonic()
        if not force and now - self._last_frame < self.fps:
            return
        self._last_frame = now
        msg = render_message(self.world.snapshot())
        for task in server.get_connections():
            if server.is_ready(task):
                server.send_msg_to_render_engine(task, TCP.AGL, msg)

    # ------------------------------------------------------------------ replay and web

    def open_replay(self):
        head = replay.header(self.world, self.map_name)
        if self.web_viewer is not None:
            self.web_viewer.set_header(head)
        if self.replay_path:
            try:
                self.replay = replay.ReplayWriter(self.replay_path, head)
                logger.success("Manager: recording the match in {}".format(self.replay_path))
            except OSError as e:
                logger.error("Manager: cannot write the replay {}: {}".format(self.replay_path, e))

    def set_troop_speed(self, factor):
        """Make the troops walk ``factor`` times faster (from the web viewer)."""
        if self.world is None:
            raise ValueError("no match yet")
        factor = self.world.set_speed_factor(factor)
        logger.info("Manager: the troops walk at {}x".format(factor))
        return factor

    def record_frame(self, events, force=False):
        """Record a frame (replay and web viewer) every ``perception_every`` ticks."""
        if self.replay is None and self.web_viewer is None:
            return
        self._viewer_events.extend(e for e in events if e.kind in replay.VIEWER_EVENTS)
        if not force and self.world.tick % self.rules.perception_every:
            return
        data = replay.frame(self.world.snapshot(), self._viewer_events)
        self._viewer_events = []
        if self.replay is not None:
            self.replay.write_frame(data)
        if self.web_viewer is not None:
            self.web_viewer.publish(data)

    def close_replay(self):
        result = self.world.result if self.world is not None else None
        if self.replay is not None:
            self.replay.close(result)
            logger.success(
                "Manager: replay saved in {} ({} frames)".format(
                    self.replay_path, self.replay.frames
                )
            )
            self.replay = None
        viewer = self.web_viewer
        if (
            viewer is not None
            and viewer.result is None
            and self.world is not None
            and self.world.started
        ):
            viewer.finish(result)

    # ------------------------------------------------------------------ the end

    async def inform_game_finished(self, winner_team, behaviour):
        if self.game_finished:
            return
        self.game_finished = True
        if self.world is not None and not self.world.finished:
            self.world.finish(None, "stopped")

        for troop in self.agents.values():
            msg = Message()
            msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.GAME))
            msg.body = "GAME FINISHED!! Winner Team: " + str(winner_team)
            msg.to = troop.name
            await behaviour.send(msg)
        logger.success("\n\nManager:  GAME FINISHED!! Winner Team: {}\n".format(winner_team))
        if self.render_server is not None:
            await self.render_server.broadcast(TCP.COM, Msg.QUIT)

        self.print_statistics(winner_team)
        self.write_results()
        self.close_replay()
        await self.stop()

    def print_statistics(self, winner_team):
        world = self.world
        stats = world.stats
        stats.match_duration = world.time
        wall = time.time() - self.match_init if self.match_init else 0.0
        logger.info("Match took {} seconds".format(stats.match_duration))
        if self.ticks:
            logger.info(
                "Manager load: {} ticks ({:.1f} game s in {:.1f} s), {:.3f} ms per tick "
                "(max {:.1f} ms), {} perceptions ({:.0f}/s)".format(
                    self.ticks, world.time, wall,
                    1000 * self.tick_seconds / self.ticks, 1000 * self.tick_max,
                    self.perceptions_sent, self.perceptions_sent / (wall or 1.0),
                )
            )  # fmt: skip

        alive = {TEAM_ALLIED: 0, TEAM_AXIS: 0}
        health = {TEAM_ALLIED: 0, TEAM_AXIS: 0}
        for troop in world.troops.values():
            team = TEAM_ALLIED if troop.team == TEAM_ALLIED else TEAM_AXIS
            health[team] += troop.health
            if troop.alive:
                alive[team] += 1
        stats.calculate_data(alive[TEAM_ALLIED], alive[TEAM_AXIS], health[TEAM_ALLIED],
                             health[TEAM_AXIS])  # fmt: skip
        try:
            folder = os.path.dirname(self.stats_file)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(self.stats_file, "w") as fw:
                fw.write(stats.dumps(winner_team))
            logger.success("Statistics written to {}".format(os.path.abspath(self.stats_file)))
        except Exception as e:
            logger.exception("COULD NOT WRITE STATISTICS TO FILE: {}".format(e))

    def write_results(self):
        if not self.results_file or self.world is None:
            return
        try:
            folder = os.path.dirname(self.results_file)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(self.results_file, "w") as f:
                json.dump(match_results(self.world, self.map_name), f, indent=1)
            logger.success("Results written to {}".format(os.path.abspath(self.results_file)))
        except (OSError, TypeError, ValueError) as e:
            logger.error("Could not write the results to {}: {}".format(self.results_file, e))


def _finite(value):
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("not a finite number")
    return value


def _point(content):
    return _finite(content["x"]), _finite(content.get("y", 0)), _finite(content["z"])
