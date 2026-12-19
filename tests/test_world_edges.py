"""The game world: the less common paths (refused commands, walls, edges of the map)."""

from collections import deque

from pygomas.config import (
    CLASS_FIELDOPS,
    CLASS_MEDIC,
    CLASS_SOLDIER,
    PACK_AMMOPACK,
    PACK_MEDICPACK,
    TEAM_ALLIED,
    TEAM_AXIS,
)
from pygomas.utils.vector import Vector3D

from .test_world import kinds, place, run, started, world


def test_troops_and_objects_describe_themselves():
    w = started()
    assert "a@localhost" not in repr(w.troops["a@localhost"])  # the local name is enough
    assert "team=" in repr(w.troops["a@localhost"])
    obj = next(iter(w.objects.values()))
    assert repr(obj).startswith("<") and str(obj.id) in repr(obj)


def test_free_cell_in_an_area_of_walls_or_next_to_walls():
    w = world()
    # Only walls (the border of the map): its centre, though nobody can stand there
    assert w.free_cell_in((0, 0, 4, 4)) == (2, 2)
    # Walkable cells, all of them next to a wall: one of those
    x, z = w.free_cell_in((8, 8, 10, 10))
    assert w.can_walk(x, z)


def test_a_troop_stops_when_its_path_meets_a_wall():
    w = started()
    troop = place(w, "a@localhost", 100, 112)
    troop.path = deque([(130, 112)])  # through the wall at x = 104..111
    troop.destination = Vector3D(x=130, y=0, z=112)
    events = run(w, 3)
    assert "blocked" in kinds(events)
    assert troop.destination is None and not troop.path
    assert troop.position.x < 104


def test_ammo_packs_refill_who_needs_ammo():
    w = started()
    troop = place(w, "a@localhost", 60, 60)
    troop.ammo = 10
    w.place_object(PACK_AMMOPACK, 60, 60, team=TEAM_ALLIED)
    run(w, 0.2)
    assert troop.ammo > 10


def test_goto_with_no_path_stops_the_troop():
    w = started()
    place(w, "a@localhost", 60, 60)
    w.path_finder.get_path = lambda start, goal: False
    assert w.goto("a@localhost", 200, 0, 200) is False
    events = w.step()
    assert "no_path" in kinds(events)
    assert w.troops["a@localhost"].destination is None


def test_stop_ends_a_walk():
    w = started()
    place(w, "a@localhost", 60, 60)
    assert w.goto("a@localhost", 200, 0, 200)
    assert w.stop("a@localhost")
    troop = w.troops["a@localhost"]
    assert troop.destination is None and not troop.path and troop.velocity.length() == 0


def test_unknown_or_dead_troops_cannot_be_commanded():
    w = started()
    w.kill(w.troops["x@localhost"])
    for name in ("nobody@localhost", "x@localhost"):
        assert w.stop(name) is False
        assert w.look_at(name, 1, 0, 1) is False
        assert w.turn(name, 1.0) is False
        assert w.shoot(name, 1, 1, 0, 1) is None
        assert w.drop_packs(name) == []


def test_turning_without_a_heading_picks_one():
    w = started()
    troop = place(w, "a@localhost", 60, 60, heading=(0, 0))
    assert w.turn("a@localhost", 0.5)
    assert troop.heading.length() > 0


def test_soldiers_have_no_packs_to_drop():
    w = started()
    assert w.drop_packs("a@localhost") == []


def test_packs_fall_under_the_troop_when_there_is_no_room_around():
    w = world()
    w.join("m@localhost", CLASS_MEDIC, TEAM_ALLIED)
    w.join("f@localhost", CLASS_FIELDOPS, TEAM_ALLIED)
    w.start()
    troop = place(w, "m@localhost", 60, 60)
    troop.power = w.rules.pack_power
    w.can_walk = lambda x, z: False
    packs = w.drop_packs("m@localhost")
    assert len(packs) == 1 and packs[0].type == PACK_MEDICPACK
    assert (packs[0].position.x, packs[0].position.z) == (60, 60)


def test_hurting_or_killing_the_dead_does_nothing():
    w = started()
    victim = w.troops["x@localhost"]
    w.kill(victim)
    events = w.step()
    w.hurt(victim, 10)
    w.kill(victim)
    assert kinds(w.step()).count("died") == 0
    assert kinds(events).count("died") == 1


def test_objects_can_be_removed_and_a_match_ends_once():
    w = started()
    obj = w.place_object(PACK_MEDICPACK, 60, 60)
    assert w.remove_object(obj.id) is obj
    assert w.remove_object(obj.id) is None
    w.finish(TEAM_ALLIED, "first")
    w.finish(TEAM_AXIS, "second")
    assert w.result["winner"] == TEAM_ALLIED and w.result["reason"] == "first"


def test_sight_limits():
    w = started()
    troop = place(w, "a@localhost", 60, 60, heading=(1, 0))
    assert w.sees(troop, Vector3D(x=80, y=0, z=60)) is not None  # in front
    assert w.sees(troop, Vector3D(x=40, y=0, z=60)) is None  # behind
    assert w.sees(troop, Vector3D(x=60, y=0, z=80)) is None  # to the side, out of the cone
    assert w.sees(troop, Vector3D(x=60 + w.rules.view_radius, y=0, z=60)) is None  # too far
    troop.heading = Vector3D()  # no heading: nothing is in its cone
    assert w.sees(troop, Vector3D(x=70, y=0, z=60)) is None


def test_sight_check_near_the_edge_of_the_map_walks_the_ray():
    w = world()
    assert w._no_wall_between(Vector3D(x=1, y=0, z=1), Vector3D(x=20, y=0, z=20)) is False


def test_shooting_at_oneself_hits_nobody():
    w = started()
    place(w, "a@localhost", 60, 60)
    assert w.shoot("a@localhost", 1, 60, 0, 60) is None


def test_rays():
    w = world()
    assert w.intersect_with_walls(Vector3D(x=60, y=0, z=60), Vector3D()) == 0.0
    # A ray that leaves the map from a cell outside it
    assert w.intersect_with_walls(Vector3D(x=-5, y=0, z=60), Vector3D(x=-1, y=0, z=0)) == 0.0
    # A ray that meets the wall in front of it
    d = w.intersect_with_walls(Vector3D(x=60, y=0, z=112), Vector3D(x=1, y=0, z=0))
    assert 40 <= d <= 50


def test_the_soldier_class_has_its_damage():
    w = world()
    assert w.rules.damage_of(CLASS_SOLDIER) >= w.rules.damage_of(CLASS_MEDIC)
