"""The commands of the CLI, without starting SPADE, renders or browsers."""

import asyncio
import json

import click
import pytest
from click.testing import CliRunner

from pygomas import cli
from pygomas.game.replay import ReplayWriter, header

from .test_world import started


def invoke(*args):
    return CliRunner().invoke(cli.cli, [str(a) for a in args])


@pytest.fixture
def spade_runs(monkeypatch):
    """Record what would run under SPADE instead of running it."""
    calls = []

    def run_spade(main, **kwargs):
        calls.append(kwargs)
        main.close()

    monkeypatch.setattr(cli, "run_spade", run_spade)
    return calls


def test_manager_builds_the_match(spade_runs, tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"speed": 2.0}))
    result = invoke(
        "manager", "--embedded-xmpp-server", "--xmpp-port", 6000, "-np", 4, "-m", "map_arena",
        "--rules", rules, "--seed", 3, "--no-web",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert spade_runs == [
        {
            "embedded_xmpp_server": True,
            "xmpp_server_options": {"client_port": 6000, "server_port": 6047},
        }
    ]
    result = invoke("manager", "-np", 2, "-m", "map_arena")  # with the web viewer
    assert result.exit_code == 0, result.output
    assert spade_runs[-1] == {"embedded_xmpp_server": False, "xmpp_server_options": None}


def game(tmp_path, **config):
    path = tmp_path / "g.json"
    config.setdefault("allied", [{"rank": "BDISoldier", "password": "x", "amount": 2}])
    path.write_text(json.dumps(config))
    return path


def test_run_creates_the_troops(spade_runs, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "wait_for_server", lambda host, port, wait: True)
    path = game(tmp_path, axis=[{"rank": "BDIMedic", "password": "x", "name": "m"}], seed=4)
    result = invoke("run", "-g", path)
    assert result.exit_code == 0, result.output
    assert spade_runs == [{}]


def test_run_needs_a_json_file(tmp_path):
    path = tmp_path / "g.json"
    path.write_text("{")
    assert "must be a valid JSON file" in invoke("run", "-g", path).output


def test_run_in_several_processes(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(cli, "wait_for_server", lambda host, port, wait: True)
    monkeypatch.setattr(cli, "run_in_processes", lambda *args: got.append(args) or 0)
    result = invoke("run", "-g", game(tmp_path), "--processes", 2, "--seed", 1)
    assert result.exit_code == 0 and got[0][1] == 2
    monkeypatch.setattr(cli, "wait_for_server", lambda host, port, wait: False)
    result = invoke("run", "-g", game(tmp_path), "--processes", 2, "--wait", 0)
    assert result.exit_code == 1 and "Start the manager first" in result.output


class FakeChild:
    codes = []

    def __init__(self, args):
        self.args = args
        FakeChild.codes.append(args)

    def wait(self):
        return 0 if "part0.json" in self.args[5] else 2


def test_processes_run_their_part_of_the_game(monkeypatch, tmp_path):
    import subprocess

    FakeChild.codes = []
    monkeypatch.setattr(subprocess, "Popen", FakeChild)
    config = json.loads(game(tmp_path).read_text())
    config.update(axis=[], host="localhost")
    assert cli.run_in_processes(config, 2, str(tmp_path), 5222, 2, 7) == 2
    args = FakeChild.codes[0]
    assert "--map-path" in args and "--seed" in args and "-vv" in args


def test_troops_without_an_asl(tmp_path):
    with pytest.raises(click.Abort):
        cli.create_troops(
            {"rank": "pygomas.agents.bdisoldier.BDISoldier", "password": "x"},
            "localhost", "m@localhost", "s@localhost", None, team=100,
        )  # fmt: skip
    troops = cli.create_troops({"rank": "BDISoldier", "password": "x"}, "localhost",
                               "m@localhost", "s@localhost", None, team=100)  # fmt: skip
    assert len(troops) == 1 and len(troops[0].jid.local) == 12  # a random name + "_0"


class FakeRender:
    made = []

    def __init__(self, **kwargs):
        FakeRender.made.append(kwargs)

    def main(self):
        pass


def test_renders(monkeypatch, tmp_path):
    FakeRender.made = []
    log = tmp_path / "x.log"
    log.write_text("")
    monkeypatch.setattr(cli.renderlite, "Render", FakeRender)
    assert invoke("render", "--text").exit_code == 0
    assert invoke("dump", "--log", "x.log").exit_code == 0
    assert invoke("replay", "--log", log).exit_code == 0
    assert [m.get("text", m.get("dump")) for m in FakeRender.made] == [True, True, False]


def test_replay_needs_a_file():
    assert "Give a replay FILE" in invoke("replay").output


def test_replay_of_a_file(tmp_path, monkeypatch):
    path = tmp_path / "r.replay.gz"
    writer = ReplayWriter(str(path), header(started(), "map_arena"))
    writer.write_frame({"t": 0})
    writer.close()

    async def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "serve_replay", interrupted)
    result = invoke("replay", path)
    assert result.exit_code == 0 and "1 frames, unfinished" in result.output
    (tmp_path / "bad.gz").write_text("nothing")
    assert invoke("replay", tmp_path / "bad.gz").exit_code == 1


async def test_serve_replay(tmp_path, monkeypatch):
    path = tmp_path / "r.replay.gz"
    ReplayWriter(str(path), header(started(), "map_arena")).close()
    task = asyncio.ensure_future(cli.serve_replay(str(path), "127.0.0.1", 0))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    class Busy:
        url = ""

        async def start(self):
            raise OSError("address in use")

    monkeypatch.setattr(cli.WebViewer, "from_replay", lambda *args, **kw: Busy())
    with pytest.raises(click.ClickException, match="address in use"):
        await cli.serve_replay(str(path), "127.0.0.1", 0)


def tournament(tmp_path):
    path = tmp_path / "t.json"
    path.write_text(json.dumps({
        "teams": {"red": [{"rank": "BDISoldier"}], "blue": [{"rank": "BDIMedic"}]},
        "maps": ["map_arena"],
    }))  # fmt: skip
    return path


def test_tournament_command(tmp_path, monkeypatch):
    from pygomas import tournament as tour

    path = tournament(tmp_path)
    result = invoke("tournament", "-c", path, "--dry-run")
    assert result.exit_code == 0 and "2 matches" in result.output

    def play(config, jobs, on_result):
        rows = []
        for i, match in enumerate(config.matches()):
            row = {"match": match.name, "allied": match.allied, "axis": match.axis,
                   "winner": [match.allied, None][i], "reason": "flag", "error": None}  # fmt: skip
            on_result(match, row, 2)
            rows.append(row)
        rows[-1]["error"] = "it broke"
        on_result(match, rows[-1], 2)
        return rows, tour.ranking(config.teams, rows)

    monkeypatch.setattr(tour, "run_tournament", play)
    result = invoke("tournament", "-c", path)
    assert result.exit_code == 1
    assert "wins (flag)" in result.output and "draw (flag)" in result.output
    assert "error: it broke" in result.output
    path.write_text("[]")
    assert invoke("tournament", "-c", path).exit_code == 1


def test_help_of_commands():
    assert "I don't know" in invoke("help", "fly").output
    assert "every team" in invoke("help", "tournament").output.lower()
    assert "Usage" in invoke("help", "manager").output


def test_load_rules_errors(tmp_path):
    assert cli.load_rules(None) is None
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"match_time": 3}))
    with pytest.raises(click.ClickException, match="match time"):
        cli.load_rules(str(path))


