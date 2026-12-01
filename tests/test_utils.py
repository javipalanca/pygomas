import math

import pytest

from pygomas.utils.mobile import Mobile
from pygomas.utils.threshold import Threshold
from pygomas.utils.vector import Vector3D


@pytest.fixture
def vector():
    return Vector3D(x=3, y=4, z=12)


def test_vector_length(vector):
    assert vector.length() == 13


def test_vector_add_sub(vector):
    v = Vector3D(x=1, y=2, z=3)
    v.add(vector)
    assert (v.x, v.y, v.z) == (4, 6, 15)
    v.sub(vector)
    assert (v.x, v.y, v.z) == (1, 2, 3)


def test_vector_dot_cross():
    assert Vector3D(x=2, y=3, z=0.5).dot(Vector3D(x=3, y=4, z=12)) == 24
    z = Vector3D(x=1).cross(Vector3D(y=1))
    assert (z.x, z.y, z.z) == (0, 0, 1)


def test_vector_normalize(vector):
    v = Vector3D(vector)
    v.normalize()
    assert math.isclose(v.length(), 1.0)
    zero = Vector3D()
    zero.normalize()  # must not divide by zero
    assert zero.length() == 0


def test_vector_copy_eq_str(vector):
    copy = Vector3D(vector)
    assert copy == vector
    assert not (copy != vector)
    copy.x = 0
    assert copy != vector
    assert str(vector) == "<3,4,12>"


def test_mobile_orientation_and_position():
    m = Mobile(velocity_value=2)
    m.calculate_new_orientation(Vector3D(x=10, y=0, z=0))
    assert (m.velocity.x, m.velocity.z) == (2.0, 0.0)
    assert (m.heading.x, m.heading.z) == (1.0, 0.0)
    pos = m.calculate_position(dt=0.5)
    assert (pos.x, pos.z) == (1.0, 0.0)


def test_mobile_orientation_on_destination_keeps_heading():
    m = Mobile()
    m.calculate_new_orientation(Vector3D(x=0, y=0, z=5))
    m.position = Vector3D(x=0, y=0, z=5)
    m.calculate_new_orientation(Vector3D(x=0, y=0, z=5))
    assert m.velocity.length() == 0
    assert m.heading.z == 1.0


def test_threshold_defaults_and_clamping():
    t = Threshold()
    assert (t.get_health(), t.get_ammo(), t.get_aim(), t.get_shot(), t.get_look()) == (
        50,
        50,
        1,
        1,
        1,
    )
    t.set_health(150)
    t.set_ammo(-3)
    t.set_aim(0)
    t.set_shot(99)
    t.set_look(101)
    assert (t.health, t.ammo, t.aim, t.shot, t.look) == (100, 0, 1, 20, 100)
