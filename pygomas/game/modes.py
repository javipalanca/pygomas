"""Game modes: the rules that decide what objects mean and who wins.

A mode only uses the hooks below and the public operations of
:class:`~pygomas.game.world.GameWorld` (``finish``, ``place_object``, ``remove_object``,
``give_belief``, ``hurt``, ``kill``...). That keeps the door open to modes written as a BDI
program of the manager: events would become its beliefs and those operations its actions.
"""

from loguru import logger

from pygomas.config import PACK_OBJPACK, TEAM_ALLIED, TEAM_AXIS, TEAM_NONE
from pygomas.utils.vector import Vector3D

TEAM_NAMES = {TEAM_ALLIED: "ALLIED", TEAM_AXIS: "AXIS"}


class GameMode:
    """Base class of game modes. Every hook is optional."""

    name = "base"
    teams = (TEAM_ALLIED, TEAM_AXIS)

    def setup(self, world):
        """Called once, when the world is created: place the objectives."""

    def spawn_area(self, world, troop):
        """(x0, z0, x1, z1) where ``troop`` appears. Default: the whole map."""
        return 0, 0, world.size_x, world.size_z

    def initial_beliefs(self, world, troop):
        """Beliefs given to ``troop`` when the match starts: {name: value}."""
        return {}

    def on_start(self, world):
        """The match starts (every troop joined)."""

    def on_event(self, world, event):
        """Called for every event, when it happens."""

    def on_touch(self, world, troop, obj):
        """``troop`` stepped on ``obj`` (an object that is not a medic or ammo pack)."""

    def on_tick(self, world):
        """Called after every tick: check the end of the match here."""

    def on_time_up(self, world):
        """The match time is over. Default: nobody wins."""
        world.finish(None, "time is over")


def base_area(terrain, team):
    base = terrain.allied_base if team == TEAM_ALLIED else terrain.axis_base
    return base.init.x, base.init.z, base.end.x, base.end.z


class CaptureTheFlag(GameMode):
    """The classic pygomas game.

    The allied team wins if one of them carries the flag to the allied base. The axis team
    wins when the time is over or every allied troop is dead. A troop that dies drops the
    flag where it is; an axis troop that touches a dropped flag sends it back to its place.
    """

    name = "capture_the_flag"
    FLAG = "flag"

    def setup(self, world):
        t = world.map.target
        world.place_object(PACK_OBJPACK, t.x, t.z, team=TEAM_NONE, id_=self.FLAG, render_id=1)

    def flag(self, world):
        return world.objects[self.FLAG]

    def spawn_area(self, world, troop):
        return base_area(world.map, troop.team)

    def initial_beliefs(self, world, troop):
        x0, z0, x1, z1 = base_area(world.map, troop.team)
        flag = self.flag(world).home
        return {
            "flag": (flag.x, flag.y, flag.z),
            "base": ((x0 + x1) / 2, 0.0, (z0 + z1) / 2),
        }

    def on_touch(self, world, troop, obj):
        if obj.id != self.FLAG:
            return
        if troop.team == TEAM_ALLIED:
            obj.carrier = troop.name
            troop.carrying = obj.id
            world.stats.pack_taken(obj, TEAM_ALLIED)
            logger.info("{}: got the objective pack".format(troop.name))
            world.give_belief(troop.name, "flag_taken")
            world.emit("flag_taken", troop.name)
        elif troop.team == TEAM_AXIS and (
            obj.position.x != obj.home.x or obj.position.z != obj.home.z
        ):
            obj.position = Vector3D(obj.home)
            world.stats.pack_taken(obj, TEAM_AXIS)
            logger.info("{}: returned the objective pack".format(troop.name))
            world.emit("flag_returned", troop.name)

    def on_event(self, world, event):
        if event.kind != "died":
            return
        troop = world.troops.get(event.troop)
        if troop is None or troop.carrying != self.FLAG:
            return
        flag = self.flag(world)
        flag.carrier = None
        flag.position = Vector3D(troop.position)
        troop.carrying = None
        world.stats.objective_lost(troop.team)
        logger.info("Agent {} lost the ObjectivePack.".format(troop.name))
        world.emit("flag_dropped", troop.name, position=[flag.position.x, 0.0, flag.position.z])

    def on_tick(self, world):
        flag = self.flag(world)
        if flag.carrier is not None:
            carrier = world.troops[flag.carrier]
            x0, z0, x1, z1 = base_area(world.map, TEAM_ALLIED)
            if x0 < carrier.position.x < x1 and z0 < carrier.position.z < z1:
                world.finish(TEAM_ALLIED, "the flag reached the allied base")
                return
        if not world.alive_troops(TEAM_ALLIED):
            world.finish(TEAM_AXIS, "every allied troop is dead")

    def on_time_up(self, world):
        world.finish(TEAM_AXIS, "time is over")
