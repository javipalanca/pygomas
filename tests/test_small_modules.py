"""Small modules and the rarely taken branches of the bigger ones."""

import asyncio
import os

import numpy as np
import pytest

from pygomas.agents import inspection
from pygomas.algorithms.jps import EUCLIDEAN, MANHATTAN, JPSAlgorithm
from pygomas.behaviours import CyclicBehaviour
from pygomas.config import DEFAULT_DATA_PATH, Config
from pygomas.game.modes import CaptureTheFlag, GameMode
from pygomas.game.replay import ReplayWriter, header, read_replay
from pygomas.map import Base, TerrainMap
from pygomas.utils.mobile import Mobile
from pygomas.utils.sight import Sight
from pygomas.utils.threshold import Threshold
from pygomas.utils.vector import Vector3D

from .test_world import started, world

# ---------------------------------------------------------------------------- config


def test_config_adds_the_trailing_separator(tmp_path):
    assert Config().data_path == DEFAULT_DATA_PATH
    config = Config(str(tmp_path))
    assert config.data_path == str(tmp_path) + os.sep
    config.set_data_path(str(tmp_path / "maps"))
    assert config.data_path == str(tmp_path / "maps") + os.sep
    config.set_data_path(str(tmp_path) + os.sep)
    assert config.data_path == str(tmp_path) + os.sep


# ---------------------------------------------------------------------------- map


def test_base_getters():
    base = Base()
    base.init = Vector3D(x=1, y=2, z=3)
    base.end = Vector3D(x=4, y=5, z=6)
    assert (base.get_init_x(), base.get_init_y(), base.get_init_z()) == (1, 2, 3)
    assert (base.get_end_x(), base.get_end_y(), base.get_end_z()) == (4, 5, 6)


def test_terrain_getters_and_limits():
    terrain = TerrainMap()
    terrain.load_map("map_arena", Config())
    assert terrain.get_size_z() == 256
    assert (terrain.get_target_x(), terrain.get_target_y(), terrain.get_target_z()) == (
        152,
        0,
        96,
    )
    for x, z in ((-1, 10), (10, -1), (256, 10), (10, 256)):
        assert not terrain.can_walk(x, z)
        assert terrain.get_cost(x, z) == 20000
    assert terrain.get_cost(0, 0) == 10000  # border wall
    assert terrain.get_cost(20, 20) == 1


def write_map(path, name, size, cells):
    folder = path / name
    folder.mkdir()
    (folder / (name + ".txt")).write_text(
        "[pGomas]\n"
        "pGomas_OBJECTIVE: 0 0\n"
        "pGomas_SPAWN_ALLIED: 0 0 1 1\n"
        "pGomas_SPAWN_AXIS: 0 0 1 1 0\n"
        "pGomas_COST_MAP: {0} {0} {1}_cost.txt\n"
        "[pGomas]\n".format(size, name)
    )
    (folder / (name + "_cost.txt")).write_text(cells)


def test_a_map_without_size_has_no_terrain(tmp_path):
    write_map(tmp_path, "empty", 0, "")
    terrain = TerrainMap()
    terrain.load_map("empty", Config(str(tmp_path)))
    assert terrain.get_size_x() == 0
    assert not terrain.axis_base.draw and terrain.allied_base.draw
    assert not terrain.can_walk(0, 0)


def test_map_as_text(tmp_path):
    write_map(tmp_path, "tiny", 1, " \n")
    terrain = TerrainMap()
    terrain.load_map("tiny", Config(str(tmp_path)))
    lines = str(terrain).splitlines()
    assert len(lines) == 8 and lines[0].count("[") == 8


# ---------------------------------------------------------------------------- JPS


def open_grid(n=16):
    return np.ones((n, n), dtype=int)


def test_jps_manhattan_costs():
    assert JPSAlgorithm.heuristic((0, 0), (3, 1), MANHATTAN) == 14 + 20
    assert JPSAlgorithm.heuristic((0, 0), (1, 3), MANHATTAN) == 14 + 20
    jps = JPSAlgorithm(open_grid())
    assert jps.lenght((0, 0), (3, 3), MANHATTAN) == 42
    assert jps.lenght((0, 0), (0, 3), MANHATTAN) == 30
    path = jps.get_path((1, 1), (12, 5), MANHATTAN)
    assert path[0] == (1, 1) and path[-1] == (12, 5)
    assert path == jps.get_path((1, 1), (12, 5), EUCLIDEAN)


def test_jps_downsamples_the_map():
    grid = np.ones((32, 32), dtype=int)
    grid[0:8, 8:16] = 0  # one wall cell of 8x8 units
    jps = JPSAlgorithm(grid, downsample=True)
    assert (jps.rows, jps.cols) == (4, 4)
    assert jps.grid[0][1] == 0 and jps.grid[0][0] == 1


