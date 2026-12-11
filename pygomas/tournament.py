"""Tournaments: every team against every other team, on every map, on both sides.

A tournament file (JSON) names the teams and the maps::

    {
      "teams": {
        "red":  [{"rank": "BDISoldier", "amount": 4, "asl": "red/soldier.asl"},
                 {"rank": "BDIMedic", "asl": "red/medic.asl"}],
        "blue": "blue/team.json"
      },
      "maps": ["map_01", "map_04"],
      "match_time": 180,
      "seed": 1,
      "rounds": 1,
      "rules": {"view_radius": 60},
      "output": "tournament"
    }

A team is a list of troops, as one side of a game file of ``pygomas run`` (``rank``,
``amount``, ``asl``), or the path of a JSON file with that list. Paths are relative to the
tournament file. Every match runs on its own embedded XMPP server (free ports), so several
can run at the same time (``--jobs``).

For each pair of teams, each map and each round there are two matches, so that both teams
play both sides (capture the flag is not symmetric). Round ``r`` uses the seed
``seed + r``: both matches of a pair, map and round use the same seed. A win gives 3 points,
a draw 1, a loss 0. Ties are broken by wins, then by enemy troops killed.

Each match leaves in ``output/<match>/`` its game file, logs, statistics, results (JSON)
and replay (``pygomas replay output/<match>/match.replay.gz``). The tournament writes
``output/results.json`` (every match) and ``output/ranking.json``.
"""

import itertools
import json
import os
import re
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.game.rules import Rules

POINTS_WIN = 3
POINTS_DRAW = 1
# Time for start-up and shut-down on top of the match time
EXTRA_TIME = 120


class TournamentError(ValueError):
    pass


@dataclass
class Match:
    number: int
    allied: str
    axis: str
    map_name: str
    seed: int | None
    round: int = 0

    @property
    def name(self):
        return "{:03d}_{}_{}_vs_{}".format(self.number, self.map_name, self.allied, self.axis)


@dataclass
class Tournament:
    teams: dict  # name -> list of troop definitions (absolute ASL paths)
    maps: list
    match_time: int = 180
    seed: int | None = None
    rounds: int = 1
    rules: dict = field(default_factory=dict)
    output: str = "tournament"
    map_path: str | None = None

    def matches(self):
        """Every match of the tournament, in the order they are played."""
        out = []
        for round_, map_name, (a, b) in itertools.product(
            range(self.rounds), self.maps, itertools.combinations(sorted(self.teams), 2)
        ):
            seed = None if self.seed is None else self.seed + round_
            for allied, axis in ((a, b), (b, a)):
                out.append(Match(len(out) + 1, allied, axis, map_name, seed, round_))
        return out


def _safe_name(name):
    # Team names become part of the troops' JIDs and of folder names
    return re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name) is not None


