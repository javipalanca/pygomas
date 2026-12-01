import asyncio
import time
from pathlib import Path

import pytest

import pygomas
from pygomas.agents.bdisoldier import BDISoldier
from pygomas.config import TEAM_ALLIED, TEAM_AXIS, TEAM_NONE
from pygomas.ontology import Belief
from pygomas.utils.sight import Sight

ASL = str(Path(pygomas.__file__).parent / "ASL" / "bdisoldier.asl")


def sight(idx, team, distance):
    s = Sight()
    s.sight_id, s.team, s.type, s.angle, s.distance, s.health = idx, team, 1, 0.1, distance, 100
    s.position.x, s.position.z = 10.0, float(idx)
    return s


def apply(troop):
    buffer = troop.bdi_intention_buffer
    n = len(buffer)
    for trigger, goal_type, term, intention in list(buffer):
        troop.bdi_agent.call(trigger, goal_type, term, intention)
    buffer.clear()
    return n


@pytest.fixture
def troop():
    return BDISoldier(jid="t@localhost", passwd="x", asl=ASL, team=TEAM_ALLIED)


def test_fov_beliefs_cost_2k_events_and_are_cleared(troop):
    enemies = [sight(i, TEAM_AXIS, 10.0) for i in range(20)]
    troop.update_fov_beliefs(enemies)
    assert apply(troop) == 20
    assert len(troop.bdi_agent.beliefs[(str(Belief.ENEMIES_IN_FOV), 6)]) == 20

    moved = [sight(i, TEAM_AXIS, 11.0) for i in range(20)]
    troop.update_fov_beliefs(moved)
    assert apply(troop) == 40  # 20 removals + 20 additions (it was 420 before)

    troop.update_fov_beliefs(moved)
    assert apply(troop) == 0  # nothing changed, nothing to do

    troop.update_fov_beliefs([sight(0, TEAM_NONE, 5.0), sight(1, TEAM_ALLIED, 3.0)])
    assert apply(troop) == 22
    assert not troop.bdi_agent.beliefs[(str(Belief.ENEMIES_IN_FOV), 6)]  # no stale enemies
    assert len(troop.bdi_agent.beliefs[(str(Belief.PACKS_IN_FOV), 6)]) == 1
    assert len(troop.bdi_agent.beliefs[(str(Belief.FRIENDS_IN_FOV), 6)]) == 1


async def test_idle_bdi_sleeps_and_wakes_up_on_events(troop):
    troop.resume_bdi()
    steps = 0
    step = troop.bdi_agent.step

    def counting_step():
        nonlocal steps
        steps += 1
        return step()

    troop.bdi_agent.step = counting_step
    # Settle the initial goals, then measure an idle period.
    for _ in range(200):
        if troop.bdi._idle():
            break
        await troop.bdi.run()
    steps = 0
    end = time.monotonic() + 0.3
    while time.monotonic() < end:
        await troop.bdi.run()
    assert steps <= 10  # it used to be thousands per second

    # A new belief wakes the cycle up immediately instead of after the idle timeout.
    sleeper = asyncio.ensure_future(troop.bdi.run())
    await asyncio.sleep(0.01)
    started = time.monotonic()
    troop.bdi.set_belief("something_new", 1)
    await sleeper
    assert time.monotonic() - started < 0.05
