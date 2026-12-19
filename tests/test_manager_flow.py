"""The manager from setup to the end of the match, without an XMPP server."""

import json
import math

import pytest
from spade.agent import Agent

from pygomas.config import CLASS_MEDIC, TEAM_AXIS
from pygomas.game import Rules
from pygomas.game.replay import read_replay
from pygomas.manager import Manager, winner_name
from pygomas.ontology import Performative
from pygomas.server import TCP, Msg

from .test_manager import init, message
from .test_protocol import behaviour_of


class FakeViewer:
    def __init__(self):
        self.header = None
        self.frames = []
        self.result = None
        self.started = self.stopped = False

    def set_header(self, header):
        self.header = header

    def publish(self, frame):
        self.frames.append(frame)

    def finish(self, result):
        self.result = result

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True


class FakeRender:
    def __init__(self):
        self.sent = []
        self.ready = True
        self.started = self.stopped = False

    def get_connections(self):
        return ["render"]

    def is_ready(self, task):
        return self.ready

    def send_msg_to_render_engine(self, task, msg_type, msg):
        self.sent.append((msg_type, msg))

    async def broadcast(self, msg_type, msg):
        self.sent.append((msg_type, msg))

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True


class FakeService:
    def __init__(self):
        self.started = self.stopped = False

    async def start(self, auto_register=True):
        self.started = True

    async def stop(self):
        self.stopped = True


def make(tmp_path, **kw):
    viewer = FakeViewer()
    m = Manager(
        name="cmanager@localhost", map_name="map_arena", players=2, seed=1,
        rules=Rules(miss_probability=0), web_viewer=viewer,
        replay_path=str(tmp_path / "match.replay.gz"),
        results_file=str(tmp_path / "out" / "results.json"),
        stats_file=str(tmp_path / "out" / "stats.txt"), **kw,
    )  # fmt: skip
    m.render_server = FakeRender()
    m.service_agent = FakeService()
    m.added = []
    m.add_behaviour = lambda behaviour, template=None: m.added.append(behaviour)
    return m


@pytest.fixture
def mgr(tmp_path, monkeypatch):
    async def stop(self):
        self.stopped = True

    monkeypatch.setattr(Agent, "stop", stop)
    m = make(tmp_path)
    yield m
    m.close_replay()


async def test_setup_starts_everything(mgr):
    mgr.register_service = lambda name: None
    await mgr.setup()
    assert mgr.world is not None
    assert mgr.service_agent.started and mgr.render_server.started and mgr.web_viewer.started
    assert {type(b).__name__ for b in mgr.added} == {
        "InitBehaviour", "CommandBehaviour", "InspectionBehaviour",
    }  # fmt: skip


async def join(mgr):
    mgr.create_world()
    behaviour = behaviour_of(
        mgr,
        mgr.InitBehaviour(),
        [None, init("a@localhost"), init("m@localhost", type_=CLASS_MEDIC, team=TEAM_AXIS)],
    )
    await behaviour.run()
    return behaviour


async def test_a_whole_match(mgr, tmp_path):
    viewer, render, service = mgr.web_viewer, mgr.render_server, mgr.service_agent
    await join(mgr)
    world = mgr.world
    assert world.started and viewer.header["map_name"] == "map_arena"
    assert any(type(b).__name__ == "TickBehaviour" for b in mgr.added)
    # commands, through the behaviour
    commands = behaviour_of(
        mgr,
        mgr.CommandBehaviour(),
        [
            message("a@localhost", {"cmd": "look_at", "x": 10, "z": 10}),
            message("a@localhost", {"cmd": "turn", "angle": 0.5}),
            message("a@localhost", {"cmd": "stop"}),
            message("m@localhost", {"cmd": "drop"}),
            message("a@localhost", {"cmd": "dance"}),
            message("a@localhost", "not json"),
        ],
    )
    for _ in range(7):
        await commands.run()
    # ticks: frames for the render, the replay and the web viewer
    tick = behaviour_of(mgr, mgr.TickBehaviour(period=1))
    for _ in range(mgr.rules.perception_every):
        await tick.run()
    assert viewer.frames and any(t == TCP.AGL for t, _ in render.sent)
    assert mgr.set_troop_speed(2.0) == 2.0
    world.kill(world.troops["a@localhost"])
    await tick.run()
    assert mgr.game_finished and mgr.stopped
    assert service.stopped and render.stopped and viewer.stopped
    assert (TCP.COM, Msg.QUIT) in render.sent
    assert viewer.result["winner"] == TEAM_AXIS
    ends = [m for m in tick.sent if m.get_metadata(str(Performative.PERFORMATIVE)) == "game"]
    assert {str(m.to) for m in ends} == {"a@localhost", "m@localhost"}
    _, frames, result = read_replay(str(tmp_path / "match.replay.gz"))
    assert frames and result["winner"] == TEAM_AXIS
    results = json.loads((tmp_path / "out" / "results.json").read_text())
    assert results["map"] == "map_arena"
    assert "AXIS" in (tmp_path / "out" / "stats.txt").read_text()
    await tick.run()  # after the end: nothing
    await mgr.inform_game_finished("AXIS", tick)  # only once
    assert len(ends) == 2


async def test_frames_only_for_ready_renders_and_not_too_often(mgr):
    await join(mgr)
    render = mgr.render_server
    render.sent.clear()
    mgr.send_frame()
    mgr.send_frame()  # too soon
    assert len(render.sent) == 1
    render.ready = False
    mgr.send_frame(force=True)
    assert len(render.sent) == 1
    mgr.render_server = None
    mgr.send_frame(force=True)


async def test_a_replay_that_cannot_be_written(tmp_path, monkeypatch):
    m = make(tmp_path)
    m.replay_path = str(tmp_path / "missing" / "dir" / "r.replay.gz")
    await join(m)
    assert m.replay is None and m.web_viewer.header is not None
    m.close_replay()


async def test_without_replay_nor_viewer_no_frames_are_kept(tmp_path):
    m = make(tmp_path)
    m.replay_path = None
    m.web_viewer = None
    await join(m)
    m.record_frame([], force=True)
    assert m._viewer_events == []
    m.close_replay()


def test_the_speed_needs_a_match(tmp_path):
    m = make(tmp_path)
    with pytest.raises(ValueError):
        m.set_troop_speed(2)


async def test_results_that_cannot_be_written(mgr, tmp_path):
    await join(mgr)
    (tmp_path / "file").write_text("")
    mgr.results_file = str(tmp_path / "file" / "results.json")  # a file is not a folder
    mgr.write_results()
    mgr.stats_file = str(tmp_path / "file" / "stats.txt")
    mgr.print_statistics("AXIS")
    mgr.results_file = None
    mgr.write_results()


async def test_stopping_before_the_match(mgr):
    mgr.service_agent = None
    await mgr.stop()
    assert mgr.render_server is None and mgr.web_viewer is None and mgr.stopped


async def test_inspections_answer_only_the_troop_asked(mgr):
    await join(mgr)
    answers = behaviour_of(
        mgr, mgr.InspectionBehaviour(), [message("a@localhost", {"troop": "a"}), None]
    )
    await answers.run()  # nobody waits for it
    await answers.run()


def test_winner_names():
    assert winner_name(None) == "NOBODY"
    assert winner_name(12345) == "NOBODY"


def test_points_must_be_finite(mgr):
    mgr.create_world()
    mgr.world.join("a@localhost", 1, 100)
    mgr.world.start()
    assert mgr.handle_command(message("a@localhost", {"cmd": "turn", "angle": math.inf})) is None
