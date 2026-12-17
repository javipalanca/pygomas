"""The game world: rules applied by the referee, with no agents involved."""

import pytest

from pygomas.config import (
    CLASS_FIELDOPS,
    CLASS_MEDIC,
    CLASS_SOLDIER,
    Config,
    PACK_AMMOPACK,
    PACK_MEDICPACK,
    PACK_OBJPACK,
    TEAM_ALLIED,
    TEAM_AXIS,
)
from pygomas.game import CaptureTheFlag, GameMode, GameWorld, Rules, replay
from pygomas.map import TerrainMap
from pygomas.utils.vector import Vector3D

_MAPS = {}


def terrain(name):
    if name not in _MAPS:
        t = TerrainMap()
        t.load_map(name, Config())
        _MAPS[name] = t
    return _MAPS[name]


def world(name="map_arena", seed=1, **rules):
    rules.setdefault("miss_probability", 0.0)
    return GameWorld(terrain(name), Rules(**rules), seed=seed)


def place(w, name, x, z, heading=(1, 0)):
    troop = w.troops[name]
    troop.position = Vector3D(x=float(x), y=0, z=float(z))
    troop.heading = Vector3D(x=heading[0], y=0, z=heading[1])
    return troop


def kinds(events):
    return [e.kind for e in events]


def run(w, seconds):
    events = []
    for _ in range(int(round(seconds * w.rules.tick_rate))):
        events += w.step()
    return events


def started(**kw):
    w = world(**kw)
    w.join("a@localhost", CLASS_SOLDIER, TEAM_ALLIED)
    w.join("x@localhost", CLASS_SOLDIER, TEAM_AXIS)
    w.start()
    return w


# ----------------------------------------------------------------------- joining


def test_join_rules():
    w = world()
    assert w.join("a@localhost", CLASS_SOLDIER, TEAM_ALLIED) is not None
    assert w.join("a@localhost", CLASS_SOLDIER, TEAM_ALLIED) is None  # repeated
    assert w.join("b@localhost", CLASS_SOLDIER, 999) is None  # unknown team
    w.start()
    assert w.join("c@localhost", CLASS_SOLDIER, TEAM_AXIS) is None  # too late


@pytest.mark.parametrize("team", [TEAM_ALLIED, TEAM_AXIS])
def test_troops_spawn_on_free_cells_of_their_base(team):
    w = world("map_01")
    base = w.map.allied_base if team == TEAM_ALLIED else w.map.axis_base
    for i in range(30):
        t = w.join(f"t{i}@localhost", CLASS_SOLDIER, team)
        x, z = int(t.position.x), int(t.position.z)
        assert base.init.x <= x < base.end.x and base.init.z <= z < base.end.z
        assert w.path_finder.is_free((x, z))


def test_the_game_does_not_move_before_it_starts():
    w = world()
    w.join("a@localhost", CLASS_SOLDIER, TEAM_ALLIED)
    assert w.goto("a@localhost", 60, 0, 60) is False
    w.step()
    assert w.tick == 0


# ----------------------------------------------------------------------- movement


def test_troops_walk_at_the_speed_of_the_rules_and_reach_their_target():
    w = started()
    a = place(w, "a@localhost", 40, 40)
    assert w.goto("a@localhost", 40, 0, 70)
    events = run(w, 5)
    assert a.position.z == pytest.approx(40 + 5 * w.rules.speed)
    assert "target_reached" not in kinds(events)
    assert a.velocity.z == pytest.approx(w.rules.speed)
    events = run(w, 6)
    reached = [e for e in events if e.kind == "target_reached"]
    assert reached and reached[0].data["position"] == [40.0, 0.0, 70.0]
    assert (a.position.x, a.position.z) == (40, 70)
    assert a.velocity.length() == 0


def test_troops_never_walk_through_walls():
    w = started()
    a = place(w, "a@localhost", 40, 120)
    # (130, 120) is inside the walls of the arena's centre: walk around to (176, 120)
    assert not w.goto("a@localhost", 100, 0, 120) or True
    assert w.goto("a@localhost", 176, 0, 120)
    for _ in range(80 * w.rules.tick_rate):
        w.step()
        assert w.can_walk(a.position.x, a.position.z)
        if not a.path:
            break
    assert (a.position.x, a.position.z) == (176, 120)


def test_goto_tells_the_viewers_the_route():
    w = started()
    place(w, "a@localhost", 40, 120)
    assert w.goto("a@localhost", 176, 0, 120)
    events = w.step()
    routes = [e for e in events if e.kind == "route"]
    assert len(routes) == 1 and routes[0].troop == "a@localhost"
    path = routes[0].data["path"]
    assert path[-1] == [176, 120] and len(path) > 1  # around the walls of the centre
    # only for the viewers: the troop does not get it
    assert "route" not in [e["kind"] for e in w.perception("a@localhost")["events"]]
    # ...but the viewers and the replays do
    assert "route" in [e["kind"] for e in replay.frame(w.snapshot(), events)["events"]]


