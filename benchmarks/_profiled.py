"""Run the pygomas CLI (optionally under cProfile) and write wall/CPU time on exit.

    python benchmarks/_profiled.py OUT_PREFIX [--no-profile] -- <pygomas cli args>
"""

import cProfile
import json
import resource
import sys
import time

out = sys.argv[1]
profile = "--no-profile" not in sys.argv
args = sys.argv[sys.argv.index("--") + 1 :]

import collections  # noqa: E402

from pygomas.cli import cli  # noqa: E402
from pygomas.manager import Manager  # noqa: E402

# Count DATA messages processed per troop (Manager.look runs once per DATA message).
data_per_troop = collections.Counter()
first_last = {}
registered = set()
_look = Manager.look


def _counting_look(self, name):
    data_per_troop[name] += 1
    now = time.monotonic()
    first_last[name] = (first_last.get(name, (now, now))[0], now)
    registered.update(self.agents)
    return _look(self, name)


Manager.look = _counting_look

# Messages queued per behaviour class (SPADE queues every message in every behaviour whose
# template matches; a behaviour without template matches everything).
from spade.behaviour import CyclicBehaviour  # noqa: E402

enqueued = collections.Counter()
_enqueue = CyclicBehaviour.enqueue


async def _counting_enqueue(self, message):
    enqueued[type(self).__name__] += 1
    return await _enqueue(self, message)


CyclicBehaviour.enqueue = _counting_enqueue

profiler = cProfile.Profile() if profile else None
start = time.time()
try:
    if profiler:
        profiler.enable()
    cli.main(args=args, standalone_mode=False)
finally:
    if profiler:
        profiler.disable()
        profiler.dump_stats(out + ".prof")
    ru = resource.getrusage(resource.RUSAGE_SELF)
    with open(out + ".json", "w") as f:
        json.dump(
            {
                "wall": time.time() - start,
                "cpu": ru.ru_utime + ru.ru_stime,
                "data_per_troop": dict(data_per_troop),
                # DATA rate while the troop was active (first to last report: dead troops stop)
                "active_hz": {
                    k: (data_per_troop[k] - 1) / (last - first)
                    for k, (first, last) in first_last.items()
                    if last - first > 1
                },
                "silent_troops": sorted(registered - set(data_per_troop)),
                "enqueued": dict(enqueued),
            },
            f,
        )
