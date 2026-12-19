"""The ASL actions of the troops, their behaviours and the helpers students overload."""

import json

import agentspeak as asp
import pytest
from spade.agent import Agent

from pygomas.agents.bdifieldop import BDIFieldOp
from pygomas.agents.bdimedic import BDIMedic
from pygomas.agents.bdisoldier import BDISoldier
from pygomas.config import TEAM_ALLIED, TEAM_AXIS, Config
from pygomas.map import TerrainMap
from pygomas.ontology import Belief, Performative, Service
from pygomas.packs.pack import PACK_AMMOPACK, PACK_MEDICPACK
from pygomas.utils.sight import Sight

from .test_protocol import MANAGER, behaviour_of, message
from .test_protocol import perception as wire_perception

PROGRAM = """
+!start
  <- .create_control_points([120, 0, 120], 20, 3, C);
     +points(C);
     .shuffle(C, S); +shuffled(S);
     .random_shift(C, R); +shifted(R);
     .delete(0, [1, 2, 3], D0); .delete(2, [1, 2, 3], D2); .delete(1, [1, 2, 3], D1);
     +deleted(D0, D2, D1);
     .goto([10, 0, 20]);
     .shoot(2, [30, 0, 40]);
     .look_at([1, 0, 2]);
     .turn(0.5);
     .stop;
     .register_service("radio");
     .get_service("radio");
     .get_medics; .get_fieldops; .get_backups;
     +done.
"""


def make(cls, tmp_path, program=PROGRAM, team=TEAM_ALLIED):
    asl = tmp_path / "troop.asl"
    asl.write_text(program)
    agent = cls(
        jid="troop@localhost", passwd="secret", asl=str(asl), manager_jid=MANAGER, team=team
    )
    agent.is_alive = lambda: True
    agent.added = []
    agent.add_behaviour = lambda behaviour, template=None: agent.added.append(behaviour)
    agent.map = TerrainMap()
    agent.map.load_map("map_arena", Config())
    agent.movement.set_size(agent.map.get_size_x(), agent.map.get_size_z())
    return agent


def run_goal(agent, goal="start", steps=200):
    bdi = agent.bdi_agent
    bdi.call(asp.Trigger.addition, asp.GoalType.achievement, asp.Literal(goal),
             asp.runtime.Intention())  # fmt: skip
    for _ in range(steps):
        if not bdi.step():
            break


def args(agent, name, arity=1):
    """Arguments of the first belief ``name/arity`` (with the belief events still queued)."""
    for b in agent.bdi._pending_beliefs((str(name), arity)):
        return tuple(b.args)
    return None


def commands(agent):
    out = []
    while not agent._commands.empty():
        out.append(agent._commands.get_nowait())
    return out


@pytest.fixture
def soldier(tmp_path):
    return make(BDISoldier, tmp_path)


def test_every_action_of_the_asl(soldier):
    run_goal(soldier)
    assert args(soldier, "done", 0) == ()
    assert [c["cmd"] for c in commands(soldier)] == ["goto", "shoot", "look_at", "turn", "stop"]
    points = args(soldier, "points")[0]
    assert len(points) == 3 and all(soldier.map.can_walk(int(p[0]), int(p[2])) for p in points)
    assert sorted(args(soldier, "shuffled")[0]) == sorted(points)
    assert sorted(args(soldier, "shifted")[0]) == sorted(points)
    assert args(soldier, "deleted", 3) == ((2, 3), (1, 2), (1, 3))
    # register_service + 4 service requests
    assert len(soldier.added) == 5


async def test_service_requests_become_beliefs(soldier):
    run_goal(soldier)
    requests = soldier.added[1:]
    service = "cservice@localhost"
    answers = [["a@localhost"], ["m@localhost"], ["f@localhost"], ["s@localhost", "t@localhost"]]
    for behaviour, answer in zip(requests, answers, strict=True):
        await behaviour_of(soldier, behaviour, [message(answer, sender=service)]).run()
    assert args(soldier, "radio") == (("a@localhost",),)
    assert args(soldier, Belief.MY_MEDICS) == (("m@localhost",),)
    assert args(soldier, Belief.MY_FIELDOPS) == (("f@localhost",),)
    assert args(soldier, Belief.MY_BACKUPS) == (("s@localhost", "t@localhost"),)
    assert (soldier.medics_count, soldier.fieldops_count, soldier.soldiers_count) == (1, 1, 2)


async def test_answers_from_others_are_not_services(soldier):
    soldier.request_service(Service.MEDIC, Belief.MY_MEDICS, count_attr="medics_count")
    behaviour = behaviour_of(
        soldier, soldier.added[-1], [message(["x@localhost"], sender="intruder@localhost")]
    )
    await behaviour.run()
    assert args(soldier, Belief.MY_MEDICS) == ((),)
    # a dead troop does not ask
    soldier.is_alive = lambda: False
    soldier.request_service(Service.MEDIC, Belief.MY_MEDICS)
    behaviour = behaviour_of(soldier, soldier.added[-1])
    await behaviour.run()
    assert behaviour.sent == []


