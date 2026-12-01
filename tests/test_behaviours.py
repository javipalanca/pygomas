import pytest

from pygomas.agents.bdisoldier import BDISoldier
from pygomas.behaviours import CyclicBehaviour, PeriodicBehaviour, ResilientBDIBehaviour


class Flaky(CyclicBehaviour):
    def __init__(self):
        super().__init__()
        self.calls = 0

    async def run(self):
        self.calls += 1
        if self.calls == 1:
            raise KeyError("unknown agent")


async def test_cyclic_behaviour_survives_exceptions():
    behaviour = Flaky()
    await behaviour.run()  # raises inside, logged, not propagated
    await behaviour.run()
    assert behaviour.calls == 2
    assert not behaviour.is_killed()


async def test_subclass_of_subclass_is_wrapped_once():
    class Child(Flaky):
        async def run(self):
            await super().run()
            raise ValueError("child")

    behaviour = Child()
    await behaviour.run()
    assert behaviour.calls == 1


async def test_periodic_behaviour_survives_exceptions():
    class Boom(PeriodicBehaviour):
        async def run(self):
            raise RuntimeError("boom")

    await Boom(period=1).run()


class BoomSoldier(BDISoldier):
    def add_custom_actions(self, actions):
        super().add_custom_actions(actions)

        @actions.add(".boom", 0)
        def _boom(agent, term, intention):
            raise KeyError("bug in a custom action")
            yield


ASL = """
!start.
!other.
!bug.
+!start <- ?missing(X); +never.
+!bug <- .boom; +never.
+!other <- +done.
+done <- +still_reasoning.
"""


@pytest.fixture
def soldier(tmp_path):
    asl = tmp_path / "troop.asl"
    asl.write_text(ASL)
    agent = BoomSoldier(jid="boom@localhost", passwd="secret", asl=str(asl))
    agent.resume_bdi()
    return agent


async def test_bdi_survives_plan_failures(soldier):
    assert isinstance(soldier.bdi, ResilientBDIBehaviour)
    for _ in range(20):
        await soldier.bdi.run()  # a failed test goal and a crashing action must not escape
    assert soldier.bdi.get_belief("done")
    assert soldier.bdi.get_belief("still_reasoning")
    assert not soldier.bdi.get_belief("never")
