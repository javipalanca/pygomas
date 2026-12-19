"""The pygame render (``pygomas render``) against the real render server, with SDL's dummy
video driver; its text mode with a fake curses; and dumping and replaying a match."""

import asyncio
import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from pygomas.config import CLASS_FIELDOPS, CLASS_MEDIC, TEAM_ALLIED, TEAM_AXIS  # noqa: E402
from pygomas.manager import render_message  # noqa: E402
from pygomas.render import renderlite  # noqa: E402
from pygomas.render.renderlite import Render, get_angle  # noqa: E402
from pygomas.server import TCP, Msg, Server  # noqa: E402

from .test_world import place, world  # noqa: E402

# The render asks for a font that is rarely installed (pygame uses its own)
pytestmark = pytest.mark.filterwarnings("ignore:The system font")


def match():
    """A world with every kind of troop and pack, a dead troop and the flag carried."""
    w = world()
    for name, type_, team in [
        ("a@localhost", 1, TEAM_ALLIED), ("m@localhost", CLASS_MEDIC, TEAM_ALLIED),
        ("f@localhost", CLASS_FIELDOPS, TEAM_AXIS), ("x@localhost", 1, TEAM_AXIS),
    ]:  # fmt: skip
        w.join(name, type_, team)
    w.start()
    place(w, "a@localhost", 150, 98)
    place(w, "m@localhost", 60, 60, heading=(-1, 0))
    place(w, "f@localhost", 60, 120, heading=(0, -1))
    place(w, "x@localhost", 200, 200, heading=(-1, -1))
    w.drop_packs("m@localhost")
    w.drop_packs("f@localhost")
    w.troops["a@localhost"].carrying = True
    w.kill(w.troops["x@localhost"])
    return w


class Keys:
    """pygame.event.get() that presses every key of the render once, then Escape."""

    KEYS = ["K_LEFT", "K_RIGHT", "K_DOWN", "K_UP", "K_x", "K_z", "K_f", "K_i", "K_b", "K_r",
            "K_h", "K_r", "K_f", "K_i", "K_h"]  # fmt: skip

    def __init__(self, frames_before_escape):
        self.calls = 0
        self.escape_after = frames_before_escape
        self.original = pygame.event.get

    def __call__(self):
        self.original()
        self.calls += 1
        if self.calls <= len(self.KEYS):
            key = getattr(pygame, self.KEYS[self.calls - 1])
            return [pygame.event.Event(pygame.KEYDOWN, key=key)]
        if self.calls == self.escape_after:
            return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)]
        return []


async def serve(render, frames=30, quit_=True):
    """Run ``render`` in a thread against a render server that sends ``frames`` frames."""
    srv = Server(map_name="map_arena", port=0)
    await srv.start()
    render.port = srv.server.sockets[0].getsockname()[1]
    render.address = "127.0.0.1"
    thread = asyncio.ensure_future(asyncio.to_thread(render.main))
    try:
        for _ in range(200):
            if any(ready for _, _, ready in srv.clients.values()):
                break
            await asyncio.sleep(0.02)
        msg = render_message(match().snapshot())
        for _ in range(frames):
            await srv.broadcast(TCP.AGL, msg)
            await srv.broadcast(TCP.TIME, 1)
            await srv.broadcast(TCP.ERR, "?")
            await srv.broadcast("XXX", "?")
            await asyncio.sleep(0.01)
        if quit_:
            await srv.broadcast(TCP.COM, Msg.QUIT)
        await asyncio.wait_for(thread, timeout=30)
    finally:
        await srv.stop()


async def test_pygame_render(monkeypatch):
    keys = Keys(frames_before_escape=10_000)
    monkeypatch.setattr(pygame.event, "get", keys)
    render = Render()
    await serve(render)
    assert render.quit and render.iteration > len(Keys.KEYS)
    assert {"a", "m", "f", "x"} <= set(render.agents)
    assert render.allied_base is not None and render.graph
    assert renderlite.draw_rect is False  # pressed twice


