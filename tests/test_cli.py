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
