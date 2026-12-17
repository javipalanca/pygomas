"""Replay files: the exact record of a match.

A replay is a gzip file of JSON lines: a header (format, versions, map, rules, mode, seed,
troops), one line per recorded frame (world snapshot + events since the previous frame) and
a last line with the result. Written by the manager (``--replay``), shown by the web viewer
(``pygomas replay FILE``).
"""

import gzip
import json

from pygomas import __version__
from pygomas.map import MAP_SCALE

FORMAT = "pygomas-replay"
VERSION = 1

# Events worth showing in a viewer (the others are for the troops)
VIEWER_EVENTS = {
    "shot", "hit", "died", "pack_taken", "pack_expired", "object_placed",
    "flag_taken", "flag_dropped", "flag_returned", "finished", "route", "speed",
}  # fmt: skip


def _round(values):
    return [round(v, 2) for v in values]


def compact(snapshot):
    """A snapshot with rounded numbers (smaller files, same picture)."""
    return {
        "t": snapshot["t"],
        "speed": snapshot.get("speed", 1.0),
        "agents": [
            dict(
                a,
                position=_round(a["position"]),
                velocity=_round(a["velocity"]),
                heading=_round(a["heading"]),
            )  # fmt: skip
            for a in snapshot["agents"]
        ],
        "packs": [dict(p, position=_round(p["position"])) for p in snapshot["packs"]],
    }


def describe_map(world):
    """The map of a world as the viewers need it (walls at the resolution of the map file)."""
    terrain = world.map
    rows = []
    for z in range(0, world.size_z, MAP_SCALE):
        cells = range(0, world.size_x, MAP_SCALE)
        rows.append("".join(" " if world.walkable[x][z] else "*" for x in cells))

    def area(base):
        return [base.init.x, base.init.z, base.end.x, base.end.z, getattr(base, "draw", True)]

    return {
        "size": [world.size_x, world.size_z],
        "scale": MAP_SCALE,
        "walls": rows,
        "allied_base": area(terrain.allied_base),
        "axis_base": area(terrain.axis_base),
        "target": [terrain.target.x, terrain.target.z],
    }


def header(world, map_name):
    return {
        "format": FORMAT,
        "version": VERSION,
        "pygomas": __version__,
        "map_name": map_name,
        "map": describe_map(world),
        "mode": world.mode.name,
        "rules": world.rules.as_dict(),
        "seed": world.seed,
        "troops": [
            {"name": t.local, "team": t.team, "type": t.type} for t in world.troops.values()
        ],
    }


def frame(snapshot, events=()):
    d = compact(snapshot)
    d["events"] = [e.as_dict() if hasattr(e, "as_dict") else e for e in events
                   if (e.kind if hasattr(e, "kind") else e.get("kind")) in VIEWER_EVENTS]  # fmt: skip
    return d


class ReplayWriter:
    """Writes a replay file, frame by frame."""

    def __init__(self, path, head):
        self.path = path
        self.file = gzip.open(path, "wt", encoding="utf-8")
        self._write(head)
        self.frames = 0

    def _write(self, obj):
        self.file.write(json.dumps(obj, separators=(",", ":")))
        self.file.write("\n")

    def write_frame(self, data):
        self._write({"frame": data})
        self.frames += 1

    def close(self, result=None):
        if self.file is None:
            return
        self._write({"result": result})
        self.file.close()
        self.file = None


def read_replay(path):
    """(header, frames, result) of a replay file. Raises ValueError if it is not one."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        try:
            head = json.loads(f.readline())
        except (OSError, ValueError) as e:
            raise ValueError("{} is not a pygomas replay: {}".format(path, e)) from None
        if not isinstance(head, dict) or head.get("format") != FORMAT:
            raise ValueError("{} is not a pygomas replay".format(path))
        if head.get("version", 0) > VERSION:
            raise ValueError("{} needs a newer pygomas".format(path))
        frames, result = [], None
        for line in f:
            item = json.loads(line)
            if "frame" in item:
                frames.append(item["frame"])
            elif "result" in item:
                result = item["result"]
    return head, frames, result