async def test_pygame_render_quits_with_escape(monkeypatch):
    monkeypatch.setattr(pygame.event, "get", Keys(frames_before_escape=len(Keys.KEYS) + 3))
    await serve(Render(), frames=200, quit_=False)


async def test_dump_and_replay(tmp_path, monkeypatch):
    log = tmp_path / "match.log"
    await serve(Render(dump=True, log=str(log)), frames=5)
    assert log.read_text().count("\nSEP\n") >= 6  # the map and the frames
    monkeypatch.setattr(pygame.event, "get", Keys(frames_before_escape=10_000))
    replay = Render(replay=True, log=str(log), wait_fps=0)
    replay.main()
    assert replay.quit and {"a", "m", "f", "x"} <= set(replay.agents)


# ---------------------------------------------------------------- text mode


class Screen:
    def __init__(self, height=50):
        self.height = height
        self.text = []

    def getmaxyx(self):
        return self.height, 200

    def keypad(self, on):
        pass

    def addstr(self, y, x, text, attr=0):
        self.text.append(text)

    def refresh(self):
        pass


class FakeCurses:
    COLOR_WHITE, COLOR_RED, COLOR_BLUE, COLOR_BLACK, COLOR_YELLOW = range(5)

    def __init__(self):
        self.screen = Screen()

    def initscr(self):
        return self.screen

    def init_pair(self, *args):
        pass

    def color_pair(self, n):
        return n

    def start_color(self):
        pass

    noecho = cbreak = nocbreak = echo = endwin = start_color


async def test_text_render(monkeypatch):
    fake = FakeCurses()
    monkeypatch.setattr(renderlite, "curses", fake)
    render = Render(text=True)
    await serve(render, frames=10)
    drawn = "".join(fake.screen.text)
    assert "*" in drawn and {"a", "m", "f"} & set(drawn)


def test_text_render_of_a_short_terminal(monkeypatch):
    monkeypatch.setattr(renderlite, "curses", FakeCurses())
    render = Render(text=True)
    assert render.load_map("map_arena") == {"status": "ok"}
    render.agl_parse(render_message(match().snapshot()))
    render.textdraw(Screen(height=3))


# ---------------------------------------------------------------- maps and helpers


def test_maps(tmp_path):
    render = Render()
    assert render.load_map("nowhere")["status"] == "error"
    folder = tmp_path / "json_map"
    folder.mkdir()
    (folder / "json_map.json").write_text(
        '{"objective": [3, 4], "spawn": {"allied": [1, 1, 2, 2], "axis": [5, 5, 6, 6]},'
        ' "cost_map": {"file": "cost.txt"}}'
    )
    (folder / "cost.txt").write_text("**\n* \n")
    render = Render(maps=str(tmp_path))
    assert render.load_map("json_map") == {"status": "ok"}
    assert (render.objective_x, render.objective_y) == (3, 4)
    assert render.graph == {0: "**", 1: "* "}


async def test_a_map_that_does_not_load_ends_the_render(monkeypatch):
    srv = Server(map_name="nowhere", port=0)
    await srv.start()
    render = Render(address="127.0.0.1", port=srv.server.sockets[0].getsockname()[1])
    try:
        await asyncio.wait_for(asyncio.to_thread(render.main), timeout=30)
    finally:
        await srv.stop()
    assert render.quit


def test_angles():
    assert get_angle(1, 0) == 0
    assert get_angle(0, 1) == pytest.approx(89.94, abs=0.1)
    assert get_angle(-1, 1) == pytest.approx(135)
    assert get_angle(-1, -1) == pytest.approx(225)
    assert get_angle(1, -1) == pytest.approx(315)
    assert list(renderlite.chunks([1, 2, 3], 2)) == [[1, 2], [3]]


def test_a_render_without_a_manager():
    render = Render(address="127.0.0.1", port=1)  # nobody listens: logged, not raised
    render.main()