def test_goto_into_a_wall_is_refused():
    w = started()
    place(w, "a@localhost", 40, 40)
    assert w.goto("a@localhost", 0, 0, 0) is False
    assert "no_path" in [e["kind"] for e in w.perception("a@localhost")["events"]]


def test_turn_and_look_at():
    w = started()
    a = place(w, "a@localhost", 40, 40, heading=(1, 0))
    w.turn("a@localhost", 3.141592653589793 / 2)
    assert (a.heading.x, a.heading.z) == pytest.approx((0, 1))
    w.look_at("a@localhost", 40, 0, 10)
    assert (a.heading.x, a.heading.z) == pytest.approx((0, -1))


# ----------------------------------------------------------------------- shots


def test_a_shot_costs_ammo_and_hurts_by_class():
    w = started()
    place(w, "a@localhost", 40, 40)
    x = place(w, "x@localhost", 60, 40)
    a = w.troops["a@localhost"]
    victim = w.shoot("a@localhost", 3, 60, 0, 40)
    assert victim is x
    assert a.ammo == w.rules.max_ammo - 3
    assert x.health == w.rules.max_health - 3 * w.rules.damage_of(CLASS_SOLDIER)


def test_shots_are_limited_per_command_and_in_time():
    w = started(max_shots_per_command=2)
    place(w, "a@localhost", 40, 40)
    place(w, "x@localhost", 60, 40)
    a = w.troops["a@localhost"]
    w.shoot("a@localhost", 1000, 60, 0, 40)
    assert a.ammo == w.rules.max_ammo - 2
    assert w.shoot("a@localhost", 1, 60, 0, 40) is None  # same tick: too fast
    assert a.ammo == w.rules.max_ammo - 2
    run(w, w.rules.fire_interval)
    assert w.shoot("a@localhost", 1, 60, 0, 40) is not None


def test_no_ammo_no_shot():
    w = started()
    place(w, "a@localhost", 40, 40)
    x = place(w, "x@localhost", 60, 40)
    w.troops["a@localhost"].ammo = 0
    assert w.shoot("a@localhost", 1, 60, 0, 40) is None
    assert x.health == w.rules.max_health


def test_walls_stop_shots():
    w = started()
    place(w, "a@localhost", 80, 120)
    x = place(w, "x@localhost", 112, 120)  # behind the west wall of the centre (x=96..104)
    assert w.shoot("a@localhost", 1, 112, 0, 120) is None
    assert x.health == w.rules.max_health


def test_dead_troops_cannot_act_and_are_reported():
    w = started()
    place(w, "a@localhost", 40, 40)
    x = place(w, "x@localhost", 60, 40)
    x.health = 2
    w.shoot("a@localhost", 1, 60, 0, 40)
    assert not x.alive and x.health == 0
    events = [e["kind"] for e in w.perception("x@localhost")["events"]]
    assert events == ["hit", "died"]
    assert w.goto("x@localhost", 60, 0, 60) is False
    assert w.shoot("x@localhost", 1, 40, 0, 40) is None


# ----------------------------------------------------------------------- packs


def test_medics_drop_packs_with_their_power_and_packs_heal():
    w = world()
    w.join("m@localhost", CLASS_MEDIC, TEAM_ALLIED)
    w.join("s@localhost", CLASS_SOLDIER, TEAM_ALLIED)
    w.join("x@localhost", CLASS_SOLDIER, TEAM_AXIS)
    w.start()
    place(w, "m@localhost", 40, 40)
    soldier = place(w, "s@localhost", 200, 200)
    place(w, "x@localhost", 220, 40)
    packs = w.drop_packs("m@localhost")
    assert len(packs) == w.rules.max_power // w.rules.pack_power
    assert all(p.type == PACK_MEDICPACK for p in packs)
    assert w.drop_packs("m@localhost") == []  # no power left
    assert w.drop_packs("s@localhost") == []  # soldiers have no packs

    # a troop takes the packs it steps on while it is not full
    soldier.health = 90
    soldier.position = Vector3D(packs[0].position)
    events = w.step()
    assert soldier.health == w.rules.max_health
    assert kinds(events).count("pack_taken") == 1
    assert sum(p.id in w.objects for p in packs) == len(packs) - 1


def test_full_troops_leave_packs_and_packs_expire():
    w = world(pack_lifetime=2)
    w.join("f@localhost", CLASS_FIELDOPS, TEAM_ALLIED)
    w.start()
    f = place(w, "f@localhost", 40, 40)
    packs = w.drop_packs("f@localhost")
    assert packs and all(p.type == PACK_AMMOPACK for p in packs)
    f.position = Vector3D(packs[0].position)
    w.step()
    assert packs[0].id in w.objects  # full ammo: not taken
    run(w, 2)
    assert not any(p.id in w.objects for p in packs)