def load_tournament(path):
    """Read and check a tournament file. Raises TournamentError with what is wrong."""
    base = os.path.dirname(os.path.abspath(path))
    try:
        with open(path) as f:
            config = json.load(f)
    except (OSError, ValueError) as e:
        raise TournamentError("{}: {}".format(path, e)) from None
    if not isinstance(config, dict):
        raise TournamentError("{}: a tournament file is a JSON object".format(path))
    unknown = set(config) - {
        "teams", "maps", "match_time", "seed", "rounds", "rules", "output", "map_path",
    }  # fmt: skip
    if unknown:
        raise TournamentError("unknown keys: {}".format(", ".join(sorted(unknown))))

    teams = {}
    for name, troops in (config.get("teams") or {}).items():
        if not _safe_name(name):
            raise TournamentError("team name {!r}: use letters, digits, '_' or '-'".format(name))
        team_base = base
        if isinstance(troops, str):
            team_file = os.path.join(base, troops)
            team_base = os.path.dirname(team_file)
            try:
                with open(team_file) as f:
                    troops = json.load(f)
            except (OSError, ValueError) as e:
                raise TournamentError("team {}: {}".format(name, e)) from None
        teams[name] = _check_troops(name, troops, team_base)
    if len(teams) < 2:
        raise TournamentError("a tournament needs at least two teams")

    maps = config.get("maps") or ["map_01"]
    if not isinstance(maps, list) or not all(isinstance(m, str) for m in maps):
        raise TournamentError("maps: a list of map names")
    rules = config.get("rules") or {}
    try:
        Rules.from_dict(rules)
    except (TypeError, ValueError) as e:
        raise TournamentError("rules: {}".format(e)) from None
    if "match_time" in rules:
        raise TournamentError("rules: give the match time with \"match_time\" at the top level")
    map_path = config.get("map_path")
    try:
        return Tournament(
            teams=teams,
            maps=maps,
            match_time=int(config.get("match_time", 180)),
            seed=None if config.get("seed") is None else int(config["seed"]),
            rounds=max(1, int(config.get("rounds", 1))),
            rules=rules,
            output=os.path.join(base, config.get("output", "tournament")),
            map_path=None if map_path is None else os.path.join(base, map_path),
        )
    except (TypeError, ValueError) as e:
        raise TournamentError(str(e)) from None


def _check_troops(team, troops, base):
    if not isinstance(troops, list) or not troops:
        raise TournamentError("team {}: a list of troops".format(team))
    checked = []
    for troop in troops:
        if not isinstance(troop, dict) or "rank" not in troop:
            raise TournamentError("team {}: every troop needs a \"rank\"".format(team))
        troop = dict(troop)
        if "asl" in troop:
            troop["asl"] = os.path.join(base, troop["asl"])
            if not os.path.isfile(troop["asl"]):
                raise TournamentError("team {}: {} does not exist".format(team, troop["asl"]))
        checked.append(troop)
    return checked


# ---------------------------------------------------------------------- one match


