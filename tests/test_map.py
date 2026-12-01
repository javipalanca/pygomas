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
        # First walkable cell of the base: usually a corner next to a wall.
        start = next(
            (x, z)
            for x in range(int(base.init.x), int(base.end.x) + 1)
            for z in range(int(base.init.z), int(base.end.z) + 1)
            if terrain.can_walk(x, z)
        )
        path = finder.get_path(start, goal)
        assert path, f"no path in {name} from {start} to {goal}"
        assert tuple(path[0]) == start and tuple(path[-1]) == goal


def wall_adjacent_cells(terrain):
    """Cells a troop can stand on but that the path finder treats as obstacles."""
    return [
        (x, z)
        for x in range(terrain.get_size_x())
        for z in range(terrain.get_size_z())
        if terrain.can_walk(x, z) and not terrain.cost_terrain[x, z, 1]
    ]


def test_path_from_base_corner_next_to_wall():
    terrain = load("map_01")
    finder = JPSAlgorithm(terrain.cost_terrain[:, :, 1])
    assert not terrain.cost_terrain[8, 8, 1]  # the corner that used to get no path
    path = finder.get_path((8, 8), (184, 144))
    assert path and tuple(path[0]) == (8, 8) and tuple(path[-1]) == (184, 144)


def test_goto_cells_next_to_walls_are_reachable():
    import random

    terrain = load("map_01")
    finder = JPSAlgorithm(terrain.cost_terrain[:, :, 1])
    cells = wall_adjacent_cells(terrain)
    assert cells
    for goal in random.Random(1).sample(cells, 25):
        path = finder.get_path((24, 24), goal)
        assert path, goal
        assert tuple(path[-1]) == goal
        # Every intermediate cell is free for the path finder.
        assert all(finder.is_free(tuple(c)) for c in path[1:-1])


def test_path_to_itself():
    terrain = load("map_01")
    finder = JPSAlgorithm(terrain.cost_terrain[:, :, 1])
    assert finder.get_path((8, 8), (8, 8)) == [(8, 8)]
