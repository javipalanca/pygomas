"""The A* path finder (kept as an alternative to JPS)."""

import numpy as np

from pygomas.algorithms.a_star import AAlgorithm
from pygomas.algorithms.jps import JPSAlgorithm


def grid():
    g = np.ones((12, 12), dtype=int)
    g[3:9, 6] = 0  # a wall to walk around
    return g


def length(path, start):
    points = [start, *path]
    return sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(points, points[1:], strict=False))


def test_a_star_walks_around_walls():
    g = grid()
    path = AAlgorithm(g).get_path((5.2, 2.0), (5, 10))
    assert path[-1] == (5, 10)  # the start is not in the path
    assert all(g[x][z] for x, z in path)
    steps = list(zip([(5, 2), *path], path, strict=False))
    assert all(max(abs(b[0] - a[0]), abs(b[1] - a[1])) == 1 for a, b in steps)
    jps = JPSAlgorithm(g).get_path((5, 2), (5, 10))
    assert abs(length(path, (5, 2)) - length(jps[1:], (5, 2))) < 1e-6  # as short as JPS


def test_a_star_without_a_path():
    g = grid()
    g[:, 6] = 0  # a wall across the map
    assert AAlgorithm(g).get_path((1, 1), (1, 10)) is False


def test_a_star_from_the_goal():
    assert AAlgorithm(grid()).get_path((4, 4), (4, 4)) == []
