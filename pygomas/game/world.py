"""The state of a match and the rules that change it, tick by tick.

The world is the only authority: troops ask for things (commands) and the world decides,
following :class:`~pygomas.game.rules.Rules`, what happens. Nothing here knows about XMPP.
"""

import itertools
import math
import random
from collections import deque

import numpy as np

from loguru import logger

from pygomas.algorithms.jps import JPSAlgorithm
from pygomas.config import (
    CLASS_FIELDOPS,
    CLASS_MEDIC,
    PACK_AMMOPACK,
    PACK_MEDICPACK,
    PACK_NAME,
    TEAM_NONE,
)
from pygomas.stats import GameStatistic
from pygomas.utils.vector import Vector3D

from .events import Event
from .rules import Rules

# Packs each class can drop
PACK_OF_CLASS = {CLASS_MEDIC: PACK_MEDICPACK, CLASS_FIELDOPS: PACK_AMMOPACK}


def _xyz(v):
    return [v.x, v.y, v.z]


MIN_SPEED_FACTOR = 0.25
MAX_SPEED_FACTOR = 8.0


class TroopState:
    """What the world knows about a troop. Troops only get a copy (their perception)."""

    def __init__(self, name, troop_class, team, rules):
        self.name = name
        self.local = name.split("@")[0]
        self.type = troop_class
        self.team = team
        self.position = Vector3D()
        self.heading = Vector3D()
        self.velocity = Vector3D()
        self.destination = None  # Vector3D while walking
        self.path = deque()  # cells (x, z) still to walk through
        self.health = rules.max_health
        self.ammo = rules.max_ammo
        self.power = float(rules.max_power)
        self.alive = True
        self.number = 0  # stable id of the troop in the perceptions of the others
        self.carrying = None  # id of the GameObject carried (the flag)
        self.last_shot_at = -math.inf
        self._heal = 0.0  # fraction of a health point healed so far
        self.pending = []  # events for the troop's next perception

    def __repr__(self):
        return "<Troop {} team={} class={} health={} ammo={} at ({:.1f}, {:.1f})>".format(
            self.local, self.team, self.type, self.health, self.ammo,
            self.position.x, self.position.z,
        )  # fmt: skip


class GameObject:
    """Something on the map that troops can take: a medic or ammo pack, the flag..."""

    def __init__(self, id_, type_, team, x, z, render_id, expires_at=None):
        self.id = id_
        self.type = type_
        self.team = team
        self.position = Vector3D(x=x, y=0, z=z)
        self.home = Vector3D(self.position)
        self.render_id = render_id
        self.expires_at = expires_at  # game time, None: forever
        self.carrier = None  # name of the troop carrying it

    def __repr__(self):
        return "<{} {} at ({:.1f}, {:.1f})>".format(
            PACK_NAME.get(self.type, self.type), self.id, self.position.x, self.position.z
        )