@pytest.mark.parametrize("cls, pack", [(BDIMedic, PACK_MEDICPACK), (BDIFieldOp, PACK_AMMOPACK)])
async def test_medics_and_fieldops_drop_their_packs(tmp_path, cls, pack):
    action = ".cure" if pack == PACK_MEDICPACK else ".reload"
    agent = make(cls, tmp_path, "+!start <- {}.".format(action))
    run_goal(agent)
    assert commands(agent) == [{"cmd": "drop"}]
    await (agent.create_medic_pack() if pack == PACK_MEDICPACK else agent.create_ammo_pack())
    assert commands(agent) == [{"cmd": "drop"}]


def test_getters_and_helpers(soldier):
    assert (soldier.get_health(), soldier.get_ammo(), soldier.get_power()) == (
        soldier.health,
        soldier.ammo,
        soldier.power,
    )
    soldier.add_service_type("Radio")
    soldier.add_service_type("radio")
    assert soldier.service_types == ["radio"]
    soldier.service_types = None
    soldier.add_service_type("x")
    assert soldier.service_types == ["x"]
    soldier.movement.position.x = soldier.movement.position.z = 2  # in the border wall
    assert not soldier.check_static_position()
    assert soldier.check_static_position(20, 20)


def test_escape_without_a_walkable_point(soldier, monkeypatch):
    monkeypatch.setattr(soldier.map, "can_walk", lambda x, z: False)
    assert soldier.generate_escape_position() is None
    soldier.aimed_agent = object()
    soldier.perform_escape_action()
    assert soldier.aimed_agent is None
    soldier.perform_injury_action()
    soldier.perform_look_action()


def seen(team, type_=1, x=5.0):
    s = Sight()
    s.team, s.type = team, type_
    s.position.x, s.position.z = x, 7.0
    return s


def test_aiming(soldier):
    assert not soldier.get_agent_to_aim()
    friend, pack, enemy = seen(TEAM_ALLIED), seen(0, PACK_MEDICPACK), seen(TEAM_AXIS)
    soldier.fov_objects = [pack, friend]
    assert not soldier.get_agent_to_aim() and not soldier.have_agent_to_shot()
    soldier.perform_aim_action()
    assert commands(soldier) == []
    soldier.fov_objects = [pack, friend, enemy]
    assert soldier.get_agent_to_aim() and soldier.aimed_agent is enemy
    soldier.perform_aim_action()
    assert commands(soldier) == [{"cmd": "look_at", "x": 5.0, "y": 0.0, "z": 7.0}]


def test_events_of_a_perception(soldier):
    assert not soldier.apply_event({"kind": "hit", "damage": 3})
    assert soldier.apply_event({"kind": "died"})
    soldier.apply_event({"kind": "pack_taken", "type": PACK_AMMOPACK, "qty": 20})
    assert [str(a) for a in args(soldier, Belief.PACK_TAKEN, 2)] == [str(Service.AMMO), "20"]
    soldier.apply_event({"kind": "belief", "name": "flag_taken", "args": []})
    assert args(soldier, "flag_taken", 0) == ()
    soldier.apply_event({"kind": "belief_removed", "name": "flag_taken", "args": []})
    assert args(soldier, "flag_taken", 0) is None
    soldier.apply_event({"kind": "something new"})
    soldier.bdi = None
    assert not soldier.apply_event({"kind": "destination", "position": [1, 0, 1]})


def test_a_field_of_view_without_a_mind(soldier):
    soldier.bdi = None
    soldier.aimed_agent = object()
    soldier.apply_field_of_view([])
    assert soldier.aimed_agent is None and soldier.fov_objects == []


# ---------------------------------------------------------------------------- behaviours


def performative(msg):
    return msg.get_metadata(str(Performative.PERFORMATIVE))


async def test_start_adds_the_behaviours(soldier, monkeypatch):
    async def started(self, auto_register=True, **kw):
        pass

    monkeypatch.setattr(Agent, "start", started)
    soldier.services = ["backup"]
    await soldier.start()
    names = {type(b).__name__ for b in soldier.added}
    assert {
        "CreateBasicTroopBehaviour", "InitResponderBehaviour", "ObjectiveBehaviour",
        "PerceptionBehaviour", "GameFinishedBehaviour", "InspectBehaviour",
        "CommandSenderBehaviour", "RegisterBehaviour",
    } <= names  # fmt: skip


async def test_join_registers_the_services_of_the_troop(soldier):
    soldier.service_types = ["radio"]
    await behaviour_of(soldier, soldier.CreateBasicTroopBehaviour(period=1)).run()
    soldier.team = TEAM_AXIS
    await behaviour_of(soldier, soldier.CreateBasicTroopBehaviour(period=1)).run()
    assert len(soldier.added) == 4  # radio + allied, radio + axis


