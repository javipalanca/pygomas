"""Seeds, rules files, results files and tournaments (without playing real matches)."""

import json
from pathlib import Path

import click
import pytest

from pygomas.agents.bdisoldier import BDISoldier
from pygomas.cli import load_rules
from pygomas.config import CLASS_SOLDIER, TEAM_ALLIED, TEAM_AXIS
from pygomas.game.results import match_results
from pygomas.tournament import (
    Match,
    TournamentError,
    format_ranking,
    game_file,
    load_tournament,
    ranking,
)

from tests.test_world import place, started


# ---------------------------------------------------------------- seeds


ASL = str(Path(__file__).parent.parent / "pygomas" / "ASL" / "bdisoldier.asl")


def troop(name, seed):
    return BDISoldier(jid=f"{name}@localhost", passwd="x", asl=ASL, seed=seed)


def test_troops_with_a_seed_repeat_their_random_numbers():
    a1, a2, b = troop("a", 5), troop("a", 5), troop("b", 5)
    seq = [a1.rng.random() for _ in range(5)]
    assert seq == [a2.rng.random() for _ in range(5)]
    assert seq != [b.rng.random() for _ in range(5)]  # each troop has its own sequence
    assert seq != [troop("a", 6).rng.random() for _ in range(5)]


def test_world_with_a_seed_repeats_the_match():
    def play():
        w = started(seed=11, miss_probability=0.5)
        place(w, "a@localhost", 100, 100)
        place(w, "x@localhost", 120, 100, heading=(-1, 0))
        hits = []
        for _ in range(40):
            w.shoot("a@localhost", 1, 120, 0, 100)
            hits.append(w.troops["x@localhost"].health)
            w.step()
        return hits

    assert play() == play()


# ---------------------------------------------------------------- rules file


def test_load_rules(tmp_path):
    assert load_rules(None) is None
    f = tmp_path / "rules.json"
    f.write_text(json.dumps({"speed": 2.5, "damage": {"1": 4}}))
    rules = load_rules(str(f))
    assert rules.speed == 2.5 and rules.damage_of(CLASS_SOLDIER) == 4
    for bad in ({"sped": 1}, {"match_time": 10}, [1, 2], {"tick_rate": 0}):
        f.write_text(json.dumps(bad))
        with pytest.raises(click.ClickException):
            load_rules(str(f))


# ---------------------------------------------------------------- results


def test_match_results():
    w = started(seed=3)
    place(w, "a@localhost", 100, 100)
    place(w, "x@localhost", 120, 100, heading=(-1, 0))
    w.shoot("a@localhost", 5, 120, 0, 100)
    w.kill(w.troops["x@localhost"])
    w.step()
    w.finish(TEAM_ALLIED, "test")
    r = match_results(w, "map_arena")
    json.dumps(r)  # JSON-ready
    assert r["format"] == "pygomas-results" and r["map"] == "map_arena" and r["seed"] == 3
    assert (r["winner"], r["winner_name"], r["reason"]) == (TEAM_ALLIED, "ALLIED", "test")
    assert r["teams"]["ALLIED"]["shots"] == 1 and r["teams"]["ALLIED"]["enemy_hits"] == 1
    assert r["teams"]["AXIS"]["alive"] == 0 and r["teams"]["ALLIED"]["alive"] == 1
    assert {t["name"]: t["alive"] for t in r["troops"]} == {"a": True, "x": False}


def test_results_of_an_unfinished_match():
    r = match_results(started(), "map_arena")
    assert r["winner"] is None and r["reason"] == "unfinished"


# ---------------------------------------------------------------- tournaments


def write(path, obj):
    path.write_text(json.dumps(obj))
    return str(path)


@pytest.fixture
def tournament_file(tmp_path):
    (tmp_path / "blue").mkdir()
    (tmp_path / "blue" / "soldier.asl").write_text("+flag(F) <- .goto(F).\n")
    write(tmp_path / "blue" / "team.json", [{"rank": "BDISoldier", "amount": 2, "asl": "soldier.asl"}])
    return write(
        tmp_path / "tournament.json",
        {
            "teams": {
                "red": [{"rank": "BDISoldier", "amount": 2}, {"rank": "BDIMedic"}],
                "blue": "blue/team.json",
                "green": [{"rank": "BDIFieldOp"}],
            },
            "maps": ["map_01", "map_04"],
            "match_time": 60,
            "seed": 10,
            "rounds": 2,
            "rules": {"speed": 2.0},
        },
    )


