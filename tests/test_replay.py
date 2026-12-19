"""Replay files and the web viewer server."""

import asyncio
import gzip
import json

import aiohttp
import pytest

from pygomas.config import CLASS_SOLDIER, TEAM_ALLIED, TEAM_AXIS
from pygomas.game import replay
from pygomas.web import WebViewer

from tests.test_world import place, run, started


def recorded_match(tmp_path, seconds=2.0):
    w = started()
    place(w, "a@localhost", 100, 100)
    place(w, "x@localhost", 120, 100, heading=(-1, 0))
    path = tmp_path / "match.replay.gz"
    writer = replay.ReplayWriter(str(path), replay.header(w, "map_arena"))
    w.shoot("a@localhost", 3, 120, 0, 100)
    events = []
    for _ in range(int(seconds * w.rules.tick_rate)):
        events += w.step()
        if w.tick % w.rules.perception_every == 0:
            writer.write_frame(replay.frame(w.snapshot(), events))
            events = []
    w.finish(TEAM_ALLIED, "test")
    writer.close(w.result)
    return w, path


def test_replay_round_trip(tmp_path):
    w, path = recorded_match(tmp_path)
    head, frames, result = replay.read_replay(str(path))
    assert head["format"] == replay.FORMAT
    assert head["map_name"] == "map_arena"
    assert head["mode"] == w.mode.name
    assert head["rules"] == w.rules.as_dict()
    assert {(t["name"], t["team"], t["type"]) for t in head["troops"]} == {
        ("a", TEAM_ALLIED, CLASS_SOLDIER),
        ("x", TEAM_AXIS, CLASS_SOLDIER),
    }
    assert len(head["map"]["walls"]) == head["map"]["size"][1] // head["map"]["scale"]
    assert len(frames) == 20  # 2 s at 20 ticks/s, one frame every 2 ticks
    assert frames[0]["t"] < frames[-1]["t"]
    # The shot fired before the first tick is in the first frame; troop events are not.
    kinds = [e["kind"] for e in frames[0]["events"]]
    assert "shot" in kinds and "hit" in kinds
    assert all(e["kind"] in replay.VIEWER_EVENTS for f in frames for e in f["events"])
    assert result == {"winner": TEAM_ALLIED, "reason": "test", "time": w.time}


def test_replay_frames_are_compact():
    w = started()
    place(w, "a@localhost", 100.123456, 100.98765)
    data = replay.frame(w.snapshot())
    agent = next(a for a in data["agents"] if a["name"] == "a")
    assert agent["position"] == [100.12, 0.0, 100.99]
    assert data["events"] == []


def test_read_replay_rejects_other_files(tmp_path):
    other = tmp_path / "other.gz"
    with gzip.open(other, "wt") as f:
        f.write(json.dumps({"format": "something else"}) + "\n")
    with pytest.raises(ValueError):
        replay.read_replay(str(other))
    plain = tmp_path / "plain.txt"
    plain.write_text("not gzip")
    with pytest.raises(ValueError):
        replay.read_replay(str(plain))
    newer = tmp_path / "newer.gz"
    with gzip.open(newer, "wt") as f:
        f.write(json.dumps({"format": replay.FORMAT, "version": replay.VERSION + 1}) + "\n")
    with pytest.raises(ValueError, match="newer"):
        replay.read_replay(str(newer))


def test_replay_of_unfinished_match(tmp_path):
    w = started()
    path = tmp_path / "cut.gz"
    writer = replay.ReplayWriter(str(path), replay.header(w, "map_arena"))
    run(w, 0.5)
    writer.write_frame(replay.frame(w.snapshot()))
    writer.file.close()  # the manager died: no result line
    head, frames, result = replay.read_replay(str(path))
    assert len(frames) == 1 and result is None


async def test_web_viewer_serves_a_replay(tmp_path):
    w, path = recorded_match(tmp_path)
    viewer = WebViewer.from_replay(str(path), port=0)
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(viewer.url) as r:
                assert r.status == 200
                assert "viewer.js" in await r.text()
            async with session.get(viewer.url + "api/mode") as r:
                assert (await r.json()) == {"mode": "replay"}
            async with session.get(viewer.url + "api/replay") as r:
                lines = (await r.text()).splitlines()  # inflated by aiohttp
                assert json.loads(lines[0])["format"] == replay.FORMAT
                assert json.loads(lines[-1])["result"]["winner"] == TEAM_ALLIED
            for asset in (
                "static/viewer.js",
                "static/viewer.css",
                "static/viewer3d.js",
                "assets/wall2.png",
                "assets/models/manifest.json",
            ):
                async with session.get(viewer.url + asset) as r:
                    assert r.status == 200, asset
            async with session.get(viewer.url + "static/../../manager.py") as r:
                assert r.status in (403, 404)
    finally:
        await viewer.stop()


