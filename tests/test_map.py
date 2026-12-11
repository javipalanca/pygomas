import numpy as np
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


class CellByCellJPS(JPSAlgorithm):
    """The straight jumps as they were written before the precomputed scans."""

    def jump(self, cx, cy, dx, dy, goal):
        if dx != 0 and dy != 0:
            return super().jump(cx, cy, dx, dy, goal)
        nx, ny = cx + dx, cy + dy
        if self.blocked(nx, ny, 0, 0):
            return None
        if (nx, ny) == goal:
            return nx, ny
        ox, oy = nx, ny
        while True:
            if dx != 0:
                if (
                    not self.blocked(ox, ny, dx, 1)
                    and self.blocked(ox, ny, 0, 1)
                    or not self.blocked(ox, ny, dx, -1)
                    and self.blocked(ox, ny, 0, -1)
                ):
                    return ox, ny
                ox += dx
            else:
                if (
                    not self.blocked(nx, oy, 1, dy)
                    and self.blocked(nx, oy, 1, 0)
                    or not self.blocked(nx, oy, -1, dy)
                    and self.blocked(nx, oy, -1, 0)
                ):
                    return nx, oy
                oy += dy
            if self.blocked(ox, oy, 0, 0):
                return None
            if (ox, oy) == goal:
                return ox, oy


@pytest.mark.parametrize("seed", range(5))
def test_straight_jumps_match_cell_by_cell_scan(seed):
    rng = np.random.default_rng(seed)
    grid = (rng.random((24, 20)) > 0.3).astype(int)  # 0 is an obstacle
    fast, reference = JPSAlgorithm(grid), CellByCellJPS(grid)
    goals = [tuple(int(v) for v in rng.integers(0, 20, 2)) for _ in range(6)]
    for x in range(-1, 25):
        for y in range(-1, 21):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                for goal in goals:
                    assert fast.jump(x, y, dx, dy, goal) == reference.jump(
                        x, y, dx, dy, goal
                    ), (x, y, dx, dy, goal)
    for _ in range(30):
        start, goal = (tuple(int(v) for v in rng.integers(0, 20, 2)) for _ in range(2))
        assert fast.get_path(start, goal) == reference.get_path(start, goal)


def test_troops_of_one_process_share_the_map():
    from pygomas.agents.bditroop import load_shared_map

    terrain, finder = load_shared_map("map_01")
    assert load_shared_map("map_01") == (terrain, finder)
    assert load_shared_map("map_arena")[0] is not terrain