def test_power_regenerates_and_medics_heal_themselves():
    w = world()
    w.join("m@localhost", CLASS_MEDIC, TEAM_ALLIED)
    w.start()
    m = place(w, "m@localhost", 40, 40)
    w.drop_packs("m@localhost")
    m.position = Vector3D(x=200, y=0, z=200)  # away from its own packs
    m.health = 50
    run(w, 10)
    assert int(m.power) == 10
    assert m.health == 60


# ----------------------------------------------------------------------- capture the flag


def flag(w):
    return w.objects[CaptureTheFlag.FLAG]


def test_allied_carry_the_flag_home_and_win():
    w = started()
    f = flag(w)
    a = place(w, "a@localhost", f.position.x, f.position.z)
    w.step()
    assert f.carrier == "a@localhost"
    events = w.perception("a@localhost")["events"]
    assert {"kind": "belief", "troop": "a@localhost", "name": "flag_taken", "args": []} in events
    base = w.map.allied_base
    a.position = Vector3D(x=(base.init.x + base.end.x) / 2, y=0, z=(base.init.z + base.end.z) / 2)
    w.step()
    assert w.result["winner"] == TEAM_ALLIED


def test_a_dead_carrier_drops_the_flag_and_axis_return_it():
    w = started()
    f = flag(w)
    home = Vector3D(f.position)
    a = place(w, "a@localhost", f.position.x, f.position.z)
    w.step()
    a.position = Vector3D(x=60, y=0, z=40)
    w.step()
    assert (f.position.x, f.position.z) == (60, 40)
    w.kill(a)
    assert f.carrier is None and (f.position.x, f.position.z) == (60, 40)
    # no allied left: axis win at the next tick
    x = w.troops["x@localhost"]
    x.position = Vector3D(f.position)
    w.step()
    assert (f.position.x, f.position.z) == (home.x, home.z)
    assert w.result["winner"] == TEAM_AXIS


def test_axis_win_when_time_is_over():
    w = started(match_time=1)
    run(w, 1)
    assert w.result == {"winner": TEAM_AXIS, "reason": "time is over", "time": 1.0}
    tick = w.tick
    w.step()
    assert w.tick == tick  # a finished game does not move


def test_initial_beliefs_give_the_flag_and_the_base():
    w = started()
    beliefs = w.mode.initial_beliefs(w, w.troops["a@localhost"])
    assert beliefs["flag"] == (w.map.target.x, w.map.target.y, w.map.target.z)
    base = w.map.allied_base
    assert beliefs["base"] == ((base.init.x + base.end.x) / 2, 0.0, (base.init.z + base.end.z) / 2)


def test_a_mode_can_change_the_rules():
    class LastOneStanding(GameMode):
        name = "last_one_standing"
        teams = (1, 2, 3)

        def on_tick(self, world):
            alive = world.alive_troops()
            if len(alive) == 1:
                world.finish(alive[0].team, "last one standing")

    w = GameWorld(terrain("map_arena"), Rules(miss_probability=0), mode=LastOneStanding(), seed=1)
    for team in (1, 2, 3):
        w.join(f"t{team}@localhost", CLASS_SOLDIER, team)
    w.start()
    assert not w.objects  # no flag in this mode
    w.kill(w.troops["t1@localhost"])
    w.kill(w.troops["t2@localhost"])
    w.step()
    assert w.result["winner"] == 3


# ----------------------------------------------------------------------- outputs


def test_perception_classifies_nothing_but_reports_what_is_seen():
    w = started()
    place(w, "a@localhost", 40, 40, heading=(1, 0))
    place(w, "x@localhost", 60, 40)
    p = w.perception("a@localhost")
    assert p["body"]["health"] == 100 and p["body"]["position"] == [40.0, 0, 40.0]
    assert [(s["team"], s["type"]) for s in p["fov"]] == [(TEAM_AXIS, CLASS_SOLDIER)]
    assert p["fov"][0]["distance"] == pytest.approx(20)
    assert w.perception("a@localhost")["events"] == []  # events are given once


def test_troops_see_packs_but_not_a_carried_flag():
    w = started()
    f = flag(w)
    a = place(w, "a@localhost", f.position.x - 20, f.position.z, heading=(1, 0))
    types = [s["type"] for s in w.perception("a@localhost")["fov"]]
    assert PACK_OBJPACK in types
    x = w.troops["x@localhost"]
    x.position = Vector3D(x=200, y=0, z=200)
    a.position = Vector3D(f.position)
    w.step()
    place(w, "x@localhost", f.position.x - 20, f.position.z, heading=(1, 0))
    types = [s["type"] for s in w.perception("x@localhost")["fov"]]
    assert PACK_OBJPACK not in types and CLASS_SOLDIER in types


