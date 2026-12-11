"""Benchmark full pygomas games: CPU of each process, manager tick cost and game pace.

Runs, for each number of troops, a real game (embedded XMPP server on free ports, manager,
troops) and prints one row per game:

    uv run python benchmarks/bench_game.py --troops 10 30 60 --time 30

Half of the troops play in each team (about 2/3 soldiers, the rest medics and field ops).
CPU is user + system time of each process over its whole life (start-up included); "CPU %"
divides it by the wall time of that process (100 % = one core).
"""

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time


# TEMPORARY (same as tests/test_integration.py): pyjabber 0.5.2 prints tracebacks of its
# stream timers at exit. Remove once the fixed pyjabber is released and required.
_PYJABBER_EXIT_NOISE = re.compile(
    r"Exception ignored (?:in|while calling deallocator):? <function StreamAlivenessMonitor"
    r"\.__del__ at 0x[0-9a-f]+>:?\nTraceback \(most recent call last\):\n(?:  .*\n)*?"
    r"RuntimeError: Event loop is closed\n"
)


def has_errors(log):
    return "Traceback" in _PYJABBER_EXIT_NOISE.sub("", log)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_open(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def team(n, suffix):
    support = max(1, n // 6)
    soldiers = max(1, n - 2 * support)
    return [
        {"rank": "BDISoldier", "name": f"soldier_{suffix}", "password": "x", "amount": soldiers},
        {"rank": "BDIMedic", "name": f"medic_{suffix}", "password": "x", "amount": support},
        {"rank": "BDIFieldOp", "name": f"fieldop_{suffix}", "password": "x", "amount": support},
    ]


def wait4(proc, timeout):
    """Wait for a child and return (exit code, cpu seconds, wall seconds)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
        if pid:
            wall = time.monotonic() - proc.started
            return os.waitstatus_to_exitcode(status), usage.ru_utime + usage.ru_stime, wall
        time.sleep(0.1)
    proc.kill()
    raise TimeoutError(f"{proc.args[3]} did not end")


def start(args, cwd, log):
    proc = subprocess.Popen(
        [sys.executable, "-m", "pygomas.cli", *args],
        cwd=cwd,
        stdout=open(os.path.join(cwd, log), "w"),
        stderr=subprocess.STDOUT,
    )
    proc.started = time.monotonic()
    return proc


def game(n, match_time, map_name, keep):
    workdir = tempfile.mkdtemp(prefix=f"pygomas-bench-{n}-")
    per_team = n // 2
    config = {"axis": team(per_team, "axis"), "allied": team(n - per_team, "allied")}
    total = sum(t["amount"] for side in config.values() for t in side)
    with open(os.path.join(workdir, "game.json"), "w") as f:
        json.dump(config, f)

    xmpp = free_port()
    manager = start(
        [
            "manager", "--embedded-xmpp-server", "-np", str(total), "-m", map_name,
            "-t", str(match_time), "--port", str(free_port()), "--xmpp-port", str(xmpp),
            "--stats-file", "stats.txt", "-v", "--no-web",
        ] + (["--replay", "match.replay.gz"] if keep else []),
        workdir,
        "manager.log",
    )  # fmt: skip
    deadline = time.monotonic() + 30
    while not port_open(xmpp):
        if time.monotonic() > deadline:
            raise TimeoutError("the XMPP server did not start")
        time.sleep(0.1)
    run = start(["run", "-g", "game.json", "--xmpp-port", str(xmpp), "-v"], workdir, "run.log")

    run_code, run_cpu, run_wall = wait4(run, match_time + 180)
    manager_code, manager_cpu, manager_wall = wait4(manager, 60)

    manager_log = open(os.path.join(workdir, "manager.log")).read()
    run_log = open(os.path.join(workdir, "run.log")).read()
    load = re.search(
        r"Manager load: (\d+) ticks \(([\d.]+) game s in ([\d.]+) s\), ([\d.]+) ms per tick "
        r"\(max ([\d.]+) ms\), (\d+) perceptions \((\d+)/s\)",
        manager_log,
    )
    winner = re.search(r"GAME FINISHED: winner (\S+) \(([^)]*)\)", manager_log)
    stats_path = os.path.join(workdir, "stats.txt")
    stats = open(stats_path).read() if os.path.exists(stats_path) else ""
    shots = sum(int(v) for v in re.findall(r"\* TOTAL:\s+(\d+)", stats))
    alive = sum(int(v) for v in re.findall(r"\* Alive:\s+(\d+)", stats))
    row = {
        "troops": total,
        "ok": run_code == 0 and manager_code == 0 and not has_errors(manager_log + run_log),
        "winner": "{} ({})".format(*winner.groups()) if winner else "?",
        "game_s": float(load.group(2)) if load else 0.0,
        "wall_s": float(load.group(3)) if load else 0.0,
        "manager_cpu_pct": 100 * manager_cpu / manager_wall,
        "run_cpu_pct": 100 * run_cpu / run_wall,
        "tick_ms": float(load.group(4)) if load else 0.0,
        "tick_max_ms": float(load.group(5)) if load else 0.0,
        "perceptions_per_s": int(load.group(7)) if load else 0,
        "shots": shots,
        "dead": total - alive if stats else 0,
        "workdir": workdir,
    }
    if not keep and row["ok"]:
        for name in os.listdir(workdir):
            os.remove(os.path.join(workdir, name))
        os.rmdir(workdir)
        row["workdir"] = "-"
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--troops", type=int, nargs="+", default=[10, 30, 60])
    parser.add_argument("--time", type=int, default=30, help="match time in seconds")
    parser.add_argument("--map", default="map_01")
    parser.add_argument("--keep", action="store_true", help="keep the logs (and a replay) of every game")
    parser.add_argument("--json", help="also write the rows to this JSON file")
    args = parser.parse_args()

    header = (
        "| troops | ok | winner | game s / wall s | manager CPU % | troops CPU % "
        "| tick ms avg / max | perceptions/s | shots | dead |"
    )
    print(header)
    print("|" + "---|" * (header.count("|") - 1))
    rows = []
    for n in args.troops:
        row = game(n, args.time, args.map, args.keep)
        rows.append(row)
        print(
            "| {troops} | {ok} | {winner} | {game_s:.1f} / {wall_s:.1f} | {manager_cpu_pct:.0f} "
            "| {run_cpu_pct:.0f} | {tick_ms:.2f} / {tick_max_ms:.1f} | {perceptions_per_s} "
            "| {shots} | {dead} |".format(**row),
            flush=True,
        )
        if not row["ok"]:
            print(f"  logs in {row['workdir']}", flush=True)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(rows, f, indent=2)


if __name__ == "__main__":
    main()
