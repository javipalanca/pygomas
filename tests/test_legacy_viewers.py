"""The old text and canvas viewers (kept for later), against a fake server of the text protocol.

They speak the protocol of pygomas before msgpack: lines "COM ...", "MAP NAME <map>",
"AGL <n agents> <15 fields per agent> <n packs> <5 fields per pack>".
"""

import os
import socket
import threading

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

# The canvas viewer asks for a font that is rarely installed (pygame uses its own)
pytestmark = pytest.mark.filterwarnings("ignore:The system font")


def agent(name, type_, team, health, carrying="0", ang=(1.0, 0.0, 0.0), x=40):
    # name type team health ammo carrying (x, y, z) (vx, vy, vz) (ax, ay, az)
    return [name, type_, team, health, "80", carrying, "({},".format(x), "0,", "48)",
            "(0,", "0,", "0)", "({},".format(ang[0]), "{},".format(ang[1]), "{})".format(ang[2])]  # fmt: skip


def agl():
    agents = [
        agent("a1", "1", "100", "90", ang=(1.0, 0.0, 1.0), x=40),
        agent("a2", "2", "100", "0", ang=(-1.0, 0.0, 1.0), x=60),
        agent("x1", "3", "200", "50", carrying="1", ang=(-1.0, 0.0, -1.0), x=80),
        agent("x2", "4", "200", "0", ang=(0.0, 0.0, -1.0), x=100),
        agent("o1", "0", "300", "10", ang=(1.0, 0.0, -1.0), x=120),
        agent("o2", "9", "300", "10", ang=(0.0, 0.0, 1.0), x=140),
    ]
    packs = [["1", "1001", "(8,", "0,", "8)"], ["2", "1002", "(16,", "0,", "16)"],
             ["3", "1003", "(24,", "0,", "24)"], ["4", "1009", "(32,", "0,", "32)"]]  # fmt: skip
    fields = ["AGL", str(len(agents))] + sum(agents, []) + [str(len(packs))] + sum(packs, [])
    return " ".join(fields + ["end"])  # the last token is never parsed (it ends with \n)


LINES = ["COM Accepted", "MAP NAME: map_arena", agl(), "TIM 10", "ERR oops", "XYZ ?", "COM Closed"]


@pytest.fixture
def text_server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got = []

    def serve():
        conn, _ = srv.accept()
        with conn:
            conn.sendall(b"COM Welcome\n")
            got.append(conn.recv(100))
            for line in LINES:
                conn.sendall(line.encode() + b"\n")
            try:
                got.append(conn.recv(100))
            except OSError:
                pass
        srv.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield srv.getsockname()[1], got, lambda: thread.join(timeout=10)
    thread.join(timeout=10)


# ---------------------------------------------------------------- text viewer (curses)


class FakeScreen:
    def __init__(self):
        self.text = {}

    def keypad(self, on):
        pass

    def addstr(self, y, x, text, attr=0):
        if y > 60:
            raise RuntimeError("outside the terminal")
        self.text[(y, x)] = text

    def refresh(self):
        raise RuntimeError("no terminal")


class FakeCurses:
    COLOR_WHITE, COLOR_RED, COLOR_BLUE, COLOR_BLACK, COLOR_YELLOW = range(5)

    def __init__(self):
        self.screen = FakeScreen()
        self.ended = False

    def initscr(self):
        return self.screen

    def init_pair(self, n, fg, bg):
        pass

    def color_pair(self, n):
        return n

    def start_color(self):
        pass

    noecho = cbreak = nocbreak = echo = start_color

    def endwin(self):
        self.ended = True


def test_text_viewer(text_server, tmp_path, monkeypatch):
    from pygomas.render import textviewer

    port, got, finished = text_server
    fake = FakeCurses()
    monkeypatch.setattr(textviewer, "curses", fake)
    log = tmp_path / "tv.log"
    monkeypatch.setattr(
        textviewer,
        "open",
        lambda path, mode="r": open(log if path == "/tmp/tv.log" else path, mode),
        raising=False,
    )
    textviewer.main("127.0.0.1", port)
    finished()
    assert got[0] == b"READY\n" and got[-1] == b"QUIT\n"
    assert fake.ended
    assert set(textviewer.agents) == {"a1", "a2", "x1", "x2", "o1", "o2"}
    assert {d["type"] for d in textviewer.dins.values()} == {"1001", "1002", "1003", "1009"}
    drawn = set(fake.screen.text.values())
    assert {"M", "A", "F", "X", "*", "D", "Y"} <= drawn
    assert any("a1" in t for t in drawn)  # the stats of the troops
    assert "AGL" in log.read_text()


def test_text_viewer_draws_bad_data_without_failing(tmp_path, monkeypatch):
    from pygomas.render import textviewer

    monkeypatch.setattr(textviewer, "curses", FakeCurses())
    monkeypatch.setattr(textviewer, "stdscr", FakeScreen())
    monkeypatch.setattr(textviewer, "f", open(tmp_path / "log", "w"))
    monkeypatch.setattr(
        textviewer, "maps_path", os.path.join(os.path.dirname(textviewer.__file__), "..", "maps")
    )
    monkeypatch.setattr(textviewer, "graph", {0: "* *", 99: "too far"})
    textviewer.load_map("map_arena")
    monkeypatch.setattr(textviewer, "allied_base", None)  # the bases fail to draw
    textviewer.draw()
    assert list(textviewer.chunks([1, 2, 3, 4, 5], 2)) == [[1, 2], [3, 4], [5]]
    textviewer.quit()  # curses was never started
    textviewer.f.close()


# ---------------------------------------------------------------- canvas viewer (pygame)


def test_canvas_viewer(text_server, monkeypatch):
    import pygame

    from pygomas.render import canvasviewer

    port, got, finished = text_server
    keys = [pygame.K_LEFT, pygame.K_RIGHT, pygame.K_DOWN, pygame.K_UP, pygame.K_x, pygame.K_z]
    original = pygame.event.get

    def events():
        original()
        return [pygame.event.Event(pygame.KEYDOWN, key=k) for k in keys]

    monkeypatch.setattr(pygame.event, "get", events)
    canvasviewer.main("127.0.0.1", port)
    finished()
    assert got[0] == b"READY\n"
    assert canvasviewer.objective_x == 19 and canvasviewer.allied_base[:2] == ["14", "12"]
    assert set(canvasviewer.agents) == {"a1", "a2", "x1", "x2", "o1", "o2"}
    assert canvasviewer.iteration >= len(LINES)


def test_canvas_viewer_without_a_server(capsys):
    from pygomas.render import canvasviewer

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # nobody listens here
    canvasviewer.main("127.0.0.1", port, maps="/nowhere")
    assert "Exception" in capsys.readouterr().out
