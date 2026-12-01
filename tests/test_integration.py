"""End-to-end game: embedded XMPP server + manager + troops + render dump, as real processes.

Run with:  uv run pytest -m integration
The embedded XMPP server always uses ports 5222 and 5269, so they must be free (stop any
``spade run`` / Prosody first). The render server uses a random free port.
"""

import json
import os
import socket
import subprocess
import sys
import time

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.timeout(240)]

MATCH_TIME = 20


def pygomas(*args, cwd, log):
    # Headless SDL so the pygame render can run in CI.
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    return subprocess.Popen(
        [sys.executable, "-m", "pygomas.cli", *args],
        cwd=cwd,
        env=env,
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


def port_in_use(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_full_game(tmp_path):
    busy = [p for p in (5222, 5269) if port_in_use(p)]
    if busy:
        pytest.fail(f"XMPP ports {busy} are in use (another XMPP server running?)")
    render_port = str(free_port())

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
    logs = {name: open(tmp_path / f"{name}.log", "w+") for name in ("manager", "dump", "render", "run")}

    manager = pygomas(
        "manager", "--embedded-xmpp-server", "-np", "8", "-m", "map_arena",
        "-t", str(MATCH_TIME), "--port", render_port, "--stats-file", "stats/game.txt", "-v",
        cwd=tmp_path, log=logs["manager"],
    )  # fmt: skip
    try:
        wait_for_port(5222)
        wait_for_port(int(render_port))
        replay = str(tmp_path / "game.replay")
        dump = pygomas("dump", "--port", render_port, "--log", replay, cwd=tmp_path, log=logs["dump"])
        # pygame render, drawing for real (headless SDL)
        render = pygomas("render", "--port", render_port, cwd=tmp_path, log=logs["render"])
        run = pygomas("run", "-g", "game.json", "-v", cwd=tmp_path, log=logs["run"])

        assert run.wait(timeout=MATCH_TIME + 90) == 0
        assert manager.wait(timeout=30) == 0
        assert dump.wait(timeout=30) == 0  # the render server sent QUIT
        assert render.wait(timeout=30) == 0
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
    assert "Winner Team" in (tmp_path / "stats" / "game.txt").read_text()
    # The dump holds one frame per refresh (33 fps): a blank viewer used to pass this test.
    frames = (tmp_path / "game.replay").read_text().count("\nSEP\n")
    assert frames > 50, f"only {frames} frames reached the viewers"
    assert "Closing..." in output["render"]