def test_jps_without_a_free_cell_near_the_goal():
    grid = open_grid()
    grid[5:12, 5:12] = 0  # a block too wide to reach its centre
    jps = JPSAlgorithm(grid)
    assert jps.nearest_free((8, 8)) is None
    assert jps.get_path((1, 1), (8, 8)) is False


# ---------------------------------------------------------------------------- utils


def test_mobile_getters():
    mobile = Mobile()
    mobile.set_destination(Vector3D(x=1, y=0, z=2))
    assert mobile.get_destination() == Vector3D(x=1, y=0, z=2)
    assert mobile.get_position() is mobile.position
    assert mobile.get_angle() == mobile.angle
    assert mobile.get_view_radius() == mobile.view_radius
    assert mobile.get_heading() is mobile.heading
    assert mobile.get_velocity() is mobile.velocity


def test_sight_getters():
    sight = Sight()
    sight.angle, sight.distance, sight.team, sight.type, sight.health = 0.5, 3.0, 100, 1, 90
    assert sight.get_angle() == 0.5 and sight.get_distance() == 3.0
    assert sight.get_team() == 100 and sight.get_type() == 1 and sight.get_health() == 90
    assert sight.get_position() is sight.position


@pytest.mark.parametrize(
    "name, low, high",
    [("health", 0, 100), ("ammo", 0, 100), ("aim", 1, 20), ("shot", 1, 20), ("look", 0, 100)],
)
def test_thresholds_are_clamped(name, low, high):
    threshold = Threshold()
    setter, getter = getattr(threshold, "set_" + name), getattr(threshold, "get_" + name)
    setter(high + 1)
    assert getter() == high
    setter(low - 1)
    assert getter() == low
    setter(low + 1)
    assert getter() == low + 1


def test_vector_length_and_inequality():
    assert abs(Vector3D(x=3, y=0, z=4)) == 5
    assert Vector3D(x=1, y=2, z=3) != Vector3D(x=1, y=2, z=4)
    assert not Vector3D(x=1, y=2, z=3) != Vector3D(x=1, y=2, z=3)
    assert not Vector3D(x=1, y=2, z=3) == Vector3D(x=1, y=2, z=4)


# ---------------------------------------------------------------------------- game modes


def test_default_game_mode():
    w = world()
    mode = GameMode()
    assert mode.initial_beliefs(w, None) == {}
    assert mode.spawn_area(w, None) == (0, 0, w.size_x, w.size_z)
    mode.on_time_up(w)
    assert w.finished and w.result["winner"] is None


def test_touching_something_that_is_not_the_flag():
    w = started()
    mode = CaptureTheFlag()
    troop = w.troops["a@localhost"]
    other = type("Obj", (), {"id": "rock"})()
    mode.on_touch(w, troop, other)
    assert getattr(troop, "carrying", None) is None


# ---------------------------------------------------------------------------- replay


def test_closing_a_replay_twice(tmp_path):
    path = tmp_path / "r.replay.gz"
    writer = ReplayWriter(str(path), header(started(), "map_arena"))
    writer.write_frame({"t": 0})
    writer.close({"winner": None})
    writer.file = None
    writer.close()  # nothing to do
    _, frames, result = read_replay(str(path))
    assert len(frames) == 1 and result == {"winner": None}


# ---------------------------------------------------------------------------- behaviours


async def test_cancelling_a_resilient_behaviour_is_not_swallowed():
    class Waits(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(10)

    task = asyncio.ensure_future(Waits().run())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# ---------------------------------------------------------------------------- inspection


class FakeTroop:
    def __init__(self):
        self.jid = type("Jid", (), {"local": "t"})()
        self.asl_file = None
        self.bdi_enabled = False
        self.game_time = 1.234
        self.bdi_agent = None
        self.mind_tracer = inspection.MindTracer(self)


def test_mind_of_a_troop_without_bdi():
    troop = FakeTroop()
    state = inspection.mind(troop)
    assert state["troop"] == "t" and state["asl"] == "" and state["cycles"] == 0
    assert state["beliefs"] == [] and state["intentions"] == []


def test_tracer_keeps_only_what_the_viewer_shows():
    tracer = FakeTroop().mind_tracer
    tracer._publish("bdi.cycle")
    tracer._publish("bdi.belief.added", source="percept", belief="health(9)")
    assert tracer.seq == 0
    tracer._publish("bdi.belief.added", source="self", belief="ready")
    assert tracer.seq == 1
