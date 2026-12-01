"""The optimised JPS must return exactly the same paths as before."""

import random

import pytest
from loguru import logger

from pygomas.algorithms.jps import JPSAlgorithm
from pygomas.config import Config
from pygomas.map import TerrainMap

from .legacy_jps import JPSAlgorithm as LegacyJPS


@pytest.fixture(autouse=True)
def quiet():
    logger.disable("pygomas")
    yield
    logger.enable("pygomas")


@pytest.mark.parametrize("map_name", ["map_01", "map_04", "map_arena"])
def test_paths_are_unchanged(map_name):
    terrain = TerrainMap()
    terrain.load_map(map_name, Config())
    grid = terrain.cost_terrain[:, :, 1]
    new, old = JPSAlgorithm(grid), LegacyJPS(grid)
    rnd = random.Random(5)
    walkable = [
        (x, z)
        for x in range(0, terrain.get_size_x(), 3)
        for z in range(0, terrain.get_size_z(), 3)
        if terrain.can_walk(x, z)
    ]
    for _ in range(25):
        start, goal = rnd.choice(walkable), rnd.choice(walkable)
        assert new.get_path(start, goal) == old.get_path(start, goal), (start, goal)


def test_cached_paths_are_independent_copies():
    terrain = TerrainMap()
    terrain.load_map("map_01", Config())
    finder = JPSAlgorithm(terrain.cost_terrain[:, :, 1])
    first = finder.get_path((24, 24), (184, 144))
    first.append("garbage")  # callers turn paths into deques and consume them
    assert finder.get_path((24, 24), (184, 144)) == first[:-1]
