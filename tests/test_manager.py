import pytest

from pygomas import manager as manager_module
from pygomas.agents.bditroop import CLASS_SOLDIER
from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.manager import Manager, MicroAgent
from pygomas.utils.vector import Vector3D


def micro(jid, team, x, z, heading=(1, 0, 0)):
    agent = MicroAgent()
    agent.jid = jid
    agent.team = team
    agent.type = CLASS_SOLDIER
    agent.health = 100
    agent.locate.position = Vector3D(x=x, y=0, z=z)
    agent.locate.heading = Vector3D(x=heading[0], y=heading[1], z=heading[2])
    return agent


@pytest.fixture
def game():
    mgr = Manager(name="cmanager@localhost", map_name="map_arena")
    mgr.map.load_map("map_arena", mgr.config)
    # Open area in the middle of map_arena.
    for agent in (
        micro("shooter@localhost", TEAM_ALLIED, 128, 128),
        micro("enemy@localhost", TEAM_AXIS, 140, 128),
        micro("behind@localhost", TEAM_AXIS, 100, 128),
    ):
        mgr.agents[agent.jid] = agent
    return mgr


def test_open_area_has_no_walls(game):
    for x in range(100, 141):
        assert game.map.can_walk(x, 128)


def test_shoot_hits_agent_in_line(game, monkeypatch):
    monkeypatch.setattr(manager_module.random, "random", lambda: 1.0)  # never miss
    victim = game.shoot("shooter@localhost", Vector3D(x=140, y=0, z=128))
    assert victim is game.agents["enemy@localhost"]


def test_shoot_can_miss(game, monkeypatch):
    monkeypatch.setattr(manager_module.random, "random", lambda: 0.0)  # always miss
    assert game.shoot("shooter@localhost", Vector3D(x=140, y=0, z=128)) is None


def test_dead_agents_cannot_be_hit(game, monkeypatch):
    monkeypatch.setattr(manager_module.random, "random", lambda: 1.0)
    game.agents["enemy@localhost"].health = 0
    assert game.shoot("shooter@localhost", Vector3D(x=140, y=0, z=128)) is None


def test_field_of_view_only_sees_ahead(game):
    seen = game.look("shooter@localhost")
    assert len(seen) == 1
    assert (seen[0]["x"], seen[0]["team"]) == (140, TEAM_AXIS)


def test_check_game_finished_needs_flag_in_allied_base(game):
    shooter = game.agents["shooter@localhost"]
    assert not game.check_game_finished("shooter@localhost")
    shooter.is_carrying_objective = True
    base = game.map.allied_base
    shooter.locate.position = Vector3D(
        x=(base.init.x + base.end.x) / 2, y=0, z=(base.init.z + base.end.z) / 2
    )
    assert game.check_game_finished("shooter@localhost")
