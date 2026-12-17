"""End-to-end game: embedded XMPP server + manager + troops + render dump, as real processes.

Run with:  uv run pytest -m integration
The embedded XMPP server always uses ports 5222 and 5269, so they must be free (stop any
``spade run`` / Prosody first). The render server uses a random free port.
"""

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from pygomas.game.replay import read_replay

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


# TEMPORARY, until a pyjabber release with the fix of its stream inactivity timer is out
# (javipalanca/PyJabber, branch claude/laughing-rubin-4p0ciu): at exit, pyjabber 0.5.2
# cancels the timers of connections still open after the event loop was closed. Only that
# exact message is ignored; any other traceback still fails the test. Remove this helper
# and require the fixed pyjabber when it is published.
_PYJABBER_EXIT_NOISE = re.compile(
    r"Exception ignored (?:in: <function StreamAlivenessMonitor\.__del__ at 0x[0-9a-f]+>"
    r"|while calling deallocator <function StreamAlivenessMonitor\.__del__ at 0x[0-9a-f]+>:)\n"
    r"Traceback \(most recent call last\):\n"
    r"(?:  .*\n)*?"
    r"RuntimeError: Event loop is closed\n"
    r"|Task was destroyed but it is pending!\n"
    r"task: <Task (?:cancelling|pending) name='Task-\d+' coro=<StreamAlivenessMonitor\._timeout_task_coro\(\)"
    r".*\n"
)


def without_pyjabber_exit_noise(text):
    return _PYJABBER_EXIT_NOISE.sub("", text)


def free_xmpp_port():
    """A free client port whose server-to-server port (+47) is free too."""
    for _ in range(50):
        port = free_port()
        if port + 47 < 65536 and not port_in_use(port + 47):
            return port
    pytest.fail("no free ports for the XMPP server")


def test_full_game(tmp_path):
    render_port = str(free_port())
    web_port = str(free_port())
    xmpp_port = str(free_xmpp_port())  # does not clash with a local XMPP server

    team = [
        {"rank": "BDISoldier", "name": "soldier", "password": "secret", "amount": 2},
        {"rank": "BDIMedic", "name": "medic", "password": "secret"},
        {"rank": "BDIFieldOp", "name": "fieldop", "password": "secret"},
    ]
    # The axis medic and field op drop their packs as soon as they know the flag: packs are
    # created (and kept by the manager) in every game.
    (tmp_path / "drop_medic.asl").write_text("+flag(F) <- .cure.\n")
    (tmp_path / "drop_ammo.asl").write_text("+flag(F) <- .reload.\n")
    drops = {"BDIMedic": "drop_medic.asl", "BDIFieldOp": "drop_ammo.asl"}
    game = {
        "axis": [
            dict(t, name=f"{t['name']}_axis", **({"asl": drops[t["rank"]]} if t["rank"] in drops else {}))
            for t in team
        ],
        "allied": [dict(t, name=f"{t['name']}_allied") for t in team],
    }
    (tmp_path / "game.json").write_text(json.dumps(game))
    logs = {name: open(tmp_path / f"{name}.log", "w+") for name in ("manager", "dump", "render", "run")}

    manager = pygomas(
        "manager", "--embedded-xmpp-server", "-np", "8", "-m", "map_arena",
        "-t", str(MATCH_TIME), "--port", render_port, "--stats-file", "stats/game.txt", "-v",
        "--xmpp-port", xmpp_port, "--replay", "match.replay.gz", "--web-port", web_port,
        "--seed", "42", "--results", "results.json",
        cwd=tmp_path, log=logs["manager"],
    )  # fmt: skip
    try:
        wait_for_port(int(xmpp_port))
        wait_for_port(int(render_port))
        wait_for_port(int(web_port))
        with urllib.request.urlopen(f"http://127.0.0.1:{web_port}/api/mode", timeout=5) as r:
            assert json.load(r) == {"mode": "live"}
        replay = str(tmp_path / "game.replay")
        dump = pygomas("dump", "--port", render_port, "--log", replay, cwd=tmp_path, log=logs["dump"])
        # pygame render, drawing for real (headless SDL)
        render = pygomas("render", "--port", render_port, cwd=tmp_path, log=logs["render"])
        run = pygomas(
            "run", "-g", "game.json", "-v", "--xmpp-port", xmpp_port, cwd=tmp_path, log=logs["run"]
        )

        # The web viewer shows the mind of a troop (asked to the troop through the manager)
        mind = None
        deadline = time.monotonic() + 60
        while mind is None and time.monotonic() < deadline and run.poll() is None:
            try:
                url = f"http://127.0.0.1:{web_port}/api/mind/soldier_axis_0"
                with urllib.request.urlopen(url, timeout=5) as r:
                    mind = json.load(r)
            except OSError:  # 409 before the match starts
                time.sleep(0.2)
        assert mind is not None and mind["troop"] == "soldier_axis_0"
        assert mind["plans"] and isinstance(mind["beliefs"], list)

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
        text = without_pyjabber_exit_noise(text)
        assert "Traceback" not in text, f"{name}:\n{text[-3000:]}"
        assert "No behaviour matched" not in text, name
    assert "Manager (Accepted Agents): 8" in output["manager"]
    # Medic and ammo packs are kept by the manager (no XMPP agent per pack).
    assert "Added DinObject DO(MEDIC" in output["manager"]
    assert "Added DinObject DO(AMMO" in output["manager"]
    assert "could not create" not in output["run"]
    assert "GAME FINISHED" in output["manager"]
    # The match clock starts when every troop has joined, not when the manager starts.
    assert "match started" in output["manager"]
    assert output["manager"].index("Accepted Agents") < output["manager"].index("match started")
    # Every troop stops, either killed in battle or when the game ends ("Bye!").
    assert output["run"].count(" was stopped.") == 8
    assert "Winner Team" in (tmp_path / "stats" / "game.txt").read_text()
    assert (tmp_path / "game.replay").stat().st_size > 0
    assert "Closing..." in output["render"]
    # The manager recorded the match for the web viewer.
    head, frames, result = read_replay(str(tmp_path / "match.replay.gz"))
    assert head["map_name"] == "map_arena" and len(head["troops"]) == 8
    assert frames and result is not None and result["winner"] in (100, 200)
    assert "Web viewer at http://127.0.0.1:" + web_port in output["manager"]
    assert head["seed"] == 42
    results = json.loads((tmp_path / "results.json").read_text())
    assert results["seed"] == 42 and results["winner"] == result["winner"]
    assert sum(t["troops"] for t in results["teams"].values()) == 8
