"""End-to-end game: embedded XMPP server + manager + troops + render dump, as real processes.

Run with:  uv run pytest -m integration
Needs free local ports 5222, 5269 (XMPP), 9090 (XMPP admin) and 8001 (render server).
"""

import json
import socket
import subprocess
import sys
import time

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.timeout(240)]

MATCH_TIME = 20


def pygomas(*args, cwd, log):
    return subprocess.Popen(
        [sys.executable, "-m", "pygomas.cli", *args],
        cwd=cwd,
        stdout=log,
        stderr=subprocess.STDOUT,
    )


def wait_for_port(port, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(f"port {port} never opened")


def test_full_game(tmp_path):
    team = [
        {"rank": "BDISoldier", "name": "soldier", "password": "secret", "amount": 2},
        {"rank": "BDIMedic", "name": "medic", "password": "secret"},
        {"rank": "BDIFieldOp", "name": "fieldop", "password": "secret"},
    ]
    game = {
        "axis": [dict(t, name=f"{t['name']}_axis") for t in team],
        "allied": [dict(t, name=f"{t['name']}_allied") for t in team],
    }
    (tmp_path / "game.json").write_text(json.dumps(game))
    logs = {name: open(tmp_path / f"{name}.log", "w+") for name in ("manager", "dump", "run")}

    manager = pygomas(
        "manager", "--embedded-xmpp-server", "-np", "8", "-m", "map_arena",
        "-t", str(MATCH_TIME), "-v",
        cwd=tmp_path, log=logs["manager"],
    )  # fmt: skip
    try:
        wait_for_port(5222)
        wait_for_port(8001)
        dump = pygomas("dump", "--log", str(tmp_path / "game.replay"), cwd=tmp_path, log=logs["dump"])
        run = pygomas("run", "-g", "game.json", "-v", cwd=tmp_path, log=logs["run"])

        assert run.wait(timeout=MATCH_TIME + 90) == 0
        assert manager.wait(timeout=30) == 0
        assert dump.wait(timeout=30) == 0  # the render server sent QUIT
    finally:
        for proc in (manager,):
            if proc.poll() is None:
                proc.kill()

    output = {}
    for name, log in logs.items():
        log.seek(0)
        output[name] = log.read()
        log.close()

    for name, text in output.items():
        assert "Traceback" not in text, f"{name}:\n{text[-3000:]}"
        assert "No behaviour matched" not in text, name
    assert "Manager (Accepted Agents): 8" in output["manager"]
    assert "GAME FINISHED" in output["manager"]
    # The match clock starts when every troop has joined, not when the manager starts.
    assert "match started" in output["manager"]
    assert output["manager"].index("Accepted Agents") < output["manager"].index("match started")
    # Every troop stops, either killed in battle or when the game ends ("Bye!").
    assert output["run"].count(" was stopped.") == 8
    assert "Winner Team" in (tmp_path / "pygomas_stats.txt").read_text()
    assert (tmp_path / "game.replay").stat().st_size > 0