def game_file(tournament, match):
    """The game file of ``pygomas run`` for a match (troop names: <team>_<side>_<n>)."""

    def side(team, side_name):
        troops = []
        for i, troop in enumerate(tournament.teams[team]):
            t = dict(troop)
            t["name"] = "{}_{}_{}".format(team, side_name, i)
            t.setdefault("password", "secret")
            troops.append(t)
        return troops

    return {
        "host": "localhost",
        "allied": side(match.allied, "allied"),
        "axis": side(match.axis, "axis"),
        "seed": match.seed,
    }


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _port_open(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _free_xmpp_port():
    """A free client port whose server-to-server port (+47) is free too."""
    for _ in range(50):
        port = _free_port()
        if port + 47 < 65536 and not _port_open(port + 47):
            return port
    raise RuntimeError("no free port for the XMPP server")


def _pygomas(args, cwd, log):
    return subprocess.Popen(
        [sys.executable, "-m", "pygomas.cli", *args],
        cwd=cwd,
        stdout=open(os.path.join(cwd, log), "w"),
        stderr=subprocess.STDOUT,
    )


def run_match(tournament, match):
    """Play a match (manager and troops as processes). Returns its row for results.json."""
    folder = os.path.join(tournament.output, match.name)
    os.makedirs(folder, exist_ok=True)
    game = game_file(tournament, match)
    troops = sum(int(t.get("amount", 1)) for s in ("allied", "axis") for t in game[s])
    with open(os.path.join(folder, "game.json"), "w") as f:
        json.dump(game, f, indent=1)
    with open(os.path.join(folder, "rules.json"), "w") as f:
        json.dump(tournament.rules, f)
    row = {
        "match": match.name,
        "round": match.round,
        "map": match.map_name,
        "allied": match.allied,
        "axis": match.axis,
        "seed": match.seed,
        "winner": None,
        "reason": None,
        "error": None,
    }
    xmpp = _free_xmpp_port()
    args = [
        "manager", "--embedded-xmpp-server", "--xmpp-port", str(xmpp), "-np", str(troops),
        "-m", match.map_name, "-t", str(tournament.match_time), "--port", str(_free_port()),
        "--no-web", "--rules", "rules.json", "--results", "results.json",
        "--replay", "match.replay.gz", "--stats-file", "stats.txt",
    ]  # fmt: skip
    run_args = ["run", "-g", "game.json", "--xmpp-port", str(xmpp)]
    if match.seed is not None:
        args += ["--seed", str(match.seed)]
    if tournament.map_path:
        args += ["--map-path", tournament.map_path]
        run_args += ["--map-path", tournament.map_path]
    manager = _pygomas(args, folder, "manager.log")
    troops_proc = None
    try:
        deadline = time.monotonic() + 30
        while not _port_open(xmpp):
            if manager.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("the manager did not start (see manager.log)")
            time.sleep(0.2)
        troops_proc = _pygomas(run_args, folder, "run.log")
        timeout = tournament.match_time + EXTRA_TIME
        code = manager.wait(timeout=timeout)
        if code != 0:
            raise RuntimeError("the manager failed with exit code {}".format(code))
        troops_proc.wait(timeout=30)
        with open(os.path.join(folder, "results.json")) as f:
            results = json.load(f)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
        row["error"] = str(e)
        return row
    finally:
        for proc in (troops_proc, manager):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
    row["winner"] = {TEAM_ALLIED: match.allied, TEAM_AXIS: match.axis}.get(results["winner"])
    row["reason"] = results["reason"]
    row["time"] = results["time"]
    teams = results["teams"]
    row["killed"] = {
        match.allied: teams["AXIS"]["troops"] - teams["AXIS"]["alive"],
        match.axis: teams["ALLIED"]["troops"] - teams["ALLIED"]["alive"],
    }
    return row


# ---------------------------------------------------------------------- ranking


def ranking(team_names, rows):
    """Standings from the rows of the played matches, best first."""
    table = {
        name: {"team": name, "played": 0, "won": 0, "drawn": 0, "lost": 0, "errors": 0,
               "points": 0, "killed": 0, "won_allied": 0, "won_axis": 0}  # fmt: skip
        for name in team_names
    }
    for row in rows:
        pair = (row["allied"], row["axis"])
        if row.get("error"):
            for name in pair:
                table[name]["errors"] += 1
            continue
        for name in pair:
            entry = table[name]
            entry["played"] += 1
            entry["killed"] += row.get("killed", {}).get(name, 0)
            if row["winner"] is None:
                entry["drawn"] += 1
                entry["points"] += POINTS_DRAW
            elif row["winner"] == name:
                entry["won"] += 1
                entry["points"] += POINTS_WIN
                entry["won_allied" if name == row["allied"] else "won_axis"] += 1
            else:
                entry["lost"] += 1
    return sorted(table.values(), key=lambda e: (-e["points"], -e["won"], -e["killed"], e["team"]))


def format_ranking(standings):
    lines = [
        "| # | team | points | played | won (allied/axis) | drawn | lost | killed | errors |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for i, e in enumerate(standings, 1):
        lines.append(
            "| {} | {team} | {points} | {played} | {won} ({won_allied}/{won_axis}) | {drawn} "
            "| {lost} | {killed} | {errors} |".format(i, **e)
        )
    return "\n".join(lines)


def run_tournament(tournament, jobs=1, on_result=None):
    """Play every match. Returns (rows, standings) and writes results.json/ranking.json."""
    os.makedirs(tournament.output, exist_ok=True)
    matches = tournament.matches()
    rows = []

    def play(match):
        row = run_match(tournament, match)
        if on_result is not None:
            on_result(match, row, len(matches))
        return row

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        rows = list(pool.map(play, matches))
    standings = ranking(tournament.teams, rows)
    with open(os.path.join(tournament.output, "results.json"), "w") as f:
        json.dump(rows, f, indent=1)
    with open(os.path.join(tournament.output, "ranking.json"), "w") as f:
        json.dump(standings, f, indent=1)
    return rows, standings
