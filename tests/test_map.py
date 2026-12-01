import pytest

from pygomas.algorithms.jps import JPSAlgorithm
from pygomas.config import Config
from pygomas.map import TerrainMap

MAPS = [
    "map_01",
    "map_02",
    "map_03",
    "map_04",
    "map_07",
    "map_08",
    "map_09",
    "map_10",
    "map_11",
    "map_12",
    "map_arena",
]


def load(name):
    terrain = TerrainMap()
    terrain.load_map(name, Config())
    return terrain


def test_load_map_01():
    terrain = load("map_01")
    assert (terrain.get_size_x(), terrain.get_size_z()) == (256, 256)
    assert (terrain.get_target_x(), terrain.get_target_z()) == (184, 144)
    assert (terrain.allied_base.init.x, terrain.allied_base.init.z) == (8, 8)
    assert (terrain.allied_base.end.x, terrain.allied_base.end.z) == (40, 40)
    assert (terrain.axis_base.init.x, terrain.axis_base.init.z) == (128, 208)


def test_can_walk_outside_map_is_false():
    terrain = load("map_01")
    assert not terrain.can_walk(-1, 0)
    assert not terrain.can_walk(0, terrain.get_size_z())


@pytest.mark.parametrize("name", MAPS)
def test_flag_is_reachable_from_both_bases(name):
    terrain = load(name)
    finder = JPSAlgorithm(terrain.cost_terrain[:, :, 1])
    goal = (int(terrain.get_target_x()), int(terrain.get_target_z()))
    assert terrain.can_walk(*goal)
    for base in (terrain.allied_base, terrain.axis_base):
        # Cells next to a wall are obstacles in cost_terrain (see MEMORY.md: spawn corner bug),
        # so start from the first cell that the path finder considers walkable.
        start = next(
            (x, z)
            for x in range(int(base.init.x), int(base.end.x) + 1)
            for z in range(int(base.init.z), int(base.end.z) + 1)
            if terrain.cost_terrain[x, z, 1]
        )
        path = finder.get_path(start, goal)
        assert path, f"no path in {name} from {start} to {goal}"
        assert tuple(path[0]) == start and tuple(path[-1]) == goal
