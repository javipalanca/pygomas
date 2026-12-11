from pathlib import Path


import pygomas
from pygomas.agents.bdisoldier import BDISoldier
from pygomas.config import TEAM_ALLIED, Config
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


def test_escape_asks_the_manager_to_walk_to_a_walkable_point():
    agent = troop(TEAM_ALLIED, "map_arena")
    agent.is_alive = lambda: True
    agent.movement.position.x, agent.movement.position.z = 128, 128
    for _ in range(20):
        d = agent.generate_escape_position()
        assert agent.check_static_position(d.x, d.z)
        assert abs(d.x - 128) <= 50 and abs(d.z - 128) <= 50
        command = agent._commands.get_nowait()
        assert command == {"cmd": "goto", "x": d.x, "y": d.y, "z": d.z}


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