def test_load_tournament(tmp_path, tournament_file):
    t = load_tournament(tournament_file)
    assert set(t.teams) == {"red", "blue", "green"}
    # ASL paths are relative to the file that names them
    assert t.teams["blue"][0]["asl"] == str(tmp_path / "blue" / "soldier.asl")
    assert t.output == str(tmp_path / "tournament")
    assert (t.match_time, t.seed, t.rounds, t.rules) == (60, 10, 2, {"speed": 2.0})


def test_every_pair_plays_both_sides_on_every_map(tournament_file):
    t = load_tournament(tournament_file)
    matches = t.matches()
    assert len(matches) == 3 * 2 * 2 * 2  # pairs x maps x rounds x sides
    assert len({m.name for m in matches}) == len(matches)
    games = {(m.allied, m.axis, m.map_name, m.round) for m in matches}
    for m in matches:
        assert (m.axis, m.allied, m.map_name, m.round) in games
        assert m.seed == 10 + m.round
        assert m.allied != m.axis


def test_game_file(tournament_file):
    t = load_tournament(tournament_file)
    game = game_file(t, Match(1, "red", "blue", "map_01", 10))
    assert game["seed"] == 10 and game["host"] == "localhost"
    assert [x["name"] for x in game["allied"]] == ["red_allied_0", "red_allied_1"]
    assert [x["name"] for x in game["axis"]] == ["blue_axis_0"]
    assert game["axis"][0]["asl"].endswith("soldier.asl")
    assert all(x["password"] for x in game["allied"] + game["axis"])


@pytest.mark.parametrize(
    "change, message",
    [
        ({"teams": {"red": [{"rank": "BDISoldier"}]}}, "two teams"),
        ({"teams": {"red": [{"rank": "BDISoldier"}], "a b": [{"rank": "BDIMedic"}]}}, "team name"),
        ({"teams": {"red": [{"rank": "BDISoldier"}], "blue": [{"amount": 2}]}}, "rank"),
        ({"teams": {"red": [{"rank": "BDISoldier"}], "blue": [{"rank": "X", "asl": "no.asl"}]}},
         "does not exist"),  # fmt: skip
        ({"rules": {"sped": 2}}, "unknown rules"),
        ({"rules": {"match_time": 2}}, "match time"),
        ({"maps": "map_01"}, "maps"),
        ({"colour": "red"}, "unknown keys"),
    ],
)
def test_bad_tournament_files(tmp_path, change, message):
    config = {"teams": {"red": [{"rank": "BDISoldier"}], "blue": [{"rank": "BDIMedic"}]}}
    config.update(change)
    with pytest.raises(TournamentError, match=message):
        load_tournament(write(tmp_path / "t.json", config))


def row(allied, axis, winner, killed=None, error=None):
    return {"allied": allied, "axis": axis, "winner": winner, "killed": killed or {},
            "error": error}  # fmt: skip


def test_ranking():
    rows = [
        row("red", "blue", "red", {"red": 3, "blue": 1}),
        row("blue", "red", "red", {"red": 2}),
        row("red", "green", None),
        row("green", "red", "green"),
        row("blue", "green", "blue", {"blue": 5}),
        row("green", "blue", None, error="the manager did not start"),
    ]
    standings = ranking(["red", "blue", "green"], rows)
    assert [e["team"] for e in standings] == ["red", "green", "blue"]
    red, green, blue = standings
    assert (red["points"], red["won"], red["drawn"], red["lost"], red["played"]) == (7, 2, 1, 1, 4)
    assert (red["won_allied"], red["won_axis"], red["killed"]) == (1, 1, 5)
    assert (green["points"], green["errors"], green["played"]) == (4, 1, 3)
    assert (blue["points"], blue["killed"]) == (3, 6)
    table = format_ranking(standings)
    assert table.splitlines()[2].startswith("| 1 | red | 7 |")


def test_ties_are_broken_by_wins_then_kills():
    rows = [
        row("a", "b", None, {"a": 1, "b": 4}),
        row("b", "a", None, {"a": 0, "b": 0}),
    ]
    assert [e["team"] for e in ranking(["a", "b"], rows)] == ["b", "a"]


def test_world_teams_are_named():
    w = started()
    assert {t.team for t in w.troops.values()} == {TEAM_ALLIED, TEAM_AXIS}
