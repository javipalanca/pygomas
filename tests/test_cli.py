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
