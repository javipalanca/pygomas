import json

import pytest
from spade.message import Message

from pygomas.agents.bdisoldier import BDISoldier
from pygomas.agents.service import ServiceAgent
from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.ontology import Belief, Performative, Service
from pygomas.packs.pack import PACK_MEDICPACK
from pygomas.protocol import bare, parse_body, sent_by

MANAGER = "cmanager@localhost"


def message(body, sender=MANAGER, thread=None, to="troop@localhost"):
    msg = Message(to=to, sender=sender, thread=thread)
    msg.body = body if isinstance(body, str) else json.dumps(body)
    return msg


# --- protocol helpers -------------------------------------------------------------------


def test_bare_and_sent_by():
    assert bare("a@localhost/res") == "a@localhost"
    assert bare(None) == ""
    assert sent_by(message("{}", sender="cmanager@localhost/xyz"), MANAGER)
    assert not sent_by(message("{}", sender="intruder@localhost"), MANAGER)
    assert not sent_by(None, MANAGER)


@pytest.mark.parametrize("body", ["not json", "[1, 2]", '{"name": "x"}', ""])
def test_parse_body_rejects_bad_bodies(body):
    assert parse_body(message(body), "name", "team") is None


def test_parse_body():
    assert parse_body(message({"name": "x", "team": 1}), "name") == {"name": "x", "team": 1}
    assert parse_body(message(["a"]), kind=list) == ["a"]


# --- troops: commands and perceptions ---------------------------------------------------------


@pytest.fixture
def troop(tmp_path):
    asl = tmp_path / "troop.asl"
    asl.write_text("")
    agent = BDISoldier(jid="troop@localhost", passwd="secret", asl=str(asl), manager_jid=MANAGER)
    agent.is_alive = lambda: True
    agent.team = TEAM_ALLIED
    return agent


def behaviour_of(agent, behaviour, replies=()):
    """Run a behaviour outside a started agent: record sends, feed receives."""
    behaviour.set_agent(agent)
    behaviour.sent = []
    pending = list(replies)

    async def send(msg):
        behaviour.sent.append(msg)

    async def receive(timeout=None):  # noqa: ASYNC109 (same signature as SPADE's)
        return pending.pop(0) if pending else None

    behaviour.send = send
    behaviour.receive = receive
    return behaviour


async def test_commands_go_to_the_manager_in_order(troop):
    troop.goto(10, 0, 20)
    troop.shoot(3, 5, 0, 5)
    troop.drop_packs()
    sender = behaviour_of(troop, troop.CommandSenderBehaviour())
    for _ in range(3):
        await sender.run()
    assert [m.get_metadata(str(Performative.PERFORMATIVE)) for m in sender.sent] == [
        str(Performative.COMMAND)
    ] * 3
    assert all(str(m.to) == MANAGER for m in sender.sent)
    bodies = [json.loads(m.body) for m in sender.sent]
    assert bodies[0] == {"cmd": "goto", "x": 10.0, "y": 0.0, "z": 20.0}
    # the troop's threshold limits its own shots (1 by default); the manager limits them too
    assert bodies[1] == {"cmd": "shoot", "shots": 1, "x": 5.0, "y": 0.0, "z": 5.0}
    assert bodies[2] == {"cmd": "drop"}


def test_a_troop_cannot_write_its_body(troop):
    with pytest.raises(AttributeError):
        troop.health = 1000
    with pytest.raises(AttributeError):
        troop.ammo = 1000
    assert (troop.health, troop.ammo) == (100, 100)


def test_no_ammo_no_shot_command(troop):
    troop._ammo = 0
    assert troop.shoot(1, 1, 0, 1) is False
    assert troop._commands.empty()


