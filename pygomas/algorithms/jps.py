import heapq
import math
import time
from collections import Counter, OrderedDict

import numpy as np
from loguru import logger

OBSTACLE = 0
MANHATTAN = 1
EUCLIDEAN = 2


class JPSAlgorithm(object):
    """Jump-Point-Search algorithm"""

    # Paths are cached per (start, goal): troops share the finder of a map and often ask for
    # the same routes (to the flag, to the bases...).
    CACHE_SIZE = 4096

    def __init__(self, map_array, downsample=False):
        self.array = map_array
        self.downsample = downsample
        if downsample:
            m, n = self.array.shape
            self.array = self.array.reshape(m // 8, 8, n // 8, 8).min(axis=(1, 3))
        self.shape = self.array.shape
        # Plain nested lists: element access on a numpy array from Python is several times
        # slower, and the search does millions of them. Same values, same indexing.
        self.array = np.asarray(self.array).tolist()
        width, height = self.shape[0], self.shape[1]
        self.padded = [[False] * (height + 2)]
        for column in self.array:
            self.padded.append([False] + [value != OBSTACLE for value in column] + [False])
        self.padded.append([False] * (height + 2))
        self._cache = OrderedDict()

    @staticmethod
    def heuristic(a, b, hchoice=EUCLIDEAN):
        if hchoice == MANHATTAN:
            xdist = math.fabs(b[0] - a[0])
            ydist = math.fabs(b[1] - a[1])
            if xdist > ydist:
                return 14 * ydist + 10 * (xdist - ydist)
            else:
                return 14 * xdist + 10 * (ydist - xdist)
        if hchoice == EUCLIDEAN:
            return math.sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2)

    def blocked(self, cx, cy, dx, dy):
        if cx + dx < 0 or cx + dx >= self.shape[0]:
            return True
        if cy + dy < 0 or cy + dy >= self.shape[1]:
            return True
        if dx != 0 and dy != 0:
            if (
                self.array[cx + dx][cy] == OBSTACLE
                and self.array[cx][cy + dy] == OBSTACLE
            ):
                return True
            if self.array[cx + dx][cy + dy] == OBSTACLE:
                return True
        else:
            if dx != 0:
                if self.array[cx + dx][cy] == OBSTACLE:
                    return True
            else:
                if self.array[cx][cy + dy] == OBSTACLE:
                    return True
        return False

    def dblock(self, cx, cy, dx, dy):
        if self.array[cx - dx][cy] == OBSTACLE and self.array[cx][cy - dy] == OBSTACLE:
            return True
        else:
            return False

    @staticmethod
    def direction(cx, cy, px, py):
        dx = int(math.copysign(1, cx - px))
        dy = int(math.copysign(1, cy - py))
        if cx - px == 0:
            dx = 0
        if cy - py == 0:
            dy = 0
        return dx, dy

    def node_neighbours(self, cx, cy, parent):
        neighbours = []
        if type(parent) != tuple:
            for i, j in [
                (-1, 0),
                (0, -1),
                (1, 0),
                (0, 1),
                (-1, -1),
                (-1, 1),
                (1, -1),
                (1, 1),
            ]:
                if not self.blocked(cx, cy, i, j):
                    neighbours.append((cx + i, cy + j))

            return neighbours
        dx, dy = self.direction(cx, cy, parent[0], parent[1])

        if dx != 0 and dy != 0:
            if not self.blocked(cx, cy, 0, dy):
                neighbours.append((cx, cy + dy))
            if not self.blocked(cx, cy, dx, 0):
                neighbours.append((cx + dx, cy))
            if (
                not self.blocked(cx, cy, 0, dy) or not self.blocked(cx, cy, dx, 0)
            ) and not self.blocked(cx, cy, dx, dy):
                neighbours.append((cx + dx, cy + dy))
            if self.blocked(cx, cy, -dx, 0) and not self.blocked(cx, cy, 0, dy):
                neighbours.append((cx - dx, cy + dy))
            if self.blocked(cx, cy, 0, -dy) and not self.blocked(cx, cy, dx, 0):
                neighbours.append((cx + dx, cy - dy))

        else:
            if dx == 0:
                if not self.blocked(cx, cy, dx, 0):
                    if not self.blocked(cx, cy, 0, dy):
                        neighbours.append((cx, cy + dy))
                    if self.blocked(cx, cy, 1, 0):
                        neighbours.append((cx + 1, cy + dy))
                    if self.blocked(cx, cy, -1, 0):
                        neighbours.append((cx - 1, cy + dy))

            else:
                if not self.blocked(cx, cy, dx, 0):
                    if not self.blocked(cx, cy, dx, 0):
                        neighbours.append((cx + dx, cy))
                    if self.blocked(cx, cy, 0, 1):
                        neighbours.append((cx + dx, cy + 1))
                    if self.blocked(cx, cy, 0, -1):
                        neighbours.append((cx + dx, cy - 1))
        return neighbours

    def jump(self, cx, cy, dx, dy, goal):
        # Hot path (hundreds of thousands of steps per path): the blocked()/dblock() tests are
        # inlined on a padded grid -- P[x + 1][y + 1] is truthy if (x, y) is inside the map and
        # free; the 1-cell border is blocked, which also covers the "outside the map" tests.
        P = self.padded
        nx = cx + dx
        ny = cy + dy
        if not P[nx + 1][ny + 1]:
            return None

        if (nx, ny) == goal:
            return nx, ny

        ox = nx
        oy = ny

        if dx != 0 and dy != 0:
            while True:
                X, Y = ox + 1, oy + 1
                row, row_back, row_fwd = P[X], P[X - dx], P[X + dx]
                # forced neighbours:
                #   not blocked(ox, oy, -dx, dy) and blocked(ox, oy, -dx, 0)
                #   or not blocked(ox, oy, dx, -dy) and blocked(ox, oy, 0, -dy)
                if (
                    not ((not row_back[Y] and not row[Y + dy]) or not row_back[Y + dy])
                    and not row_back[Y]
                ) or (
                    not ((not row_fwd[Y] and not row[Y - dy]) or not row_fwd[Y - dy])
                    and not row[Y - dy]
                ):
                    return ox, oy

                if (
                    self.jump(ox, oy, dx, 0, goal) is not None
                    or self.jump(ox, oy, 0, dy, goal) is not None
                ):
                    return ox, oy

                ox += dx
                oy += dy

                if not P[ox + 1][oy + 1]:
                    return None

                # dblock(ox, oy, dx, dy)
                if not P[ox - dx + 1][oy + 1] and not P[ox + 1][oy - dy + 1]:
                    return None

                if (ox, oy) == goal:
                    return ox, oy
        else:
            if dx != 0:
                Y = ny + 1
                while True:
                    X = ox + 1
                    row, row_fwd = P[X], P[X + dx]
                    # not blocked(ox, ny, dx, 1) and blocked(ox, ny, 0, 1)
                    # or not blocked(ox, ny, dx, -1) and blocked(ox, ny, 0, -1)
                    if (
                        not ((not row_fwd[Y] and not row[Y + 1]) or not row_fwd[Y + 1])
                        and not row[Y + 1]
                    ) or (
                        not ((not row_fwd[Y] and not row[Y - 1]) or not row_fwd[Y - 1])
                        and not row[Y - 1]
                    ):
                        return ox, ny

                    ox += dx

                    if not P[ox + 1][Y]:
                        return None

                    if (ox, ny) == goal:
                        return ox, ny

            else:
                X = nx + 1
                row, row_right, row_left = P[X], P[X + 1], P[X - 1]
                while True:
                    Y = oy + 1
                    # not blocked(nx, oy, 1, dy) and blocked(nx, oy, 1, 0)
                    # or not blocked(nx, oy, -1, dy) and blocked(nx, oy, -1, 0)
                    if (
                        not ((not row_right[Y] and not row[Y + dy]) or not row_right[Y + dy])
                        and not row_right[Y]
                    ) or (
                        not ((not row_left[Y] and not row[Y + dy]) or not row_left[Y + dy])
                        and not row_left[Y]
                    ):
                        return nx, oy

                    oy += dy

                    if not row[oy + 1]:
                        return None

                    if (nx, oy) == goal:
                        return nx, oy

        return self.jump(nx, ny, dx, dy, goal)

    def identify_successors(self, cx, cy, came_from, goal):
        successors = []
        neighbours = self.node_neighbours(cx, cy, came_from.get((cx, cy), 0))

        for cell in neighbours:
            dx = cell[0] - cx
            dy = cell[1] - cy

            jump_point = self.jump(cx, cy, dx, dy, goal)

            if jump_point is not None:
                successors.append(jump_point)

        return successors

    def is_free(self, cell):
        x, y = cell
        return (
            0 <= x < self.shape[0]
            and 0 <= y < self.shape[1]
            and self.array[x][y] != OBSTACLE
        )

    def nearest_free(self, cell, max_radius=2):
        """Closest free cell around ``cell`` (Chebyshev rings up to ``max_radius``) or None.

        The cost map marks every cell next to a wall as an obstacle, so the radius is kept
        small: any free cell that close is on the same side of the wall.
        """
        cx, cy = cell
        for r in range(1, max_radius + 1):
            ring = [
                (cx + dx, cy + dy)
                for dx in range(-r, r + 1)
                for dy in range(-r, r + 1)
                if max(abs(dx), abs(dy)) == r
            ]
            free = [c for c in ring if self.is_free(c)]
            if free:
                return min(free, key=lambda c: (c[0] - cx) ** 2 + (c[1] - cy) ** 2)
        return None

    def get_path(self, start, goal, hchoice=EUCLIDEAN):
        """Path of (x, z) cells from start to goal (both included), or False.

        Start and goal may lie on cells that are walkable but next to a wall (obstacles in the
        cost map). In that case the search goes through the nearest free cell.
        """
        start = np.round(start)
        goal = np.round(goal)
        start = (int(start[0]), int(start[1]))
        goal = (int(goal[0]), int(goal[1]))

        key = (start, goal, hchoice)
        if key in self._cache:
            self._cache.move_to_end(key)
            path = self._cache[key]
            return list(path) if path else path
        path = self._get_path(start, goal, hchoice)
        self._cache[key] = list(path) if path else path
        if len(self._cache) > self.CACHE_SIZE:
            self._cache.popitem(last=False)
        return path

    def _get_path(self, start, goal, hchoice):
        if start != goal and not self.is_free(goal):
            entry = self.nearest_free(goal)
            if entry is None:
                return False
            path = self.get_path(start, entry, hchoice) if entry != start else [start]
            return path + [goal] if path else False

        path = self._search(start, goal, hchoice)
        if not path and not self.is_free(start):
            entry = self.nearest_free(start)
            if entry is not None:
                path = self._search(entry, goal, hchoice)
                path = [start] + path if path else False
        return path

    def _search(self, start, goal, hchoice=EUCLIDEAN):
        logger.debug("Finding path from {} to {}".format(start, goal))
        start_time = time.time()

        came_from = {}
        close_set = set()
        gscore = {start: 0}
        fscore = {start: self.heuristic(start, goal, hchoice)}

        pqueue = []
        # How many times each node is in pqueue (replaces an O(n) scan of the heap).
        in_queue = Counter()

        heapq.heappush(pqueue, (fscore[start], start))
        in_queue[start] += 1

        while pqueue:
            current = heapq.heappop(pqueue)[1]
            in_queue[current] -= 1
            if current == goal:
                data = []
                while current in came_from:
                    data.append(current)
                    current = came_from[current]
                data.append(start)
                data = data[::-1]
                logger.debug(
                    "Got path from {} to {} with score {} in {:.02f}".format(
                        start, goal, gscore[goal], time.time() - start_time
                    )
                )
                return data

            close_set.add(current)

            successors = self.identify_successors(
                current[0], current[1], came_from, goal
            )

            for successor in successors:
                jump_point = successor

                if (
                    jump_point in close_set
                ):  # and tentative_g_score >= gscore.get(jump_point,0):
                    continue

                tentative_g_score = gscore[current] + self.lenght(
                    current, jump_point, hchoice
                )

                if tentative_g_score < gscore.get(jump_point, 0) or not in_queue[jump_point]:
                    came_from[jump_point] = current
                    gscore[jump_point] = tentative_g_score
                    fscore[jump_point] = tentative_g_score + self.heuristic(
                        jump_point, goal, hchoice
                    )
                    heapq.heappush(pqueue, (fscore[jump_point], jump_point))
                    in_queue[jump_point] += 1
        return False

    def lenght(self, current, jumppoint, hchoice):
        dx, dy = self.direction(current[0], current[1], jumppoint[0], jumppoint[1])
        dx = math.fabs(dx)
        dy = math.fabs(dy)
        lx = math.fabs(current[0] - jumppoint[0])
        ly = math.fabs(current[1] - jumppoint[1])
        if hchoice == MANHATTAN:
            if dx != 0 and dy != 0:
                lenght = lx * 14
                return lenght
            else:
                lenght = (dx * lx + dy * ly) * 10
                return lenght
        if hchoice == EUCLIDEAN:
            return math.sqrt(
                (current[0] - jumppoint[0]) ** 2 + (current[1] - jumppoint[1]) ** 2
            )