async def test_the_objective_starts_the_match(soldier):
    resumed = []
    soldier.resume_bdi = lambda: resumed.append(True)
    perception = wire_perception(events=[])
    behaviour = behaviour_of(
        soldier,
        soldier.ObjectiveBehaviour(),
        [
            message({"beliefs": {}, "perception": perception}, sender="intruder@localhost"),
            message("[]"),
            message({"beliefs": {"flag": [1, 0, 2], "mode": "ctf"}, "perception": perception}),
        ],
    )
    for _ in range(3):
        await behaviour.run()
    assert args(soldier, "flag") == ((1, 0, 2),)
    assert str(args(soldier, Belief.NAME)[0]) == soldier.name
    assert resumed == [True]


async def test_the_objective_of_a_troop_without_a_mind(soldier):
    soldier.bdi = None
    soldier.resume_bdi = lambda: None
    perception = wire_perception(events=[])
    behaviour = behaviour_of(
        soldier,
        soldier.ObjectiveBehaviour(),
        [message({"beliefs": {"a": 1}, "perception": perception})],
    )
    await behaviour.run()


async def test_inspection_answers_the_manager(soldier):
    behaviour = behaviour_of(
        soldier,
        soldier.InspectBehaviour(),
        [
            message({"since": "x", "plans": False}, thread="t1"),
            message("not json"),
            message({}, sender="intruder@localhost"),
        ],
    )
    for _ in range(4):
        await behaviour.run()
    assert len(behaviour.sent) == 1
    reply = behaviour.sent[0]
    assert performative(reply) == str(Performative.INSPECTION) and reply.thread == "t1"
    assert json.loads(reply.body)["troop"] == "troop"


async def test_the_end_of_the_match(soldier):
    died = []

    async def die():
        died.append(True)

    soldier.die = die
    behaviour = behaviour_of(
        soldier,
        soldier.GameFinishedBehaviour(),
        [message("{}", sender="intruder@localhost"), message("{}")],
    )
    await behaviour.run()
    assert died == []
    await behaviour.run()
    assert died == [True]


async def test_dying(soldier, monkeypatch):
    stopped = []

    async def deregister():
        stopped.append("deregister")

    async def stop():
        stopped.append("stop")

    soldier.deregister_agent = deregister
    soldier.stop = stop
    soldier.perceptions = 3
    soldier.apply_perception = lambda perception: True
    await soldier.process_perception({})
    assert stopped == ["deregister", "stop"] and not soldier.alive
    soldier.is_alive = lambda: False
    await soldier.die()  # already dead
    assert stopped == ["deregister", "stop"]


async def test_the_map_arrives(soldier):
    soldier.map = None
    soldier.join_behaviour = soldier.CreateBasicTroopBehaviour(period=1)
    behaviour = behaviour_of(
        soldier,
        soldier.InitResponderBehaviour(),
        [message({"map": "map_arena"}, sender="intruder@localhost"), message({"map": "map_arena"})],
    )
    await behaviour.run()
    assert soldier.map is None
    await behaviour.run()
    assert soldier.map.get_size_x() == 256 and soldier.path_finder is not None
    assert soldier.movement.max_x <= 256


async def test_the_command_sender_wakes_up_without_commands(soldier, monkeypatch):
    import pygomas.agents.bditroop as bditroop

    async def timeout(awaitable, timeout):  # noqa: ASYNC109 (same signature)
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(bditroop.asyncio, "wait_for", timeout)
    sender = behaviour_of(soldier, soldier.CommandSenderBehaviour())
    await sender.run()
    assert sender.sent == []


async def test_the_services_of_an_agent(soldier):
    soldier.register_service("radio")
    soldier.deregister_service("radio")
    register, deregister = soldier.added[-2:]
    for behaviour in (register, deregister):
        behaviour = behaviour_of(soldier, behaviour)
        await behaviour.run()
        (msg,) = behaviour.sent
        assert str(msg.to) == soldier.service_jid
        assert json.loads(msg.body) == {Belief.NAME: "radio", Belief.TEAM: TEAM_ALLIED}
    assert [performative(b.sent[0]) for b in (register, deregister)] == [
        str(Performative.REGISTER_SERVICE),
        str(Performative.DEREGISTER_SERVICE),
    ]


async def test_an_agent_leaves_the_service_agent(soldier):
    async def join(timeout=None):  # noqa: ASYNC109 (same signature)
        await behaviour_of(soldier, soldier.added[-1]).run()

    original = soldier.add_behaviour

    def add(behaviour, template=None):
        original(behaviour, template)
        behaviour.join = join

    soldier.add_behaviour = add
    await soldier.deregister_agent()
    assert performative(soldier.added[-1].sent[0]) == str(Performative.DEREGISTER_AGENT)


async def test_a_dead_agent_sends_nothing(soldier, monkeypatch):
    sent = []

    async def send(self, msg):
        sent.append(msg)

    monkeypatch.setattr(Agent, "send", send)
    await soldier.send(message("{}"))
    soldier.is_alive = lambda: False
    await soldier.send(message("{}"))
    assert len(sent) == 1
