import json

import pytest
from spade.message import Message

from pygomas.agents import bditroop
from pygomas.agents.bdisoldier import BDISoldier
from pygomas.agents.service import ServiceAgent
from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.ontology import Action, Belief, Performative, Service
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


# --- troops: DATA request/answer ---------------------------------------------------------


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


async def test_one_data_request_in_flight(troop, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(bditroop.time, "monotonic", lambda: clock[0])
    sender = behaviour_of(troop, troop.DataFromTroopBehaviour(period=1))

    await sender.run()
    await sender.run()  # no answer yet: nothing new is sent
    assert len(sender.sent) == 1
    first = sender.sent[0]
    assert first.thread == troop.data_pending
    assert first.get_metadata(str(Performative.PERFORMATIVE)) == str(Performative.DATA)

    clock[0] += bditroop.DATA_REPLY_TIMEOUT  # lost answer: sent again, with a new thread
    await sender.run()
    assert len(sender.sent) == 2
    assert sender.sent[1].thread != first.thread == "troop#data1"


async def test_late_and_foreign_answers_are_dropped(troop):
    troop.data_pending = "troop#data2"
    answer = {Action.PACKS: [], Action.FOV: [], "x": 1}
    late = message(answer, thread="troop#data1")
    foreign = message(answer, sender="intruder@localhost", thread="troop#data2")
    good = message(answer, thread="troop#data2")
    processed = []
    troop.process_data_reply = processed.append
    receiver = behaviour_of(troop, troop.DataReplyBehaviour(), [late, foreign, good])
    for _ in range(3):
        await receiver.run()
    assert len(processed) == 1
    assert troop.data_pending is None


def test_data_answer_gives_packs_and_field_of_view(troop):
    taken = []
    troop.pack_taken = lambda pack_type, quantity: taken.append((pack_type, quantity))
    seen = {}
    troop.perceive = lambda name, values: seen.__setitem__(name, values)
    fov = [
        {
            Belief.TEAM: TEAM_AXIS,
            Action.TYPE: 1,
            Action.ANGLE: 0.1,
            Action.DISTANCE: 5,
            Belief.HEALTH: 80,
            Action.X: 1,
            Action.Y: 0,
            Action.Z: 2,
        }
    ]
    pack = {Action.TYPE: PACK_MEDICPACK, Action.QTY: 20}
    # a pack as a dict, and as a string (managers before 0.6.0)
    troop.process_data_reply({Action.PACKS: [pack, json.dumps(pack)], Action.FOV: fov})
    assert taken == [(PACK_MEDICPACK, 20)] * 2
    assert seen[Belief.ENEMIES_IN_FOV] == [(0, 1, 0.1, 5.0, 80, (1.0, 0.0, 2.0))]
    assert seen[Belief.FRIENDS_IN_FOV] == seen[Belief.PACKS_IN_FOV] == []


async def test_only_the_manager_can_hurt_a_troop(troop):
    troop.health = 100
    troop.perform_injury_action = lambda: None
    shot = {Action.DEC_HEALTH: 30}
    responder = behaviour_of(
        troop,
        troop.ShootResponderBehaviour(period=0),
        [message(shot, sender="cheater@localhost"), message(shot)],
    )
    await responder.run()
    assert troop.health == 100
    await responder.run()
    assert troop.health == 70


# --- troops: requests to the service agent -----------------------------------------------


async def run_service_request(troop, replies):
    behaviours = []
    troop.add_behaviour = lambda b, template=None: behaviours.append((b, template))
    troop.service_jid = "cservice@localhost"
    beliefs = {}
    troop.bdi.set_belief = lambda name, *args: beliefs.__setitem__(name, args)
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
