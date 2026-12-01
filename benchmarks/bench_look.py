"""Micro-benchmark: cost of the manager's per-DATA-message work (look + pack check).

    uv run python benchmarks/bench_look.py [map_name]
"""

import random
import sys
import time

from loguru import logger

from pygomas.agents.bditroop import CLASS_SOLDIER
from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.manager import Manager, MicroAgent
from pygomas.utils.vector import Vector3D

logger.remove()


def build(map_name, n_agents, seed=1):
    random.seed(seed)
    mgr = Manager(name="cmanager@localhost", map_name=map_name)
    mgr.map.load_map(map_name, mgr.config)
    free = [
        (x, z)
        for x in range(mgr.map.get_size_x())
        for z in range(mgr.map.get_size_z())
        if mgr.map.can_walk(x, z)
    ]
    for i in range(n_agents):
        a = MicroAgent()
        a.jid = f"a{i}@localhost"
        a.team = TEAM_ALLIED if i % 2 else TEAM_AXIS
        a.type = CLASS_SOLDIER
        a.health = 100
        x, z = random.choice(free)
        a.locate.position = Vector3D(x=x, y=0, z=z)
        h = Vector3D(x=random.uniform(-1, 1), y=0, z=random.uniform(-1, 1))
        h.normalize()
        a.locate.heading = h
        mgr.agents[a.jid] = a
    return mgr


def bench(map_name, n_agents, rounds=3):
    mgr = build(map_name, n_agents)
    jids = list(mgr.agents)
    start = time.perf_counter()
    for _ in range(rounds):
        for jid in jids:
            mgr.look(jid)
    per_call = (time.perf_counter() - start) / (rounds * len(jids))
    return per_call


if __name__ == "__main__":
    map_name = sys.argv[1] if len(sys.argv) > 1 else "map_arena"
    print(f"map={map_name}  (troops send DATA at 20 Hz -> demand = 20*N look() per second)")
    print(f"{'N':>4} {'look() ms':>10} {'max msgs/s':>11} {'demand/s':>9} {'load':>6}")
    for n in (10, 20, 40, 60, 100):
        t = bench(map_name, n)
        capacity = 1 / t
        demand = 20 * n
        print(f"{n:>4} {t * 1000:>10.2f} {capacity:>11.0f} {demand:>9} {demand / capacity:>5.0%}")
