from pathlib import Path

import pytest

import pygomas
from pygomas.agents.bdisoldier import BDISoldier
from pygomas.config import TEAM_ALLIED, TEAM_AXIS, Config
from pygomas.map import TerrainMap
from pygomas.utils.mobile import Mobile

ASL = str(Path(pygomas.__file__).parent / "ASL" / "bdisoldier.asl")


def troop(team, map_name="map_01"):
    agent = BDISoldier(jid=f"t{team}@localhost", passwd="secret", asl=ASL, team=team)
    agent.map = TerrainMap()
    agent.map.load_map(map_name, Config())
    agent.movement = Mobile()
    agent.movement.set_size(agent.map.get_size_x(), agent.map.get_size_z())
    return agent


@pytest.mark.parametrize("team", [TEAM_ALLIED, TEAM_AXIS])
def test_spawn_on_a_free_cell_inside_the_base(team):
    agent = troop(team)
    base = agent.map.allied_base if team == TEAM_ALLIED else agent.map.axis_base
    for _ in range(200):
        agent.generate_spawn_position()
        x, z = int(agent.movement.position.x), int(agent.movement.position.z)
        assert base.init.x <= x < base.end.x and base.init.z <= z < base.end.z
        assert agent.map.cost_terrain[x, z, 1], (x, z)


def test_escape_position_is_walkable_and_sets_destination():
    agent = troop(TEAM_ALLIED, "map_arena")
    agent.movement.position.x, agent.movement.position.z = 128, 128
    for _ in range(20):
        agent.generate_escape_position()
        d = agent.movement.destination
        assert agent.check_static_position(d.x, d.z)
        assert abs(d.x - 128) <= 50 and abs(d.z - 128) <= 50


async def test_troop_repeats_init_until_the_match_starts():
    """An INIT sent before the manager is online is lost, so the troop repeats it."""
    from pygomas.agents.bditroop import JOIN_RETRY
    from pygomas.ontology import Performative

    agent = troop(TEAM_ALLIED)
    join = agent.CreateBasicTroopBehaviour(period=JOIN_RETRY)
    join.set_agent(agent)
    sent = []

    async def send(msg):
        sent.append(msg)

    join.send = send
    await join.run()
    await join.run()
    inits = [m for m in sent if m.get_metadata(str(Performative.PERFORMATIVE)) == str(Performative.INIT)]
    assert len(inits) == 2 and all(str(m.to) == agent.manager for m in inits)
