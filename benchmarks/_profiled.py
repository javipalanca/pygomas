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
registered = set()
_look = Manager.look


def _counting_look(self, name):
    data_per_troop[name] += 1
    registered.update(self.agents)
    return _look(self, name)


Manager.look = _counting_look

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
                "silent_troops": sorted(registered - set(data_per_troop)),
            },
            f,
        )