def perception(**overrides):
    p = {
        "t": 1.5,
        "body": {
            "position": [10.0, 0.0, 20.0],
            "velocity": [3.0, 0.0, 0.0],
            "heading": [1.0, 0.0, 0.0],
            "destination": [40.0, 0.0, 20.0],
            "path": [[40, 20]],
            "health": 70,
            "ammo": 90,
            "power": 50,
            "carrying": True,
        },
        "fov": [
            {"id": 7, "team": TEAM_AXIS, "type": 1, "angle": 0.1, "distance": 5.0, "health": 80,
             "x": 1, "y": 0, "z": 2},
            # a pack dropped by an enemy is a pack, not an enemy
            {"id": 12, "team": TEAM_AXIS, "type": PACK_MEDICPACK, "angle": 0.2, "distance": 6.0,
             "health": -1, "x": 3, "y": 0, "z": 4},
        ],
        "events": [
            {"kind": "hit", "damage": 30},
            {"kind": "target_reached", "position": [40.0, 0.0, 20.0]},
            {"kind": "pack_taken", "type": PACK_MEDICPACK, "qty": 20},
            {"kind": "belief", "name": "flag_taken", "args": []},
        ],
    }  # fmt: skip
    p.update(overrides)
    return p


def spy_beliefs(troop, monkeypatch):
    from pygomas.agents import bditroop

    beliefs, seen = {}, {}

    def set_beliefs(name, values):
        values = list(values)
        if str(name).endswith("_in_fov"):
            seen[str(name)] = values
        else:  # a single belief, replaced
            assert len(values) == 1
            beliefs[str(name)] = values[0]

    troop.bdi.set_beliefs = set_beliefs
    monkeypatch.setattr(
        bditroop, "add_belief", lambda bdi, name, *args: beliefs.__setitem__(str(name), args)
    )
    return beliefs, seen


def test_a_perception_updates_the_body_and_the_beliefs(troop, monkeypatch):
    beliefs, seen = spy_beliefs(troop, monkeypatch)
    hits = []
    troop.perform_injury_action = lambda: hits.append(1)
    assert troop.apply_perception(perception()) is False
    assert (troop.health, troop.ammo, troop.power) == (70, 90, 50)
    assert troop.is_objective_carried
    assert (troop.movement.position.x, troop.movement.position.z) == (10.0, 20.0)
    assert list(troop.destinations) == [(40, 20)]
    assert beliefs["health"] == (70,) and beliefs["ammo"] == (90,)
    assert beliefs["position"] == ((10.0, 0.0, 20.0),)
    assert beliefs["target_reached"] == ((40.0, 0.0, 20.0),)
    assert beliefs["pack_taken"] == (Service.MEDIC, 20)
    assert beliefs["flag_taken"] == ()
    assert hits == [1]
    assert seen["enemies_in_fov"] == [(7, 1, 0.1, 5.0, 80, (1.0, 0.0, 2.0))]
    assert seen["packs_in_fov"] == [(12, PACK_MEDICPACK, 0.2, 6.0, -1, (3.0, 0.0, 4.0))]
    assert seen["friends_in_fov"] == []

    beliefs.clear()
    troop.apply_perception(perception(events=[]))  # nothing changed: no belief is set again
    assert beliefs == {}


def test_a_perception_tells_the_troop_it_died(troop, monkeypatch):
    spy_beliefs(troop, monkeypatch)
    assert troop.apply_perception(perception(events=[{"kind": "died"}])) is True


async def test_only_the_manager_sends_perceptions(troop):
    applied = []

    async def process(p):
        applied.append(p)

    troop.process_perception = process
    receiver = behaviour_of(
        troop,
        troop.PerceptionBehaviour(),
        [message(perception(), sender="cheater@localhost"), message(perception())],
    )
    await receiver.run()
    assert applied == []
    await receiver.run()
    assert len(applied) == 1


# --- troops: requests to the service agent -----------------------------------------------


async def run_service_request(troop, replies):
    behaviours = []
    troop.add_behaviour = lambda b, template=None: behaviours.append((b, template))
    troop.service_jid = "cservice@localhost"
    beliefs = {}
    troop.bdi.set_beliefs = lambda name, values: beliefs.__setitem__(name, tuple(values)[0])
    troop.request_service(Service.MEDIC, Belief.MY_MEDICS, count_attr="medics_count")
    behaviour, template = behaviours[0]
    behaviour_of(troop, behaviour, replies)
    await behaviour.run()
    return behaviour, template, beliefs


async def test_service_request_has_its_own_thread(troop):
    reply = message(["medic_0@localhost", "medic_1@localhost"], sender="cservice@localhost")
    behaviour, template, beliefs = await run_service_request(troop, [reply])
    request = behaviour.sent[0]
    assert request.thread and template.thread == request.thread
    assert beliefs[Belief.MY_MEDICS] == (("medic_0@localhost", "medic_1@localhost"),)
    assert troop.medics_count == 2


