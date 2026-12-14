import agentspeak as asp
import pytest

from pygomas.agents.bdisoldier import BDISoldier
from pygomas.behaviours import CyclicBehaviour, PeriodicBehaviour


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
    # native since spade-bdi 0.4 (pygomas used to replace the BDI behaviour for this)
    for _ in range(20):
        await soldier.bdi.run()  # a failed test goal and a crashing action must not escape
    assert soldier.bdi.get_belief("done")
    assert soldier.bdi.get_belief("still_reasoning")
    assert not soldier.bdi.get_belief("never")


class WatchingSoldier(BDISoldier):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen = []

    def add_custom_actions(self, actions):
        super().add_custom_actions(actions)

        @actions.add(".seen", 1)
        def _seen(agent, term, intention):
            self.seen.append(int(asp.grounded(term.args[0], intention.scope)))
            yield


FOV_ASL = """
+enemies_in_fov(ID,Type,Angle,Distance,Health,Position) <- .seen(ID).
"""


def enemy(idx, distance=10.0):
    return (idx, 1, 0.5, distance, 100, (10.0, 0.0, float(idx)))


def fov_beliefs(agent, name="enemies_in_fov"):
    return {
        int(str(belief.args[0]))
        for group, beliefs in agent.bdi_agent.beliefs.items()
        if group[0] == name
        for belief in beliefs
    }


async def reason_until(agent, done, max_cycles=100):
    """Run reasoning cycles until done() (each cycle advances one step of one intention)."""
    for _ in range(max_cycles):
        if done():
            return
        await agent.bdi.run()
    assert done()


@pytest.fixture
def watcher(tmp_path):
    asl = tmp_path / "troop.asl"
    asl.write_text(FOV_ASL)
    agent = WatchingSoldier(jid="watcher@localhost", passwd="secret", asl=str(asl))
    agent.resume_bdi()
    return agent


async def test_every_object_in_view_is_a_belief(watcher):
    watcher.bdi.set_beliefs("enemies_in_fov", [enemy(0), enemy(1), enemy(2)])
    await reason_until(watcher, lambda: len(watcher.seen) == 3)
    assert fov_beliefs(watcher) == {0, 1, 2}
    assert sorted(watcher.seen) == [0, 1, 2]


async def test_an_object_still_in_view_is_not_added_again(watcher):
    for _ in range(3):  # same enemies, unchanged: added once, when they came into view
        watcher.bdi.set_beliefs("enemies_in_fov", [enemy(0), enemy(1)])
        await reason_until(watcher, lambda: len(watcher.seen) == 2)
    for _ in range(5):
        await watcher.bdi.run()
    assert sorted(watcher.seen) == [0, 1]
    assert fov_beliefs(watcher) == {0, 1}


async def test_a_new_enemy_is_added_to_those_in_view(watcher):
    watcher.bdi.set_beliefs("enemies_in_fov", [enemy(0), enemy(1)])
    await reason_until(watcher, lambda: len(watcher.seen) == 2)
    watcher.bdi.set_beliefs("enemies_in_fov", [enemy(0), enemy(1), enemy(2)])
    await reason_until(watcher, lambda: len(watcher.seen) == 3)
    assert sorted(watcher.seen) == [0, 1, 2]  # only the new one fired its plan
    assert fov_beliefs(watcher) == {0, 1, 2}


async def test_an_enemy_that_moves_is_updated(watcher):
    watcher.bdi.set_beliefs("enemies_in_fov", [enemy(0), enemy(1)])
    await reason_until(watcher, lambda: len(watcher.seen) == 2)
    watcher.bdi.set_beliefs("enemies_in_fov", [enemy(0), enemy(1, distance=5.0)])
    await reason_until(watcher, lambda: len(watcher.seen) == 3)
    assert sorted(watcher.seen) == [0, 1, 1]
    assert fov_beliefs(watcher) == {0, 1}


async def test_objects_out_of_view_are_forgotten(watcher):
    watcher.bdi.set_beliefs("enemies_in_fov", [enemy(0), enemy(1)])
    await reason_until(watcher, lambda: fov_beliefs(watcher) == {0, 1})
    watcher.bdi.set_beliefs("enemies_in_fov", [enemy(1, distance=5.0)])
    await reason_until(watcher, lambda: fov_beliefs(watcher) == {1})
    watcher.bdi.set_beliefs("enemies_in_fov", [])
    await reason_until(watcher, lambda: fov_beliefs(watcher) == set())


def test_troops_do_not_trace_by_default(watcher):
    assert watcher.bdi_trace is False


async def test_add_belief_keeps_the_others_and_replace_belief_does_not(watcher):
    from pygomas.agents.bditroop import add_belief, replace_belief

    def values(name):
        return sorted(
            str(b)
            for group, beliefs in watcher.bdi_agent.beliefs.items()
            if group[0] == name
            for b in beliefs
        )

    add_belief(watcher.bdi, "spotted", 1)
    add_belief(watcher.bdi, "spotted", 2)
    add_belief(watcher.bdi, "spotted", 2)  # already believed: nothing changes
    await reason_until(watcher, lambda: len(values("spotted")) == 2)
    replace_belief(watcher.bdi, "spotted", 3)
    await reason_until(watcher, lambda: len(values("spotted")) == 1)
    assert values("spotted")[0].startswith("spotted(3)")
