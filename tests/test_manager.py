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


# Medic and ammo packs live in the manager (no XMPP agent per pack).

from pygomas.packs.pack import (  # noqa: E402
    PACK_AMMOPACK,
    PACK_AUTODESTROY_TIMEOUT,
    PACK_MEDICPACK,
    PACK_OBJPACK,
)


class SendSpy:
    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(msg)


def test_a_dropped_pack_is_on_the_map(game):
    pack = game.add_pack("medicpack_m_1@localhost", PACK_MEDICPACK, TEAM_ALLIED, 10, 0, 20, now=0)
    assert game.din_objects["medicpack_m_1@localhost"] is pack
    assert (pack.position.x, pack.position.z) == (10, 20)
    assert pack.expires_at == PACK_AUTODESTROY_TIMEOUT
    assert game.game_statistic.team_statistic[TEAM_ALLIED].packs[PACK_MEDICPACK].delivered == 1


def test_packs_have_different_render_ids(game):
    ids = {
        game.add_pack(f"ammopack_f_{i}@localhost", PACK_AMMOPACK, TEAM_AXIS, i, 0, i).render_id
        for i in range(2000)
    }
    assert len(ids) == 2000 and 1 not in ids  # 1 is the flag


@pytest.mark.parametrize(
    "name, type_, x",
    [
        ("flag@localhost", PACK_OBJPACK, 1.0),  # troops cannot drop flags
        ("weird@localhost", 4242, 1.0),
        ("nan@localhost", PACK_MEDICPACK, float("nan")),
    ],
)
def test_invalid_packs_are_ignored(game, name, type_, x):
    assert game.add_pack(name, type_, TEAM_ALLIED, x, 0, 1) is None
    assert name not in game.din_objects


def test_a_pack_name_cannot_be_reused(game):
    first = game.add_pack("p@localhost", PACK_MEDICPACK, TEAM_ALLIED, 1, 0, 1)
    assert game.add_pack("p@localhost", PACK_AMMOPACK, TEAM_AXIS, 5, 0, 5) is None
    assert game.din_objects["p@localhost"] is first


def test_packs_expire(game):
    game.add_pack("old@localhost", PACK_MEDICPACK, TEAM_ALLIED, 1, 0, 1, now=0)
    game.add_pack("new@localhost", PACK_AMMOPACK, TEAM_ALLIED, 1, 0, 1, now=10)
    game.remove_expired_packs(now=PACK_AUTODESTROY_TIMEOUT)
    assert list(game.din_objects) == ["new@localhost"]
    stats = game.game_statistic.team_statistic[TEAM_ALLIED].packs[PACK_MEDICPACK]
    assert stats.not_taken == 1


async def test_a_troop_takes_a_pack_without_messages_to_the_pack(game):
    game.agents["shooter@localhost"].health = 50
    game.add_pack("medicpack_m_1@localhost", PACK_MEDICPACK, TEAM_ALLIED, 129, 0, 128)
    spy = SendSpy()
    taken = await game.check_objects_at_step("shooter@localhost", spy)
    assert len(taken) == 1
    assert "medicpack_m_1@localhost" not in game.din_objects
    assert spy.sent == []  # the pack is not an agent: nobody to tell
    game.remove_expired_packs(now=float("inf"))  # taken packs do not expire later