def test_spade_that_cannot_connect(monkeypatch):
    def fail(main, **kwargs):
        main.close()
        raise cli.ConnectionFailure("no server")

    monkeypatch.setattr(cli.spade, "run", fail)

    async def nothing():
        pass

    with pytest.raises(click.ClickException, match="no server"):
        cli.run_spade(nothing())


class FakeTroop:
    def __init__(self, error=None):
        self.error = error
        self.stopped = False

    async def start(self, timeout=None):  # noqa: ASYNC109 (SPADE's signature)
        if self.error:
            raise self.error

    def is_alive(self):
        return self.error is None

    async def stop(self):
        self.stopped = True


async def test_run_agents(monkeypatch):
    waited = []

    async def wait_until_finished(troops):
        waited.append(troops)

    monkeypatch.setattr(cli.spade, "wait_until_finished", wait_until_finished)
    ok = [FakeTroop(), FakeTroop()]
    await cli.run_agents(ok)
    assert waited == [ok]
    broken = [FakeTroop(), FakeTroop(RuntimeError("no"))]
    with pytest.raises(RuntimeError):
        await cli.run_agents(broken)
    assert broken[0].stopped and not broken[1].stopped


@pytest.mark.parametrize("verbose", [0, 1, 3, 4])
def test_verbosity(verbose):
    cli.set_verbosity(verbose)
    cli.set_verbosity(0)
