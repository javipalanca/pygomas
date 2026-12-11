import heapq
import math
import time

import numpy as np
from loguru import logger

OBSTACLE = 0
MANHATTAN = 1
EUCLIDEAN = 2


class JPSAlgorithm(object):
    """Jump-Point-Search algorithm"""

    def __init__(self, map_array, downsample=False):
        self.array = map_array
        self.downsample = downsample
        if downsample:
            m, n = self.array.shape
            self.array = self.array.reshape(m // 8, 8, n // 8, 8).min(axis=(1, 3))
        # The search reads single cells millions of times: nested Python lists are much
        # faster than numpy scalar indexing, and index the same way (negative indices wrap,
        # indices past the end raise IndexError).
        self.grid = self.array.tolist()
        self.rows, self.cols = self.array.shape
        # Straight scans, computed on demand: (dx, dy, line) -> stop of the scan from each cell
        self._scans = {}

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
        nx = cx + dx
        ny = cy + dy
        if nx < 0 or nx >= self.rows:
            return True
        if ny < 0 or ny >= self.cols:
            return True
        grid = self.grid
        if dx != 0 and dy != 0:
            if grid[nx][cy] == OBSTACLE and grid[cx][ny] == OBSTACLE:
                return True
            if grid[nx][ny] == OBSTACLE:
                return True
        elif dx != 0:
            if grid[nx][cy] == OBSTACLE:
                return True
        elif grid[cx][ny] == OBSTACLE:
            return True
        return False

    def dblock(self, cx, cy, dx, dy):
        grid = self.grid
        return grid[cx - dx][cy] == OBSTACLE and grid[cx][cy - dy] == OBSTACLE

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
        nx = cx + dx
        ny = cy + dy
        if self.blocked(nx, ny, 0, 0):
            return None

        if (nx, ny) == goal:
            return nx, ny

        ox = nx
        oy = ny

        if dx != 0 and dy != 0:
            while True:
                if (
                    not self.blocked(ox, oy, -dx, dy)
                    and self.blocked(ox, oy, -dx, 0)
                    or not self.blocked(ox, oy, dx, -dy)
                    and self.blocked(ox, oy, 0, -dy)
                ):
                    return ox, oy

                if (
                    self.jump(ox, oy, dx, 0, goal) is not None
                    or self.jump(ox, oy, 0, dy, goal) is not None
                ):
                    return ox, oy

                ox += dx
                oy += dy

                if self.blocked(ox, oy, 0, 0):
                    return None

                if self.dblock(ox, oy, dx, dy):
                    return None

                if (ox, oy) == goal:
                    return ox, oy
        elif dx != 0:
            stop, forced = self._straight_scan(dx, 0, ny)[nx]
            if goal[1] == ny and (goal[0] - nx) * dx > 0 and (stop - goal[0]) * dx >= 0:
                # the scan reaches the goal before it stops (a blocked goal stops it)
                return goal if forced or goal[0] != stop else None
            return (stop, ny) if forced else None
        else:
            stop, forced = self._straight_scan(0, dy, nx)[ny]
            if goal[0] == nx and (goal[1] - ny) * dy > 0 and (stop - goal[1]) * dy >= 0:
                return goal if forced or goal[1] != stop else None
            return (nx, stop) if forced else None

        return self.jump(nx, ny, dx, dy, goal)

    def _straight_scan(self, dx, dy, line):
        """Where a straight jump stops, for every start cell of a row or a column.

        A horizontal scan (``dx`` = ±1 along row ``line``) or a vertical one (``dy`` = ±1
        along column ``line``) from a free cell ``c`` stops at ``c`` itself if ``c`` has a
        forced neighbour, otherwise at the first next cell that is blocked or has a forced
        neighbour. That does not depend on the goal, so it is computed once per line, from
        the end backwards; ``jump`` checks the goal on the scanned segment. Entry ``i`` is
        ``(stop, forced)``: the coordinate along the line where the scan stops, and whether
        it stops at a jump point (True) or at a blocked cell (False). Same results as
        scanning cell by cell.
        """
        key = (dx, dy, line)
        scan = self._scans.get(key)
        if scan is not None:
            return scan
        blocked = self.blocked
        if dx != 0:
            length, d, y = self.rows, dx, line

            def is_blocked(i):
                return blocked(i, y, 0, 0)

            def is_forced(i):
                return (
                    not blocked(i, y, dx, 1)
                    and blocked(i, y, 0, 1)
                    or not blocked(i, y, dx, -1)
                    and blocked(i, y, 0, -1)
                )

        else:
            length, d, x = self.cols, dy, line

            def is_blocked(i):
                return blocked(x, i, 0, 0)

            def is_forced(i):
                return (
                    not blocked(x, i, 1, dy)
                    and blocked(x, i, 1, 0)
                    or not blocked(x, i, -1, dy)
                    and blocked(x, i, -1, 0)
                )

        scan = [None] * length
        order = range(length - 1, -1, -1) if d > 0 else range(length)
        for i in order:
            if is_blocked(i):
                continue  # scans start on free cells only
            if is_forced(i):
                scan[i] = (i, True)
            elif is_blocked(i + d):
                scan[i] = (i + d, False)
            else:
                scan[i] = scan[i + d]
        self._scans[key] = scan
        return scan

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
        return 0 <= x < self.rows and 0 <= y < self.cols and self.grid[x][y] != OBSTACLE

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

        heapq.heappush(pqueue, (fscore[start], start))

        while pqueue:
            current = heapq.heappop(pqueue)[1]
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

                if tentative_g_score < gscore.get(jump_point, 0) or jump_point not in [
                    j[1] for j in pqueue
                ]:
                    came_from[jump_point] = current
                    gscore[jump_point] = tentative_g_score
                    fscore[jump_point] = tentative_g_score + self.heuristic(
                        jump_point, goal, hchoice
                    )
                    heapq.heappush(pqueue, (fscore[jump_point], jump_point))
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
