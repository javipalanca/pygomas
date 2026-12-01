"""Play a real game with N troops and report CPU per process and message rates.

Processes: standalone XMPP server (`spade run`), manager, troops and a render dump.

    uv run python benchmarks/profile_game.py --troops 30 --time 30 [--no-profile] [--map map_arena]

Rates come from cProfile call counts (so they are measured *with* profiling overhead);
use --no-profile to get CPU usage without that overhead.
"""

import argparse
import json
import os
import pstats
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).parent


def wait_port(port, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(port)


def cpu_of(proc):
    """Wait for a child and return its CPU seconds (user + sys)."""
    _, _, ru = os.wait4(proc.pid, 0)
    proc.returncode = 0
    return ru.ru_utime + ru.ru_stime


def calls(stats, *needles):
    total = 0
    for (filename, _, func), (cc, nc, *_rest) in stats.stats.items():
        for needle in needles:
            file_part, _, func_name = needle.rpartition(":")
            if func == func_name and filename.endswith(file_part):
                total += nc
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--troops", type=int, default=20)
    ap.add_argument("--time", type=int, default=30)
    ap.add_argument("--map", default="map_arena")
    ap.add_argument("--no-profile", action="store_true")
    ap.add_argument("--keep", help="directory to keep logs/profiles")
    opts = ap.parse_args()

    work = Path(opts.keep or tempfile.mkdtemp(prefix="pygomas-bench-"))
    work.mkdir(parents=True, exist_ok=True)
    n = opts.troops
    per_team = n // 2
    team = [
        {"rank": "BDISoldier", "name": "s", "password": "x", "amount": per_team - 2 * (per_team // 4)},
        {"rank": "BDIMedic", "name": "m", "password": "x", "amount": per_team // 4},
        {"rank": "BDIFieldOp", "name": "f", "password": "x", "amount": per_team // 4},
    ]
    game = {
        "axis": [dict(t, name=t["name"] + "ax") for t in team if t["amount"]],
        "allied": [dict(t, name=t["name"] + "al") for t in team if t["amount"]],
    }
    (work / "game.json").write_text(json.dumps(game))
    prof = ["--no-profile"] if opts.no_profile else []
    py = sys.executable
    logs = {k: open(work / f"{k}.log", "w") for k in ("server", "manager", "troops", "dump")}

    server = subprocess.Popen(
        [str(Path(py).parent / "spade"), "run", "--host", "localhost", "--memory"],
        stdout=logs["server"], stderr=subprocess.STDOUT, cwd=work,
        start_new_session=True,  # `spade run` forks helpers: kill the whole group at the end
    )
    wait_port(5222)
    manager = subprocess.Popen(
        [py, str(HERE / "_profiled.py"), str(work / "manager"), *prof, "--",
         "manager", "-np", str(2 * per_team), "-m", opts.map, "-t", str(opts.time), "--port", "8011"],
        stdout=logs["manager"], stderr=subprocess.STDOUT, cwd=work,
    )
    wait_port(8011)
    dump = subprocess.Popen(
        [py, "-m", "pygomas.cli", "dump", "--port", "8011", "--log", str(work / "game.replay")],
        stdout=logs["dump"], stderr=subprocess.STDOUT, cwd=work,
    )
    troops = subprocess.Popen(
        [py, str(HERE / "_profiled.py"), str(work / "troops"), *prof, "--", "run", "-g", "game.json"],
        stdout=logs["troops"], stderr=subprocess.STDOUT, cwd=work,
    )
    cpu = {}
    cpu["troops"] = cpu_of(troops)
    cpu["manager"] = cpu_of(manager)
    cpu["dump"] = cpu_of(dump)
    # os.killpg, not Popen.kill(): the latter would reap the process before wait4.
    os.killpg(server.pid, signal.SIGKILL)
    cpu["server"] = cpu_of(server)

    # Real match duration (games end early when the flag is captured), from the stats file:
    # "Duration: [0:00:15.002]"
    match = opts.time
    stats = work / "pygomas_stats.txt"
    if stats.exists():
        for line in stats.read_text().splitlines():
            if line.startswith("Duration:"):
                h, m, sec = line.split("[", 1)[1].rstrip("]").split(":")
                match = int(h) * 3600 + int(m) * 60 + float(sec)
                break
    frames = (work / "game.replay").read_text().count("\nSEP\n") if (work / "game.replay").exists() else 0
    print(f"\n== {2 * per_team} troops, {opts.map}, match {match:.1f}s, work dir {work}")
    print(f"Viewer frames received: {frames} ({frames / match:.0f}/s)")
    mjson = json.loads((work / "manager.json").read_text())
    rates = sorted(mjson["active_hz"].values())
    silent = len(mjson["silent_troops"])
    print(f"Troops that never reported DATA (stuck): {silent}/{2 * per_team}")
    if rates:
        print(f"DATA Hz per troop while alive: min {rates[0]:.1f}  median {rates[len(rates) // 2]:.1f}"
              f"  max {rates[-1]:.1f}  (target 20)")
    tjson = json.loads((work / "troops.json").read_text())
    for name, data in (("manager", mjson), ("troops", tjson)):
        top = sorted(data["enqueued"].items(), key=lambda kv: -kv[1])[:6]
        print(f"Messages queued per behaviour ({name}): "
              + ", ".join(f"{k}={v}" for k, v in top))
    print("CPU seconds per process (and % of one core during the match):")
    for k, v in cpu.items():
        print(f"  {k:8} {v:7.1f} s  {100 * v / match:5.0f}%")
    if opts.no_profile:
        return
    m = pstats.Stats(str(work / "manager.prof"))
    t = pstats.Stats(str(work / "troops.prof"))
    data = calls(m, "pygomas/manager.py:look")
    print("Manager:")
    print(f"  DATA msgs processed  {data / match:8.0f} /s  (demand {20 * 2 * per_team}/s at 20 Hz)")
    print(f"  -> per troop         {data / match / (2 * per_team):8.1f} Hz (target 20)")
    print(f"  shots processed      {calls(m, 'pygomas/manager.py:shoot') / match:8.0f} /s")
    print(f"  render frames sent   {calls(m, 'pygomas/server.py:send_msg_to_render_engine', 'pygomas/server.py:send_frame') / match:8.0f} /s")
    print("Troops process:")
    steps = calls(t, "agentspeak/runtime.py:step")
    print(f"  BDI step() calls     {steps / match:8.0f} /s  ({steps / match / (2 * per_team):.0f} per troop)")
    print(f"  set_belief calls     {calls(t, 'spade_bdi/bdi_behaviour.py:set_belief') / match:8.0f} /s")
    print(f"  BDI events handled   {calls(t, 'agentspeak/runtime.py:call') / match:8.0f} /s")
    print(f"  shots sent           {calls(t, 'pygomas/agents/bditroop.py:_shoot') / match:8.0f} /s")
    print(f"  messages sent        {calls(t, 'spade/behaviour.py:send') / match:8.0f} /s")
    for name, st in (("manager", m), ("troops", t)):
        print(f"\nTop functions by own time ({name}):")
        st.sort_stats("tottime").print_stats(8)


if __name__ == "__main__":
    main()