async def test_service_request_without_answer_gives_no_troops(troop):
    _, _, beliefs = await run_service_request(troop, [])
    assert beliefs[Belief.MY_MEDICS] == ((),)
    assert troop.medics_count == 0


# --- service agent -----------------------------------------------------------------------


def test_service_agent_ignores_unknown_teams():
    service = ServiceAgent()
    service.register_service({Belief.NAME: "medic", Belief.TEAM: 12345}, "m@localhost")
    assert service.get_service({Belief.NAME: "medic", Belief.TEAM: 12345}, "q@localhost") == []
    service.register_service({Belief.NAME: "medic", Belief.TEAM: TEAM_AXIS}, "m@localhost")
    service.register_service({Belief.NAME: "medic", Belief.TEAM: TEAM_AXIS}, "m@localhost")
    assert service.get_service({Belief.NAME: "medic", Belief.TEAM: TEAM_AXIS}, "q@localhost") == [
        "m@localhost"
    ]


def test_wire_perception_is_compact_and_reads_back():
    import json

    from pygomas.protocol import sight, wire_perception

    seen = {"team": 200, "type": 1, "angle": 0.123456789, "distance": 12.3456789,
            "health": 80, "x": 1.23456789, "y": 0.0, "z": 9.87654321}  # fmt: skip
    perception = {
        "t": 1.5,
        "body": {
            "position": [1.23456789, 0.0, 2.0],
            "destination": None,
            "path": [[1, 2]],
            "health": 100,
        },  # fmt: skip
        "fov": [seen],
        "events": [],
    }
    wire = wire_perception(perception)
    assert wire["body"]["position"] == [1.235, 0.0, 2.0]
    assert wire["body"]["destination"] is None and wire["body"]["path"] == [[1, 2]]
    assert wire["fov"] == [[0, 200, 1, 0.1235, 12.346, 80, 1.235, 0.0, 9.877]]
    assert len(json.dumps(wire["fov"])) < len(json.dumps(perception["fov"])) / 2
    back = sight(json.loads(json.dumps(wire))["fov"][0])
    assert back["team"] == 200 and back["distance"] == 12.346 and back["z"] == 9.877
    assert sight(seen) is seen  # dicts are accepted too


async def test_a_busy_troop_handles_the_newest_perception_with_every_event(troop):
    from pygomas.agents.bditroop import BDITroop

    handled = []

    async def process(perception):
        handled.append(perception)

    troop.process_perception = process
    troop.from_manager = lambda msg: True
    queue = [
        json.dumps(perception(t=1.0, events=[{"kind": "hit", "damage": 2}])),
        json.dumps(perception(t=1.1, events=[{"kind": "pack_taken"}])),
        json.dumps(perception(t=1.2, events=[])),
    ]

    class Msg:
        def __init__(self, body):
            self.body = body

    behaviour = BDITroop.PerceptionBehaviour()
    behaviour.set_agent(troop)

    async def receive(timeout=None):  # noqa: ASYNC109 (the signature of behaviour.receive)
        return Msg(queue.pop(0)) if queue else None

    behaviour.receive = receive
    behaviour.mailbox_size = lambda: len(queue)
    await behaviour.run()
    assert len(handled) == 1
    assert handled[0]["t"] == 1.2
    assert [e["kind"] for e in handled[0]["events"]] == ["hit", "pack_taken"]


def test_the_field_of_view_is_one_belief_per_object_by_its_id(troop):
    calls = {}
    troop.bdi.set_beliefs = lambda name, values: calls.__setitem__(str(name), list(values))
    troop.apply_field_of_view(perception()["fov"])
    assert set(calls) == {"enemies_in_fov", "friends_in_fov", "packs_in_fov"}
    assert [v[0] for v in calls["enemies_in_fov"]] == [7]  # the id of the troop, not its index
    assert [v[0] for v in calls["packs_in_fov"]] == [12]
    assert calls["friends_in_fov"] == []
    assert [s.sight_id for s in troop.fov_objects] == [7, 12]
