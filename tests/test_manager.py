"""The manager as an adapter between XMPP messages and the game world."""

import json

import pytest
from spade.message import Message

from pygomas.config import CLASS_MEDIC, CLASS_SOLDIER, PACK_MEDICPACK, TEAM_ALLIED, TEAM_AXIS
from pygomas.game import Rules
from pygomas.manager import Manager, render_message
from pygomas.ontology import Performative
from pygomas.server import Msg
from pygomas.utils.vector import Vector3D


def message(sender, body, performative=None):
    msg = Message(to="cmanager@localhost", sender=sender)
    msg.body = body if isinstance(body, str) else json.dumps(body)
    if performative:
        msg.set_metadata(str(Performative.PERFORMATIVE), str(performative))
    return msg


def init(name, type_=CLASS_SOLDIER, team=TEAM_ALLIED, sender=None):
    return message(sender or name, {"name": name, "type": str(type_), "team": str(team)})


class Spy:
    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(msg)


@pytest.fixture
def mgr():
    m = Manager(name="cmanager@localhost", map_name="map_arena", players=2,
                rules=Rules(miss_probability=0), seed=1)  # fmt: skip
    m.create_world()
    return m


def test_init_checks_the_sender_and_the_team(mgr):
    assert mgr.handle_init(init("a@localhost", sender="intruder@localhost")) is None
    assert mgr.handle_init(init("a@localhost", team=999)) is None
    assert mgr.handle_init(message("a@localhost", "not json")) is None
    assert mgr.handle_init(init("a@localhost")) is not None
    assert mgr.handle_init(init("a@localhost")) is None  # repeated
    assert mgr.number_of_agents == 1


async def started(mgr):
    mgr.handle_init(init("a@localhost"))
    mgr.handle_init(init("x@localhost", team=TEAM_AXIS))
    spy = Spy()
    mgr.add_behaviour = lambda *args, **kwargs: None
    await mgr.start_match(spy)
    return spy


async def test_the_match_starts_with_the_map_beliefs_and_a_perception(mgr):
    spy = await started(mgr)
    kinds = [(str(m.to), m.get_metadata(str(Performative.PERFORMATIVE))) for m in spy.sent]
    assert ("a@localhost", str(Performative.INIT)) in kinds
    objective = [m for m in spy.sent if m.get_metadata("performative") == "objective"][0]
    body = json.loads(objective.body)
    assert set(body["beliefs"]) == {"flag", "base"}
    assert body["perception"]["body"]["health"] == 100
    assert mgr.world.started


async def test_commands_come_from_the_troop_itself(mgr):
    await started(mgr)
    a = mgr.world.troops["a@localhost"]
    a.position = Vector3D(x=40, y=0, z=40)
    assert mgr.handle_command(message("a@localhost", {"cmd": "goto", "x": 40, "z": 60}))
    assert a.destination.z == 60
    # nobody can command a troop of the game but the troop itself
    assert mgr.handle_command(message("intruder@localhost", {"cmd": "stop"})) is None
    assert a.destination is not None


@pytest.mark.parametrize(
    "body",
    [
        {"cmd": "goto", "x": "nan", "z": 1},
        {"cmd": "goto", "x": 1},
        {"cmd": "shoot", "shots": "many", "x": 1, "z": 1},
        {"cmd": "fly"},
        {"no": "cmd"},
    ],
)
async def test_bad_commands_are_ignored(mgr, body):
    await started(mgr)
    assert not mgr.handle_command(message("a@localhost", body))


async def test_a_troop_cannot_shoot_more_than_the_rules_allow(mgr):
    await started(mgr)
    a = mgr.world.troops["a@localhost"]
    x = mgr.world.troops["x@localhost"]
    a.position, x.position = Vector3D(x=40, y=0, z=40), Vector3D(x=60, y=0, z=40)
    mgr.handle_command(message("a@localhost", {"cmd": "shoot", "shots": 1000, "x": 60, "z": 40}))
    rules = mgr.world.rules
    assert a.ammo == rules.max_ammo - rules.max_shots_per_command
    assert x.health == rules.max_health - rules.max_shots_per_command * rules.damage_of(CLASS_SOLDIER)


async def test_ticks_send_perceptions_and_end_the_game(mgr):
    await started(mgr)
    spy = Spy()
    finished = []

    async def inform(winner, behaviour):
        finished.append(winner)

    mgr.inform_game_finished = inform
    for _ in range(mgr.rules.perception_every):
        await mgr.tick(spy)
    perceptions = [m for m in spy.sent if m.get_metadata("performative") == "perception"]
    assert {str(m.to) for m in perceptions} == {"a@localhost", "x@localhost"}
    mgr.world.kill(mgr.world.troops["a@localhost"])
    await mgr.tick(spy)
    assert finished == ["AXIS"]


async def test_medics_drop_packs_through_the_manager(mgr):
    mgr.handle_init(init("m@localhost", type_=CLASS_MEDIC))
    mgr.handle_init(init("x@localhost", team=TEAM_AXIS))
    mgr.add_behaviour = lambda *args, **kwargs: None
    await mgr.start_match(Spy())
    packs = mgr.handle_command(message("m@localhost", {"cmd": "drop"}))
    assert packs and all(p.type == PACK_MEDICPACK for p in packs)


def test_render_message_keeps_the_tcp_format(mgr):
    mgr.handle_init(init("a@localhost"))
    msg = render_message(mgr.world.snapshot())
    agent = msg[Msg.AGENTS][0]
    assert agent[Msg.CONTENT_NAME] == "a" and agent[Msg.CONTENT_HEALTH] == 100
    assert msg[Msg.PACKS][0][Msg.CONTENT_NAME] == 1  # the flag