class GameWorld:
    """A match: troops, objects, clock, rules and the game mode.

    Args:
        terrain: the loaded :class:`~pygomas.map.TerrainMap`.
        rules: the :class:`Rules` (defaults if None).
        mode: the :class:`~pygomas.game.modes.GameMode` (capture the flag if None).
        seed: seed of every random decision of the world (None: not reproducible).
        path_finder: a JPS path finder of ``terrain`` (built if None).
    """

    def __init__(self, terrain, rules=None, mode=None, seed=None, path_finder=None):
        from .modes import CaptureTheFlag

        self.map = terrain
        self.rules = rules or Rules()
        self.mode = mode or CaptureTheFlag()
        self.seed = seed
        self.rng = random.Random(seed)
        self.path_finder = path_finder or JPSAlgorithm(terrain.cost_terrain[:, :, 1])
        self.size_x = terrain.get_size_x()
        self.size_z = terrain.get_size_z()
        # walkable[x][z]: reading nested lists is much faster than numpy scalars
        self.walkable = (terrain.terrain[:, :, 1] != 0).tolist()
        # walls[x][z]: walls in the cells [0, x) x [0, z) (a summed-area table), to know at
        # once whether there is no wall at all between two points (see _no_wall_between)
        blocked = (terrain.terrain[:, :, 1] == 0).astype(np.int64)
        table = np.zeros((self.size_x + 1, self.size_z + 1), dtype=np.int64)
        table[1:, 1:] = blocked[: self.size_x, : self.size_z].cumsum(0).cumsum(1)
        self.walls = table.tolist()

        self.troops = {}
        self.objects = {}
        self.tick = 0
        self.started = False
        # Multiplies the speed of every troop (the viewer can change it during the match);
        # the game clock is not changed: only the troops walk faster or slower.
        self.speed_factor = 1.0
        self.result = None  # {"winner": team or None, "reason": str} once finished
        self.stats = GameStatistic()
        self._events = []
        self._render_ids = itertools.count(2)  # 1 is the flag in the render protocol
        self._names = itertools.count(1)
        self.mode.setup(self)

    # ----------------------------------------------------------------- clock and state

    @property
    def time(self):
        """Game seconds since the match started."""
        return self.tick * self.rules.dt

    @property
    def finished(self):
        return self.result is not None

    def can_walk(self, x, z):
        x, z = int(math.floor(x)), int(math.floor(z))
        return 0 <= x < self.size_x and 0 <= z < self.size_z and self.walkable[x][z]

    def alive_troops(self, team=None):
        return [t for t in self.troops.values() if t.alive and (team is None or t.team == team)]

    # ------------------------------------------------------------------ joining

    def join(self, name, troop_class, team):
        """Add a troop before the match starts. Returns its state, or None if refused."""
        if self.started:
            logger.warning("{} cannot join: the match already started".format(name))
            return None
        if name in self.troops:
            return None
        if team not in self.mode.teams:
            logger.warning("{} cannot join team {} in {}".format(name, team, self.mode.name))
            return None
        troop = TroopState(name, int(troop_class), int(team), self.rules)
        troop.number = len(self.troops) + 1
        x, z = self.free_cell_in(self.mode.spawn_area(self, troop))
        troop.position = Vector3D(x=x, y=0, z=z)
        self.troops[name] = troop
        logger.info("Spawn position for agent {} is ({}, {})".format(name, x, z))
        return troop

    def free_cell_in(self, area):
        """A random walkable cell, away from walls, inside ``area`` = (x0, z0, x1, z1)."""
        x0, z0, x1, z1 = (int(v) for v in area)
        free = self.path_finder.is_free
        cells = [(x, z) for x in range(x0, x1) for z in range(z0, z1) if free((x, z))]
        if not cells:
            logger.warning("No free cell in the area {}".format(area))
            cells = [(x, z) for x in range(x0, x1) for z in range(z0, z1) if self.can_walk(x, z)]
        if not cells:
            return (x0 + x1) // 2, (z0 + z1) // 2
        return self.rng.choice(cells)

    def start(self):
        self.started = True
        self.mode.on_start(self)

    # ------------------------------------------------------------------ events

    @property
    def troop_speed(self):
        """Map units per game second that the troops walk now."""
        return self.rules.speed * self.speed_factor

    def set_speed_factor(self, factor):
        """Make the troops walk ``factor`` times their normal speed. Returns the factor set."""
        factor = float(factor)
        if not math.isfinite(factor):
            raise ValueError("the speed factor must be a number")
        factor = min(max(factor, MIN_SPEED_FACTOR), MAX_SPEED_FACTOR)
        if factor != self.speed_factor:
            self.speed_factor = factor
            self.emit("speed", factor=factor)
        return factor

    def emit(self, kind, troop=None, to_troop=False, **data):
        """Record an event; the game mode sees it at once."""
        event = Event(kind, troop, data, to_troop)
        self._events.append(event)
        if to_troop and troop in self.troops:
            self.troops[troop].pending.append(event.as_dict())
        self.mode.on_event(self, event)
        return event

    # ------------------------------------------------------------------ the tick

    def step(self):
        """Advance the game one tick. Returns the events since the previous step."""
        if not self.started or self.finished:
            events, self._events = self._events, []
            return events
        dt = self.rules.dt
        self.tick += 1
        for troop in self.troops.values():
            if troop.alive:
                self._move(troop, dt)
                self._regenerate(troop, dt)
        for obj in self.objects.values():
            if obj.carrier is not None:
                carrier = self.troops[obj.carrier]
                obj.position = Vector3D(carrier.position)
        for troop in self.troops.values():
            if troop.alive:
                self._touch_objects(troop)
        self._expire_objects()
        self.mode.on_tick(self)
        if not self.finished and self.time >= self.rules.match_time:
            self.mode.on_time_up(self)
        events, self._events = self._events, []
        return events

    def _move(self, troop, dt):
        if not troop.path:
            return
        remaining = self.troop_speed * dt
        pos = troop.position
        while remaining > 0 and troop.path:
            tx, tz = troop.path[0]
            dx, dz = tx - pos.x, tz - pos.z
            distance = math.hypot(dx, dz)
            if distance > 1e-9:
                troop.heading = Vector3D(x=dx / distance, y=0, z=dz / distance)
            if distance <= remaining:
                pos.x, pos.z = float(tx), float(tz)
                remaining -= distance
                troop.path.popleft()
                continue
            nx = pos.x + dx / distance * remaining
            nz = pos.z + dz / distance * remaining
            if not self.can_walk(nx, nz):
                logger.info("{} is blocked at ({:.1f}, {:.1f})".format(troop.local, pos.x, pos.z))
                troop.path.clear()
                troop.destination = None
                troop.velocity = Vector3D()
                self.emit("blocked", troop.name, to_troop=True, position=_xyz(pos))
                return
            pos.x, pos.z = nx, nz
            remaining = 0
        if troop.path:
            h = troop.heading
            s = self.troop_speed
            troop.velocity = Vector3D(x=h.x * s, y=0, z=h.z * s)
        else:
            destination = troop.destination or Vector3D(pos)
            troop.destination = None
            troop.velocity = Vector3D()
            self.emit("target_reached", troop.name, to_troop=True, position=_xyz(destination))

    def _regenerate(self, troop, dt):
        rules = self.rules
        troop.power = min(rules.max_power, troop.power + rules.power_regen * dt)
        if troop.type == CLASS_MEDIC and troop.health < rules.max_health:
            troop._heal += rules.medic_heal * dt
            if troop._heal >= 1:
                points = int(troop._heal)
                troop._heal -= points
                troop.health = min(rules.max_health, troop.health + points)

    def _touch_objects(self, troop):
        reach = self.rules.pickup_distance
        for obj in list(self.objects.values()):
            if obj.carrier is not None or obj.id not in self.objects:
                continue
            if abs(obj.position.x - troop.position.x) > reach:
                continue
            if abs(obj.position.z - troop.position.z) > reach:
                continue
            if obj.type == PACK_MEDICPACK:
                if troop.health < self.rules.max_health:
                    self._take_pack(troop, obj, "health")
            elif obj.type == PACK_AMMOPACK:
                if troop.ammo < self.rules.max_ammo:
                    self._take_pack(troop, obj, "ammo")
            else:
                self.mode.on_touch(self, troop, obj)

    def _take_pack(self, troop, obj, attribute):
        quantity = self.rules.pack_quantity
        limit = self.rules.max_health if attribute == "health" else self.rules.max_ammo
        setattr(troop, attribute, min(limit, getattr(troop, attribute) + quantity))
        del self.objects[obj.id]
        self.stats.pack_taken(obj, troop.team)
        logger.info("{}: got a {} pack {}".format(troop.local, PACK_NAME[obj.type], obj.id))
        self.emit("pack_taken", troop.name, to_troop=True, type=obj.type, qty=quantity,
                  pack=obj.id)  # fmt: skip

    def _expire_objects(self):
        now = self.time
        for obj in list(self.objects.values()):
            if obj.expires_at is not None and obj.expires_at <= now:
                del self.objects[obj.id]
                self.stats.pack_destroyed(obj)
                self.emit("pack_expired", pack=obj.id, type=obj.type)

    # ------------------------------------------------------------------ commands

    def _commandable(self, name):
        troop = self.troops.get(name)
        if troop is None or not troop.alive or not self.started or self.finished:
            return None
        return troop

    def goto(self, name, x, y, z):
        """Walk to (x, z) along a path found by the world. False if there is no path."""
        troop = self._commandable(name)
        if troop is None:
            return False
        if not self.can_walk(x, z):
            logger.warning("[{}] goto: can't walk to ({}, {})".format(troop.local, x, z))
            self.emit("no_path", name, to_troop=True, position=[x, y, z])
            return False
        start = (troop.position.x, troop.position.z)
        path = self.path_finder.get_path(start, (x, z))
        if not path:
            logger.info("[{}] goto: no path to ({}, {})".format(troop.local, x, z))
            self.stop(name)
            self.emit("no_path", name, to_troop=True, position=[x, y, z])
            return False
        troop.path = deque(path)
        troop.destination = Vector3D(x=float(x), y=float(y), z=float(z))
        self.emit("destination", name, to_troop=True, position=[float(x), float(y), float(z)])
        # For the viewers: the route the troop will walk (its JPS jump points)
        self.emit("route", name, path=[[round(cx, 1), round(cz, 1)] for cx, cz in path])
        return True

    def stop(self, name):
        troop = self._commandable(name)
        if troop is None:
            return False
        troop.path.clear()
        troop.destination = None
        troop.velocity = Vector3D()
        return True

    def look_at(self, name, x, y, z):
        troop = self._commandable(name)
        if troop is None:
            return False
        heading = Vector3D(x=x - troop.position.x, y=0, z=z - troop.position.z)
        heading.normalize()
        troop.heading = heading
        return True

    def turn(self, name, angle):
        troop = self._commandable(name)
        if troop is None:
            return False
        h = troop.heading
        if h.x == 0 and h.z == 0:
            h = Vector3D(x=self.rng.random(), y=0, z=self.rng.random())
        norm = math.hypot(h.x, h.z)
        a = math.atan2(h.z, h.x) + angle
        troop.heading = Vector3D(x=norm * math.cos(a), y=0, z=norm * math.sin(a))
        return True

    def shoot(self, name, shots, x, y, z):
        """Fire ``shots`` shots towards (x, z). Returns the troop hit, or None."""
        troop = self._commandable(name)
        if troop is None:
            return None
        rules = self.rules
        if self.time - troop.last_shot_at < rules.fire_interval - 1e-9:
            return None  # too fast: ignored
        shots = min(int(shots), rules.max_shots_per_command, troop.ammo // rules.ammo_per_shot)
        if shots <= 0:
            return None
        troop.last_shot_at = self.time
        troop.ammo -= shots * rules.ammo_per_shot
        victim = self._shot_target(troop, Vector3D(x=x, y=0, z=z))
        self.stats.shoot(victim, troop.team)
        self.emit("shot", name, shots=shots, target=[x, y, z],
                  victim=victim.name if victim else None)  # fmt: skip
        if victim is not None:
            self.hurt(victim, rules.damage_of(troop.type) * shots, by=name)
        return victim

    def drop_packs(self, name):
        """Drop the packs of the troop's class while it has power. Returns them."""
        troop = self._commandable(name)
        if troop is None:
            return []
        pack_type = PACK_OF_CLASS.get(troop.type)
        if pack_type is None:
            return []
        packs = []
        while troop.power >= self.rules.pack_power:
            troop.power -= self.rules.pack_power
            for _ in range(20):
                x = troop.position.x + self.rng.random() * self.rules.pack_offset
                z = troop.position.z + self.rng.random() * self.rules.pack_offset
                if self.can_walk(x, z):
                    break
            else:
                x, z = troop.position.x, troop.position.z
            packs.append(
                self.place_object(
                    pack_type, x, z, team=troop.team, lifetime=self.rules.pack_lifetime, owner=name
                )  # fmt: skip
            )
        return packs

    # ------------------------------------------------------------------ operations
    # Used by game modes (and, in the future, by a BDI program of the manager).

    def hurt(self, troop, damage, by=None):
        if not troop.alive:
            return
        troop.health = max(0, troop.health - damage)
        self.emit("hit", troop.name, to_troop=True, damage=damage, by=by)
        if troop.health <= 0:
            self.kill(troop)

    def kill(self, troop):
        if not troop.alive:
            return
        troop.alive = False
        troop.health = 0
        troop.path.clear()
        troop.destination = None
        troop.velocity = Vector3D()
        logger.info("Agent {} died.".format(troop.name))
        self.emit("died", troop.name, to_troop=True, team=troop.team)

    def place_object(self, type_, x, z, team=TEAM_NONE, lifetime=None, owner=None, id_=None,
                     render_id=None):  # fmt: skip
        if id_ is None:
            id_ = "{}{}".format(PACK_NAME.get(type_, "obj").lower(), next(self._names))
        if render_id is None:
            render_id = next(self._render_ids)
        expires_at = None if lifetime is None else self.time + lifetime
        obj = GameObject(id_, type_, team, x, z, render_id, expires_at)
        self.objects[id_] = obj
        if type_ in (PACK_MEDICPACK, PACK_AMMOPACK):
            self.stats.pack_created(obj, team)
        logger.info("Added DinObject DO({},<{},{},{}>)".format(
            PACK_NAME.get(type_, type_), obj.position.x, 0.0, obj.position.z))  # fmt: skip
        self.emit("object_placed", owner, object=id_, type=type_, position=_xyz(obj.position))
        return obj

    def remove_object(self, id_):
        return self.objects.pop(id_, None)

    def give_belief(self, troop_name, belief, *args, remove=False):
        """Add (or remove) a belief of a troop in its next perception."""
        kind = "belief_removed" if remove else "belief"
        self.emit(kind, troop_name, to_troop=True, name=belief, args=list(args))

    def finish(self, winner, reason):
        """End the match. ``winner`` is a team (or None for nobody)."""
        if self.finished:
            return
        self.result = {"winner": winner, "reason": reason, "time": self.time}
        logger.success("GAME FINISHED: winner {} ({})".format(winner, reason))
        self.emit("finished", winner=winner, reason=reason)

    # ------------------------------------------------------------------ sight and shots

    def sees(self, troop, position):
        """``(distance, angle)`` if ``troop`` sees ``position``, else None.

        Visible: closer than the view radius, inside the view cone and with no wall in
        between (the same rules and results as pygomas 0.6).
        """
        origin = troop.position
        dx, dy, dz = position.x - origin.x, position.y - origin.y, position.z - origin.z
        radius = self.rules.view_radius
        if dx * dx + dy * dy + dz * dz >= radius * radius:  # most troops: far away
            return None
        v = Vector3D(x=dx, y=dy, z=dz)
        distance = v.length()
        if distance >= radius:
            return None
        heading = troop.heading
        angle = heading.dot(v)
        try:
            angle /= heading.length() * distance
        except ZeroDivisionError:
            angle = 0
        if angle < 0:
            return None
        angle = math.acos(min(1, angle))
        if angle > self.rules.view_angle:
            return None
        if not self._no_wall_between(origin, position):
            distance_terrain = self.intersect_with_walls(origin, v, distance=distance)
            if distance_terrain is None or not distance < distance_terrain:
                return None
        return distance, angle

    # How far (in cells) the ray of intersect_with_walls can be from the straight line, plus
    # the step it takes past its end
    _RAY_MARGIN = 2

    def _no_wall_between(self, a, b):
        """True if there is no wall in the rectangle around a and b (plus a margin), so the
        ray of :meth:`intersect_with_walls` from a cannot meet any before passing b. False
        when there may be one (or the rectangle leaves the map): then walk the ray."""
        m = self._RAY_MARGIN
        x0, x1 = math.floor(min(a.x, b.x)) - m, math.floor(max(a.x, b.x)) + m + 1
        z0, z1 = math.floor(min(a.z, b.z)) - m, math.floor(max(a.z, b.z)) + m + 1
        if x0 < 0 or z0 < 0 or x1 > self.size_x or z1 > self.size_z:
            return False
        w = self.walls
        return w[x1][z1] - w[x0][z1] - w[x1][z0] + w[x0][z0] == 0

    def field_of_view(self, troop):
        """What ``troop`` sees: list of dicts with team, type, angle, distance, health, x, y, z."""
        seen = []
        if troop.heading.length() == 0:
            return seen
        for other in self.troops.values():
            if other is troop or not other.alive:
                continue
            s = self.sees(troop, other.position)
            if s is not None:
                seen.append(
                    self._sight(
                        other.number, other.team, other.type, s, other.health, other.position
                    )
                )
        for obj in self.objects.values():
            if obj.carrier is not None:
                continue
            s = self.sees(troop, obj.position)
            if s is not None:
                seen.append(self._sight(obj.render_id, obj.team, obj.type, s, -1, obj.position))
        return seen

    @staticmethod
    def _sight(id_, team, type_, seen, health, position):
        distance, angle = seen
        return {
            "id": id_, "team": team, "type": type_, "angle": angle, "distance": distance,
            "health": health, "x": position.x, "y": position.y, "z": position.z,
        }  # fmt: skip

    def _shot_target(self, shooter, target):
        """The troop hit by a shot of ``shooter`` towards ``target``, or None."""
        if self.rng.random() <= self.rules.miss_probability:
            return None
        direction = Vector3D(target)
        direction.sub(shooter.position)
        direction.y = 0
        direction.normalize()
        if direction.length() == 0:
            return None
        victim, min_distance = None, math.inf
        r2 = self.rules.hit_radius**2
        d2 = direction.dot(direction)
        for other in self.troops.values():
            if other is shooter or not other.alive:
                continue
            rel = Vector3D(shooter.position)
            rel.sub(other.position)
            dv = rel.dot(direction)
            sq = dv * dv - (d2 * rel.dot(rel) - r2)
            if sq < 0:
                continue
            sq = math.sqrt(sq)
            distance = min((-dv + sq) / d2, (-dv - sq) / d2)
            if 0 < distance < min_distance:
                min_distance, victim = distance, other
        if victim is not None:
            towards = Vector3D(victim.position)
            towards.sub(shooter.position)
            wall = self.intersect_with_walls(shooter.position, towards, min_distance)
            if wall != 0.0 and wall < min_distance:
                victim = None
        return victim

    def intersect_with_walls(self, origin, vector, distance=1e10):
        """Distance from ``origin`` to the first wall along ``vector``.

        Stops (returning the distance walked) once past ``distance``; 0.0 if it leaves the
        map without meeting a wall. The algorithm of pygomas 0.6, with the direction of the
        ray fixed.
        """
        if vector.length() == 0:
            return 0.0
        step = Vector3D(v=vector)
        step.normalize()
        inc = 0
        sgn = 1.0
        e = 0.0
        # One cell along the main axis per step. (pygomas 0.6 divided the second
        # component after changing the first, so the ray did not go towards the target.)
        ax, az = abs(step.x), abs(step.z)
        if ax > az:
            if step.z < 0:
                sgn = -1
            step.x /= ax
            step.z /= ax
        else:
            if step.x < 0:
                sgn = -1
            inc = 1
            step.x /= az
            step.z /= az
        walked = 0.0
        step_length = math.hypot(step.x, step.z)
        px, pz = origin.x, origin.z
        walkable, size_x, size_z = self.walkable, self.size_x, self.size_z
        while True:
            if inc == 0:
                if e + abs(step.z) + 0.5 >= 1:
                    pz += sgn
                    e -= 1
                e += abs(step.z)
                px += step.x
            else:
                if e + abs(step.x) + 0.5 >= 1:
                    px += sgn
                    e -= 1
                e += abs(step.x)
                pz += step.z
            cx, cz = int(math.floor(px)), int(math.floor(pz))
            if not (0 <= cx < size_x and 0 <= cz < size_z and walkable[cx][cz]):
                return walked
            if px < 0 or pz < 0 or px >= size_x or pz >= size_z:
                return 0.0
            walked += step_length
            if walked > distance:
                return walked

    # ------------------------------------------------------------------ outputs

    def perception(self, name):
        """What troop ``name`` knows now: its body, its field of view and its new events."""
        troop = self.troops[name]
        events, troop.pending = troop.pending, []
        d = troop.destination
        return {
            "t": round(self.time, 3),
            "body": {
                "position": _xyz(troop.position),
                "velocity": _xyz(troop.velocity),
                "heading": _xyz(troop.heading),
                "destination": _xyz(d) if d is not None else None,
                "path": [list(c) for c in troop.path],
                "health": troop.health,
                "ammo": troop.ammo,
                "power": int(troop.power),
                "carrying": troop.carrying is not None,
            },
            "fov": self.field_of_view(troop) if troop.alive else [],
            "events": events,
        }

    def perception_due(self):
        return self.tick % self.rules.perception_every == 0

    def snapshot(self):
        """What viewers draw and replays record."""
        return {
            "t": round(self.time, 3),
            "speed": self.speed_factor,
            "agents": [
                {
                    "name": t.local,
                    "type": t.type,
                    "team": t.team,
                    "health": t.health,
                    "ammo": t.ammo,
                    "carrying": t.carrying is not None,
                    "position": _xyz(t.position),
                    "velocity": _xyz(t.velocity),
                    "heading": _xyz(t.heading),
                }  # fmt: skip
                for t in self.troops.values()
            ],
            "packs": [
                {"id": o.render_id, "type": o.type, "position": _xyz(o.position)}
                for o in self.objects.values()
                if o.carrier is None
            ],
        }
