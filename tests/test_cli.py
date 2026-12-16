import json

from click.testing import CliRunner

from pygomas import cli


def test_help_lists_commands():
    result = CliRunner().invoke(cli.cli, ["--help"])
    assert result.exit_code == 0
    for command in ("manager", "run", "render", "dump", "replay"):
        assert command in result.output


def test_help_run_prints_valid_sample_config():
    result = CliRunner().invoke(cli.cli, ["help", "run"])
    assert result.exit_code == 0
    sample = json.loads(result.output[result.output.index("{") :])
    assert sample["host"] == "localhost"
    assert {"axis", "allied"} <= sample.keys()


def test_embedded_server_rejects_foreign_domain():
    result = CliRunner().invoke(
        cli.cli,
        ["manager", "-np", "2", "--embedded-xmpp-server", "-j", "cmanager@example.org"],
    )
    assert result.exit_code != 0
    assert "only serves '@localhost'" in result.output


def test_load_class_builtin_and_custom():
    from pygomas.agents.bdisoldier import BDISoldier
    from pygomas.agents.bdimedic import BDIMedic

    assert cli.load_class("BDISoldier") is BDISoldier
    assert cli.load_class("pygomas.agents.bdimedic.BDIMedic") is BDIMedic


def run_with_asl(tmp_path, monkeypatch, asl_text=None):
    game = {"allied": [{"rank": "BDISoldier", "name": "s", "password": "x", "asl": "t.asl"}]}
    (tmp_path / "g.json").write_text(json.dumps(game))
    if asl_text is not None:
        (tmp_path / "t.asl").write_text(asl_text)
    monkeypatch.chdir(tmp_path)  # the ASL path of the game file is relative
    return CliRunner().invoke(cli.cli, ["run", "-g", "g.json"])


def test_run_reports_a_missing_asl_before_connecting(tmp_path, monkeypatch):
    result = run_with_asl(tmp_path, monkeypatch)
    assert result.exit_code == 1
    assert "t.asl of s_0@localhost does not exist" in result.output


def test_run_reports_asl_errors_with_their_line(tmp_path, monkeypatch):
    result = run_with_asl(tmp_path, monkeypatch, "+flag(F) <- .goto(F\n")
    assert result.exit_code == 1
    assert "t.asl of s_0@localhost has errors" in result.output
    assert "line 1" in result.output


def free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_wait_for_server():
    import socket

    port = free_port()
    assert cli.wait_for_server("127.0.0.1", port, 0.6) is False
    with socket.socket() as server:
        server.bind(("127.0.0.1", port))
        server.listen()
        assert cli.wait_for_server("127.0.0.1", port, 5) is True


def test_wait_for_server_when_refusing_takes_long(monkeypatch, capsys):
    """On Windows a refused connection takes seconds: the wait is kept and the user told."""
    import socket
    import time

    def slow_refusal(address, timeout=None):
        time.sleep(timeout)
        raise ConnectionRefusedError()

    monkeypatch.setattr(socket, "create_connection", slow_refusal)
    start = time.monotonic()
    assert cli.wait_for_server("127.0.0.1", 1, 0.5) is False
    assert time.monotonic() - start < 1.0
    assert "Waiting for the XMPP server" in capsys.readouterr().out


def test_run_without_a_server_says_what_to_do(tmp_path, monkeypatch):
    game = {"allied": [{"rank": "BDISoldier", "name": "s", "password": "x", "amount": 2}]}
    (tmp_path / "g.json").write_text(json.dumps(game))
    monkeypatch.chdir(tmp_path)
    args = ["run", "-g", "g.json", "--xmpp-port", str(free_port()), "--wait", "0.5"]
    result = CliRunner().invoke(cli.cli, args)
    assert result.exit_code == 1
    assert "Waiting for the XMPP server" in result.output
    assert "Start the manager first" in result.output
    assert "-np 2" in result.output


def test_split_game_keeps_every_troop_once_with_its_name():
    config = {
        "host": "localhost",
        "axis": [{"rank": "BDISoldier", "name": "s_ax", "password": "x", "amount": 70},
                 {"rank": "BDIMedic", "name": "m_ax", "password": "x", "amount": 15}],
        "allied": [{"rank": "BDISoldier", "name": "s_al", "password": "x", "amount": 70},
                   {"rank": "BDIFieldOp", "password": "x", "amount": 45}],
    }  # fmt: skip

    def names(cfg):
        out = []
        for team in ("axis", "allied"):
            for e in cfg[team]:
                first = e.get("first", 0)
                out += [(team, e["rank"], f"{e['name']}_{i}") for i in range(first, first + e.get("amount", 1))]
        return out

    parts = cli.split_game(config, 3)
    assert len(parts) == 3
    sizes = [len(names(p)) for p in parts]
    assert sizes == [67, 67, 66]
    everyone = [n for p in parts for n in names(p)]
    assert len(everyone) == len(set(everyone)) == 200
    fieldops = {n for team, rank, n in everyone if rank == "BDIFieldOp"}
    assert len({n.rsplit("_", 1)[0] for n in fieldops}) == 1  # one random name for the entry
    assert {n for _, _, n in everyone if n.startswith("s_ax")} == {f"s_ax_{i}" for i in range(70)}
    assert all(p["host"] == "localhost" for p in parts)
    assert len(cli.split_game(config, 500)) == 200  # no empty processes
