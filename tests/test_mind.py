"""The mind of a troop in the web viewer: troop, manager and web server."""

import asyncio
import json

import aiohttp
import pytest
from spade.message import Message

from pygomas.agents import inspection
from pygomas.agents.bdisoldier import BDISoldier
from pygomas.config import TEAM_AXIS
from pygomas.ontology import Performative
from pygomas.web import WebViewer

from tests.test_manager import Spy, init, mgr, started  # noqa: F401 (fixture)
from tests.test_protocol import MANAGER, behaviour_of, message

PROGRAM = """
count(0).
+!start <- .print("hello"); +ready; !step.
+!step : count(N) & N < 2 <- -+count(N + 1); !step.
+!step <- .print("done").
"""


@pytest.fixture
def troop(tmp_path):
    asl = tmp_path / "mind.asl"
    asl.write_text(PROGRAM)
    agent = BDISoldier(jid="troop@localhost", passwd="secret", asl=str(asl), manager_jid=MANAGER)
    agent.is_alive = lambda: True
    return agent


def run_program(agent, goal="start", steps=50):
    import agentspeak as asp

    bdi = agent.bdi_agent
    bdi.call(asp.Trigger.addition, asp.GoalType.achievement, asp.Literal(goal),
             asp.runtime.Intention())  # fmt: skip
    for _ in range(steps):
        if not bdi.step():
            break


def test_mind_without_looking_costs_nothing(troop):
    assert troop.bdi_agent.publish is None
    run_program(troop)
    assert troop.mind_tracer.seq == 0  # nothing recorded while nobody looks


def test_mind_reports_beliefs_plans_and_the_trace(troop):
    first = inspection.mind(troop, since=0)
    assert first["troop"] == "troop" and first["asl"] == "mind.asl"
    assert {"text": "count(0)", "source": "self"} in first["beliefs"]
    assert [p["event"] for p in first["plans"]] == ["+!start", "+!step", "+!step"]
    assert first["trace"] == []
    run_program(troop)  # traced from the first request on
    after = inspection.mind(troop, since=first["seq"], plans=False)
    kinds = [e["kind"] for e in after["trace"]]
    assert "plan.selected" in kinds and "action" in kinds and "belief.added" in kinds
    assert "plans" not in after
    prints = [e["text"] for e in after["trace"] if e.get("action") == ".print"]
    assert prints == ["hello", "done"]
    assert {"text": "count(2)", "source": "self"} in after["beliefs"]
    json.dumps(after)
    # only the new steps
    assert inspection.mind(troop, since=after["seq"])["trace"] == []


def test_tracing_stops_when_nobody_looks(troop, monkeypatch):
    inspection.mind(troop)
    assert troop.bdi_agent.publish is not None
    troop.mind_tracer.idle()
    assert troop.bdi_agent.publish is not None  # still looked at
    monkeypatch.setattr(inspection, "TRACE_IDLE", -1)
    troop.mind_tracer.idle()
    assert troop.bdi_agent.publish is None


async def test_the_troop_answers_only_the_manager(troop):
    ask = message({"since": 0}, thread="t1")
    ask.set_metadata(str(Performative.PERFORMATIVE), str(Performative.INSPECT))
    intruder = message({"since": 0}, sender="intruder@localhost", thread="t2")
    b = behaviour_of(troop, troop.InspectBehaviour(), [intruder, ask])
    await b.run()
    await b.run()
    assert len(b.sent) == 1
    reply = b.sent[0]
    assert reply.thread == "t1" and str(reply.to) == MANAGER
    assert reply.get_metadata("performative") == str(Performative.INSPECTION)
    assert json.loads(reply.body)["troop"] == "troop"


async def test_the_manager_asks_the_troop(mgr):  # noqa: F811
    await started(mgr)
    sent = []

    async def send(msg):
        sent.append(msg)
        answer = Message(to=MANAGER, sender="a@localhost", thread=msg.thread)
        answer.body = json.dumps({"troop": "a", "seq": 3, "trace": [{"seq": 3}], "beliefs": []})
        # an answer from another troop with the same thread is ignored
        fake = Message(to=MANAGER, sender="x@localhost", thread=msg.thread)
        fake.body = json.dumps({"troop": "evil"})
        asyncio.get_running_loop().call_soon(mgr.handle_inspection, fake)
        asyncio.get_running_loop().call_soon(mgr.handle_inspection, answer)

    mgr.send = send
    status, data = await mgr.inspect_troop("a", since=0)
    assert status == 200 and data["troop"] == "a" and data["alive"]
    assert json.loads(sent[0].body) == {"since": 0, "plans": True}
    assert sent[0].get_metadata("performative") == str(Performative.INSPECT)
    assert mgr._inspections == {}
    assert (await mgr.inspect_troop("nobody"))[0] == 404

    # a dead troop shows the last thing it told (without the old trace)
    mgr.world.kill(mgr.world.troops["a@localhost"])
    status, data = await mgr.inspect_troop("a")
    assert status == 200 and data["stale"] and not data["alive"] and data["trace"] == []
    mgr.world.kill(mgr.world.troops["x@localhost"])
    assert (await mgr.inspect_troop("x"))[0] == 410


async def test_a_troop_that_does_not_answer(mgr, monkeypatch):  # noqa: F811
    await started(mgr)

    async def send(msg):
        pass

    mgr.send = send

    async def no_wait(future, timeout):  # noqa: ASYNC109 (same signature as wait_for)
        raise asyncio.TimeoutError

    monkeypatch.setattr("pygomas.manager.asyncio.wait_for", no_wait)
    assert (await mgr.inspect_troop("a"))[0] == 504


async def test_inspection_before_the_match(mgr):  # noqa: F811
    mgr.handle_init(init("a@localhost"))
    mgr.handle_init(init("x@localhost", team=TEAM_AXIS))
    assert (await mgr.inspect_troop("a"))[0] == 409


async def test_web_route():
    calls = []

    async def inspector(name, since, plans):
        calls.append((name, since, plans))
        return 200, {"troop": name, "seq": 1}

    viewer = WebViewer(port=0)
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(viewer.url + "api/mind/a") as r:
                assert r.status == 404  # no manager: no minds
            viewer.inspector = inspector
            async with session.get(viewer.url + "api/mind/a?since=5&plans=0") as r:
                assert r.status == 200 and (await r.json())["troop"] == "a"
            async with session.get(viewer.url + "api/mind/b?since=zzz") as r:
                assert r.status == 200
        assert calls == [("a", 5, False), ("b", 0, True)]
    finally:
        await viewer.stop()
