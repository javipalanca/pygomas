"""Web viewer server (aiohttp, already a dependency of SPADE).

Live: the manager calls :meth:`WebViewer.set_header` when the match starts,
:meth:`WebViewer.publish` with every frame and :meth:`WebViewer.finish` at the end; every
open page gets them through a WebSocket. Replay: :meth:`WebViewer.from_replay` serves a
replay file, and the page plays it (pause, speed, seek).

It listens on 127.0.0.1 by default. Pages only read: there is nothing to send to the game.
"""

import asyncio
import gzip
import json
import os

from aiohttp import WSMsgType, web
from loguru import logger

STATIC = os.path.join(os.path.dirname(__file__), "static")
ASSETS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8002
# Frames waiting for a slow page before older ones are dropped
CLIENT_QUEUE = 8


def _read_gzip_text(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return f.read()


def _dumps(obj):
    return json.dumps(obj, separators=(",", ":"))


class WebViewer:
    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, models=None):
        self.host = host
        self.port = port
        self.header = None
        self.last_frame = None
        self.result = None
        self.replay_path = None
        # async (name, since, plans) -> (status, data): the mind of a troop (set by the manager)
        self.inspector = None
        # (factor) -> factor set: changes the speed of the troops (set by the manager)
        self.speed_setter = None
        self._clients = set()
        self._runner = None
        self.app = web.Application()
        self.app.add_routes(
            [
                web.get("/", self._index),
                web.get("/api/mode", self._mode),
                web.get("/api/replay", self._replay),
                web.get("/api/mind/{name}", self._mind),
                web.post("/api/speed", self._speed),
                web.get("/ws", self._websocket),
                web.static("/static", STATIC),
                web.static("/assets", ASSETS),
            ]
        )
        # 3D models (glTF) of the 3D view, from a directory of the user: /models/manifest.json
        self.models = os.path.abspath(models) if models else None
        if self.models:
            self.app.add_routes([web.static("/models", self.models)])

    @classmethod
    def from_replay(cls, path, host=DEFAULT_HOST, port=DEFAULT_PORT, models=None):
        viewer = cls(host, port, models=models)
        viewer.replay_path = os.path.abspath(path)
        return viewer

    @property
    def url(self):
        return "http://{}:{}/".format(self.host, self.port)

    async def start(self):
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        if self.port == 0:  # an ephemeral port: find which one
            self.port = site._server.sockets[0].getsockname()[1]
        logger.success("Web viewer at {}".format(self.url))

    async def stop(self, grace=1.0):
        # Let open pages get what is queued (the end of the match) before closing
        loop = asyncio.get_running_loop()
        deadline = loop.time() + grace
        while loop.time() < deadline and self._queued():  # noqa: ASYNC110 (bounded)
            await asyncio.sleep(0.05)
        for ws in list(self._clients):
            await ws.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    def _queued(self):
        return any(not ws.pygomas_queue.empty() for ws in self._clients)

    # ------------------------------------------------------------------ live

    def set_header(self, header):
        self.header = header
        self._broadcast({"type": "header", "header": header})

    def publish(self, frame):
        self.last_frame = frame
        self._broadcast({"type": "frame", "frame": frame})

    def finish(self, result):
        self.result = result
        self._broadcast({"type": "end", "result": result})

    def _broadcast(self, message):
        if not self._clients:
            return
        text = _dumps(message)
        for ws in list(self._clients):
            queue = ws.pygomas_queue
            if queue.full():
                try:
                    queue.get_nowait()  # a slow page skips frames, it never slows the game
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(text)

    # ------------------------------------------------------------------ routes

    async def _index(self, request):
        return web.FileResponse(os.path.join(STATIC, "index.html"))

    async def _mode(self, request):
        return web.json_response({"mode": "replay" if self.replay_path else "live"})

    async def _replay(self, request):
        if not self.replay_path:
            raise web.HTTPNotFound()
        # Inflated here (not left to the browser with Content-Encoding): every browser gets
        # plain JSON lines, compressed again on the wire if it accepts it.
        try:
            text = await asyncio.to_thread(_read_gzip_text, self.replay_path)
        except (OSError, EOFError, UnicodeDecodeError) as e:
            raise web.HTTPInternalServerError(text="cannot read the replay: {}".format(e)) from None
        response = web.Response(text=text, content_type="application/x-ndjson")
        response.enable_compression()
        return response

    async def _mind(self, request):
        if self.inspector is None:
            return web.json_response(
                {"error": "the reasoning of the troops is only shown in live matches"}, status=404
            )
        try:
            since = int(request.query.get("since", 0))
        except ValueError:
            since = 0
        plans = request.query.get("plans", "1") != "0"
        status, data = await self.inspector(request.match_info["name"], since, plans)
        return web.json_response(data, status=status, dumps=_dumps)

    async def _speed(self, request):
        if self.speed_setter is None or self.result is not None:
            return web.json_response(
                {"error": "the speed can only be changed in a live match"}, status=409
            )
        try:
            body = await request.json()
            factor = self.speed_setter(float(body["factor"]))
        except (ValueError, TypeError, KeyError):
            return web.json_response({"error": 'send {"factor": <number>}'}, status=400)
        return web.json_response({"factor": factor})

    async def _websocket(self, request):
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        ws.pygomas_queue = asyncio.Queue(maxsize=CLIENT_QUEUE)
        self._clients.add(ws)
        try:
            if self.header is not None:
                await ws.send_str(_dumps({"type": "header", "header": self.header}))
            if self.last_frame is not None:
                await ws.send_str(_dumps({"type": "frame", "frame": self.last_frame}))
            if self.result is not None:
                await ws.send_str(_dumps({"type": "end", "result": self.result}))
            reader = asyncio.ensure_future(self._drain(ws))
            try:
                while not ws.closed:
                    text = await ws.pygomas_queue.get()
                    if text is None:  # the page left
                        break
                    await ws.send_str(text)
            finally:
                reader.cancel()
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self._clients.discard(ws)
        return ws

    @staticmethod
    async def _drain(ws):
        """Read (and ignore) what the page sends, so that closing is noticed."""
        async for msg in ws:
            if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break
        await ws.close()
        queue = ws.pygomas_queue
        while queue.full():
            queue.get_nowait()
        queue.put_nowait(None)