async def test_web_viewer_serves_the_models_of_the_user(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "manifest.json").write_text('{"troops": {"default": "soldier.glb"}}')
    (models / "soldier.glb").write_bytes(b"glTF")
    viewer = WebViewer(port=0, models=str(models))
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(viewer.url + "models/manifest.json") as r:
                assert (await r.json())["troops"]["default"] == "soldier.glb"
            async with session.get(viewer.url + "models/soldier.glb") as r:
                assert r.status == 200
            async with session.get(viewer.url + "models/../manifest.json") as r:
                assert r.status in (403, 404)
    finally:
        await viewer.stop()
    plain = WebViewer(port=0)  # no models of the user: /models/ does not exist
    await plain.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(plain.url + "models/manifest.json") as r:
                assert r.status == 404
    finally:
        await plain.stop()


async def test_web_viewer_live(tmp_path):
    w = started()
    viewer = WebViewer(port=0)
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(viewer.url + "api/mode") as r:
                assert (await r.json()) == {"mode": "live"}
            async with session.get(viewer.url + "api/replay") as r:
                assert r.status == 404
            async with session.ws_connect(viewer.url + "ws") as ws:
                viewer.set_header(replay.header(w, "map_arena"))
                run(w, 0.1)
                viewer.publish(replay.frame(w.snapshot()))
                viewer.finish({"winner": None, "reason": "test", "time": w.time})
                got = [json.loads((await ws.receive(timeout=5)).data) for _ in range(3)]
                assert [m["type"] for m in got] == ["header", "frame", "end"]
                assert got[1]["frame"]["t"] == pytest.approx(w.time)
            # A page that opens late gets the header, the last frame and the result.
            async with session.ws_connect(viewer.url + "ws") as ws:
                got = [json.loads((await ws.receive(timeout=5)).data) for _ in range(3)]
                assert [m["type"] for m in got] == ["header", "frame", "end"]
    finally:
        await viewer.stop()


async def test_slow_page_drops_frames_instead_of_growing():
    viewer = WebViewer(port=0)
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(viewer.url + "ws"):
                for _ in range(50):
                    await asyncio.sleep(0)
                client = next(iter(viewer._clients))
                for i in range(1000):
                    viewer.publish({"t": i, "agents": [], "packs": [], "events": []})
                assert client.pygomas_queue.qsize() <= 8
    finally:
        await viewer.stop()


async def test_web_viewer_changes_the_troop_speed():
    viewer = WebViewer(port=0)
    got = []
    viewer.speed_setter = lambda factor: got.append(factor) or min(factor, 8.0)
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            url = viewer.url + "api/speed"
            async with session.post(url, json={"factor": 3}) as r:
                assert r.status == 200 and (await r.json())["factor"] == 3
            async with session.post(url, json={"factor": 50}) as r:
                assert (await r.json())["factor"] == 8.0
            async with session.post(url, json={"speed": 2}) as r:
                assert r.status == 400
            viewer.finish({"winner": 100})
            async with session.post(url, json={"factor": 2}) as r:
                assert r.status == 409  # the match is over
    finally:
        await viewer.stop()
    assert got == [3.0, 50.0]


async def test_a_replay_cannot_change_the_troop_speed(tmp_path):
    viewer = WebViewer(port=0)  # no manager behind: nothing to change
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(viewer.url + "api/speed", json={"factor": 2}) as r:
                assert r.status == 409
    finally:
        await viewer.stop()


async def test_a_broken_replay_file_is_an_error(tmp_path):
    path = tmp_path / "broken.replay.gz"
    path.write_bytes(b"not gzip at all")
    viewer = WebViewer.from_replay(str(path), port=0)
    await viewer.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(viewer.url + "api/replay") as r:
                assert r.status == 500 and "cannot read the replay" in await r.text()
    finally:
        await viewer.stop()


async def test_stopping_lets_open_pages_get_the_end():
    viewer = WebViewer(port=0)
    await viewer.start()
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(viewer.url + "ws") as ws:
            for _ in range(50):
                await asyncio.sleep(0)
            for i in range(20):
                viewer.publish({"t": i, "agents": [], "packs": [], "events": []})
            viewer.finish({"winner": None, "reason": "test", "time": 1})
            stopping = asyncio.ensure_future(viewer.stop(grace=5))
            got = []
            while True:
                msg = await ws.receive(timeout=5)
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                got.append(json.loads(msg.data)["type"])
            await stopping
    assert got[-1] == "end"
    assert viewer._clients == set()
    await viewer.stop()  # stopping twice does nothing