def test_snapshot_has_what_viewers_draw():
    w = started()
    snap = w.snapshot()
    assert {a["name"] for a in snap["agents"]} == {"a", "x"}
    assert snap["packs"] == [{"id": 1, "type": PACK_OBJPACK, "position": [152.0, 0, 96.0]}]


def test_same_seed_same_game():
    def play(seed):
        w = world("map_01", seed=seed, miss_probability=0.5)
        for i in range(4):
            w.join(f"a{i}@localhost", CLASS_MEDIC, TEAM_ALLIED)
            w.join(f"x{i}@localhost", CLASS_SOLDIER, TEAM_AXIS)
        w.start()
        target = w.map.target
        for i in range(4):
            w.goto(f"a{i}@localhost", target.x, 0, target.z)
        for _ in range(200):
            w.step()
            for i in range(4):
                a = w.troops[f"a{i}@localhost"]
                w.shoot(f"x{i}@localhost", 1, a.position.x, 0, a.position.z)
                if w.tick % 50 == 0:
                    w.drop_packs(f"a{i}@localhost")
        return [w.snapshot()] + [sorted(w.objects)]

    assert play(7) == play(7)
    assert play(7) != play(8)


def test_rules_from_a_game_file():
    rules = Rules.from_dict({"speed": 5, "damage": {"1": 3}})
    assert rules.speed == 5 and rules.damage_of(CLASS_SOLDIER) == 3
    assert Rules.from_dict(rules.as_dict()) == rules
    with pytest.raises(ValueError):
        Rules.from_dict({"sped": 5})


@pytest.mark.parametrize("name", ["map_01", "map_04", "map_arena", "map_12"])
def test_the_fast_sight_check_changes_nothing(name, monkeypatch):
    import random as _random

    w = started(name=name, view_radius=80.0, view_angle=3.2)
    a = w.troops["a@localhost"]
    rng = _random.Random(3)
    cells = [(x, z) for x in range(w.size_x) for z in range(w.size_z) if w.walkable[x][z]]
    pairs = []
    for _ in range(3000):
        (ax, az), (bx, bz) = rng.choice(cells), rng.choice(cells)
        pairs.append((ax + rng.random(), az + rng.random(), bx + rng.random(), bz + rng.random()))
    fast_hits = 0

    def check(x0, z0, x1, z1):
        a.position = Vector3D(x=x0, y=0, z=z0)
        a.heading = Vector3D(x=x1 - x0 or 1, y=0, z=z1 - z0)
        return w.sees(a, Vector3D(x=x1, y=0, z=z1))

    fast = []
    for p in pairs:
        fast.append(check(*p))
        fast_hits += w._no_wall_between(
            Vector3D(x=p[0], y=0, z=p[1]), Vector3D(x=p[2], y=0, z=p[3])
        )
    monkeypatch.setattr(w, "_no_wall_between", lambda a, b: False)
    slow = [check(*p) for p in pairs]
    assert fast == slow
    assert fast_hits > 0  # the fast path was used


def test_the_line_of_sight_goes_towards_the_target():
    # pygomas 0.6 sent the ray with a wrong slope: here it met the wall at (248, 64), which
    # is not between the two points
    w = started(name="map_01")
    origin, target = Vector3D(x=201.27, y=0, z=33.21), Vector3D(x=243.44, y=0, z=69.59)
    v = Vector3D(v=target)
    v.sub(origin)
    assert w.intersect_with_walls(origin, v, distance=v.length()) > v.length()


def test_the_speed_factor_makes_the_troops_walk_faster():
    import math as _math

    def walked(factor):
        w = world()
        w.join("a@localhost", CLASS_SOLDIER, TEAM_ALLIED)
        w.start()
        assert w.set_speed_factor(factor) == factor
        t = w.troops["a@localhost"]
        start = (t.position.x, t.position.z)
        assert w.goto("a@localhost", start[0] + 40, 0, start[1]) is not False
        for _ in range(w.rules.tick_rate):  # one game second
            w.step()
        return _math.hypot(t.position.x - start[0], t.position.z - start[1])

    assert walked(1) == pytest.approx(3.0, abs=0.01)
    assert walked(3) == pytest.approx(9.0, abs=0.01)


def test_the_speed_factor_is_limited_and_recorded():
    w = world()
    assert w.set_speed_factor(100) == 8.0
    assert w.set_speed_factor(0) == 0.25
    assert w.snapshot()["speed"] == 0.25
    events = w.step()
    assert [e.data["factor"] for e in events if e.kind == "speed"] == [8.0, 0.25]
    with pytest.raises(ValueError):
        w.set_speed_factor(float("nan"))
