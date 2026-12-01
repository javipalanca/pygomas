import os

import numpy as np
from loguru import logger

from pygomas.utils.vector import Vector3D

MAP_SCALE = 8

# Maps are read-only once loaded, so every agent of a process shares one instance per map.
_MAP_CACHE = {}


class Base:
    def __init__(self):
        self.init = Vector3D()
        self.end = Vector3D()

    def get_init_x(self):
        return self.init.x

    def get_init_y(self):
        return self.init.y

    def get_init_z(self):
        return self.init.z

    def get_end_x(self):
        return self.end.x

    def get_end_y(self):
        return self.end.y

    def get_end_z(self):
        return self.end.z


class TerrainMap:
    """
    The terrain map is an array of locations. 
    Each location is in turn an array, as follows:
    location[0] = height,
    location[1] = walkable,
    location[2] = cost,
    """

    def __init__(self):
        self.allied_base = Base()
        self.axis_base = Base()
        self.target = Vector3D()

        self.size_x = 0
        self.size_z = 0
        self.terrain = np.zeros(shape=(0, 0, 3))
        self.cost_terrain = self.terrain
        # walkable[x][z] as plain Python lists: much faster than numpy element access in the
        # manager's ray casting.
        self.walkable = []
        self.path_finder = None

    @classmethod
    def load_cached(cls, main_file, config):
        """Load a map once per process and share it (it must not be modified)."""
        key = (config.data_path, main_file)
        terrain_map = _MAP_CACHE.get(key)
        if terrain_map is None:
            terrain_map = cls()
            terrain_map.load_map(main_file, config)
            terrain_map.terrain.setflags(write=False)
            terrain_map.cost_terrain.setflags(write=False)
            _MAP_CACHE[key] = terrain_map
        return terrain_map

    def free_cells(self, init, end):
        """Cells (x, z) in [init, end) that are walkable and not next to a wall."""
        x0, z0 = max(int(init.x), 0), max(int(init.z), 0)
        x1, z1 = min(int(end.x), self.size_x), min(int(end.z), self.size_z)
        if x1 <= x0 or z1 <= z0:
            return []
        block = self.cost_terrain[x0:x1, z0:z1, 1] != 0
        return [(int(x) + x0, int(z) + z0) for x, z in np.argwhere(block)]

    def get_size_x(self):
        return self.size_x

    def get_size_z(self):
        return self.size_z

    def get_target_x(self):
        return self.target.x

    def get_target_y(self):
        return self.target.y

    def get_target_z(self):
        return self.target.z

    def can_walk(self, x, z):
        if (
            x < 0
            or z < 0
            or x >= self.size_x
            or z >= self.size_z
            or len(self.terrain) == 0
        ):
            logger.info(
                "Can't walk outside the map! {}:{} <> {}:{}".format(
                    x, z, self.size_x, self.size_z
                )
            )
            return False

        if self.walkable:
            return self.walkable[x][z]
        return bool(self.terrain[x][z][1])

    def get_cost(self, x, z):
        if (
            x < 0
            or z < 0
            or x >= self.size_x
            or z >= self.size_z
            or len(self.terrain) == 0
        ):
            return 2 * 10000

        return self.terrain[x][z][2]

    def load_map(self, main_file, config):

        file = open(config.data_path + main_file + os.sep + main_file + ".txt")

        _ = file.readline()  # [pGomas]
        line = file.readline()  # pGomas_OBJECTIVE:  x y
        tokens = line.split()
        self.target.x = int(tokens[1]) * MAP_SCALE  # x
        self.target.y = 0
        self.target.z = int(tokens[2]) * MAP_SCALE  # y
        logger.info(f" OBJECTIVE: ({self.target.x}, {self.target.z})")

        line = file.readline()  # pGomas_SPAWN_ALLIED: x1 y1 x2 y2
        tokens = line.split()
        self.allied_base.init.x = int(tokens[1]) * MAP_SCALE  # x1
        self.allied_base.init.z = int(tokens[2]) * MAP_SCALE  # z1
        self.allied_base.end.x = int(tokens[3]) * MAP_SCALE  # x2
        self.allied_base.end.z = int(tokens[4]) * MAP_SCALE  # z2
        logger.info(
            f" ALLIED BASE: ({self.allied_base.init.x}, {self.allied_base.init.z})"
            f" ({self.allied_base.end.x}, {self.allied_base.end.z})"
        )

        line = file.readline()  # pGomas_SPAWN_AXIS: x1 y1 x2 y2
        tokens = line.split()
        self.axis_base.init.x = int(tokens[1]) * MAP_SCALE  # x1
        self.axis_base.init.z = int(tokens[2]) * MAP_SCALE  # z1
        self.axis_base.end.x = int(tokens[3]) * MAP_SCALE  # x2
        self.axis_base.end.z = int(tokens[4]) * MAP_SCALE  # z2
        logger.info(
            f" AXIS BASE: ({self.axis_base.init.x}, {self.axis_base.init.z}) "
            f"({self.axis_base.end.x}, {self.axis_base.end.z})"
        )

        line = file.readline()  # pGomas_COST_MAP: w h name
        tokens = line.split()
        self.size_x = int(tokens[1]) * MAP_SCALE
        self.size_z = int(tokens[2]) * MAP_SCALE
        cost_map_name = tokens[3]
        logger.info(f" COST MAP: ({self.size_x} x {self.size_z}) {cost_map_name}")

        file.close()

        if self.size_x <= 0 or self.size_z <= 0:
            logger.info("Invalid Cost Map")
            return

        self.terrain = np.zeros(shape=(self.size_x, self.size_z, 3))

        file = open(config.data_path + main_file + os.sep + cost_map_name)

        for z in range(self.size_z // MAP_SCALE):
            for x in range(self.size_x // MAP_SCALE):
                c = file.read(1)
                while c == "\n" or c == "\r":
                    c = file.read(1)  # read next char
                if c == "*":
                    self.terrain[
                        x * MAP_SCALE : x * MAP_SCALE + MAP_SCALE,
                        z * MAP_SCALE : z * MAP_SCALE + MAP_SCALE,
                        0,
                    ] = 0.0
                    self.terrain[
                        x * MAP_SCALE : x * MAP_SCALE + MAP_SCALE,
                        z * MAP_SCALE : z * MAP_SCALE + MAP_SCALE,
                        1,
                    ] = 0
                    self.terrain[
                        x * MAP_SCALE : x * MAP_SCALE + MAP_SCALE,
                        z * MAP_SCALE : z * MAP_SCALE + MAP_SCALE,
                        2,
                    ] = 10000
                elif c == " ":
                    self.terrain[
                        x * MAP_SCALE : x * MAP_SCALE + MAP_SCALE,
                        z * MAP_SCALE : z * MAP_SCALE + MAP_SCALE,
                        0,
                    ] = 0.0
                    self.terrain[
                        x * MAP_SCALE : x * MAP_SCALE + MAP_SCALE,
                        z * MAP_SCALE : z * MAP_SCALE + MAP_SCALE,
                        1,
                    ] = 1
                    self.terrain[
                        x * MAP_SCALE : x * MAP_SCALE + MAP_SCALE,
                        z * MAP_SCALE : z * MAP_SCALE + MAP_SCALE,
                        2,
                    ] = 1
        file.close()

        self.cost_terrain = np.copy(self.terrain)
        self.walkable = (self.terrain[:, :, 1] != 0).tolist()

        for z in range(1, self.size_z - 1):
            for x in range(1, self.size_x - 1):
                if self.terrain[x, z, 1] == 1:
                    if (
                        self.terrain[x - 1, z - 1, 1] == 0
                        or self.terrain[x, z - 1, 1] == 0
                        or self.terrain[x + 1, z - 1, 1] == 0
                        or self.terrain[x - 1, z, 1] == 0
                        or self.terrain[x + 1, z, 1] == 0
                        or self.terrain[x - 1, z + 1, 1] == 0
                        or self.terrain[x, z + 1, 1] == 0
                        or self.terrain[x + 1, z + 1, 1] == 0
                    ):
                        self.cost_terrain[x, z, 1] = 0
                        self.cost_terrain[x, z, 2] = 5000

    def __str__(self):
        s = ""

        for z in range(self.size_z):
            for x in range(self.size_x):
                s += str(self.terrain[x][z])
            s += "\n"
        return s
