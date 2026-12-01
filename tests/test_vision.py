"""The optimised field of view / ray casting must return exactly what the old code did."""

import random

import pytest
from loguru import logger

from pygomas.agents.bditroop import CLASS_SOLDIER
from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.manager import DinObject, Manager, MicroAgent
from pygomas.packs.pack import PACK_MEDICPACK
from pygomas.utils.vector import Vector3D

from .legacy_vision import LegacyVision


def build(map_name, n_agents, n_packs, seed):
    rnd = random.Random(seed)
    mgr = Manager(name="cmanager@localhost", map_name=map_name)
    mgr.map.load_map(map_name, mgr.config)
    free = [
        (x, z)
        for x in range(mgr.map.get_size_x())
        for z in range(mgr.map.get_size_z())
        if mgr.map.can_walk(x, z)
    ]
    for i in range(n_agents):
        a = MicroAgent()
        a.jid = f"a{i}@localhost"
        a.team = TEAM_ALLIED if i % 2 else TEAM_AXIS
        a.type = CLASS_SOLDIER
        a.health = rnd.choice([0, 50, 100])
        x, z = rnd.choice(free)
        a.locate.position = Vector3D(x=x + rnd.random(), y=0, z=z + rnd.random())
        a.locate.heading = Vector3D(x=rnd.uniform(-1, 1), y=0, z=rnd.uniform(-1, 1))
        mgr.agents[a.jid] = a
    for i in range(n_packs):
        d = DinObject()
        d.jid = f"pack{i}"
        d.type = PACK_MEDICPACK
        x, z = rnd.choice(free)
        d.position = Vector3D(x=x, y=0, z=z)
        mgr.din_objects[d.jid] = d
    return mgr


@pytest.fixture(autouse=True)
def quiet():
    logger.disable("pygomas")
    yield
    logger.enable("pygomas")


@pytest.mark.parametrize("map_name", ["map_arena", "map_01", "map_04"])
def test_field_of_view_is_unchanged(map_name):
    mgr = build(map_name, n_agents=60, n_packs=15, seed=7)
    legacy = LegacyVision(mgr)
    seen = 0
    for jid in mgr.agents:
        new = [(s.m_id, s.distance, s.angle) for s in mgr.get_objects_in_field_of_view(jid)]
        old = [(s.m_id, s.distance, s.angle) for s in legacy.get_objects_in_field_of_view(jid)]
        assert new == old, jid
        seen += len(new)
    assert seen > 0  # the scenario actually exercises visibility


@pytest.mark.parametrize("map_name", ["map_arena", "map_01"])
def test_ray_casting_is_unchanged(map_name):
    mgr = build(map_name, n_agents=0, n_packs=0, seed=1)
    legacy = LegacyVision(mgr)
    rnd = random.Random(3)
    size = mgr.map.get_size_x()
    for _ in range(2000):
        origin = Vector3D(x=rnd.uniform(0, size), y=0, z=rnd.uniform(0, size))
        vector = Vector3D(x=rnd.uniform(-60, 60), y=0, z=rnd.uniform(-60, 60))
        limit = rnd.choice([1e10, rnd.uniform(0, 80)])
        assert mgr.intersect_with_walls(origin, vector, limit) == legacy.intersect_with_walls(
            origin, vector, limit
        )
