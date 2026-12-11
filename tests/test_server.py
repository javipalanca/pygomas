import asyncio
import struct

import msgpack
import pytest

from pygomas import server as server_module
from pygomas.server import MAX_CLIENT_MESSAGE, TCP, Msg, Server


def frame(payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + payload


async def read_frame(reader):
    size = struct.unpack(">I", await reader.readexactly(4))[0]
    return msgpack.unpackb(await reader.readexactly(size), raw=False, strict_map_key=False)


@pytest.fixture
async def render_server():
    srv = Server(map_name="map_arena", port=0)
    await srv.start()
    srv.port = srv.server.sockets[0].getsockname()[1]
    yield srv
    await srv.stop()


async def connect(srv):
    reader, writer = await asyncio.open_connection("127.0.0.1", srv.port)
    welcome = await read_frame(reader)
    assert welcome[Msg.BODY] == Msg.WELCOME
    return reader, writer


async def wait_disconnected(reader):
    data = await asyncio.wait_for(reader.read(), timeout=5)
    assert data == b""  # the server closed the connection


def test_listens_only_on_this_machine_by_default():
    assert Server(map_name="m").host == "127.0.0.1"


async def test_ready_render_gets_the_map(render_server):
    reader, writer = await connect(render_server)
    writer.write(frame(msgpack.packb({Msg.TYPE: TCP.COM, Msg.BODY: Msg.READY})))
    assert (await read_frame(reader))[Msg.BODY] == Msg.ACCEPT
    assert (await read_frame(reader))[Msg.BODY] == "map_arena"
    writer.close()


async def test_huge_messages_close_the_connection(render_server):
    reader, writer = await connect(render_server)
    writer.write(struct.pack(">I", MAX_CLIENT_MESSAGE + 1))  # announces 64 KiB + 1
    await wait_disconnected(reader)
    writer.close()


@pytest.mark.parametrize("payload", [b"\xc1garbage", msgpack.packb([1, 2, 3])])
async def test_bad_messages_close_the_connection(render_server, payload):
    reader, writer = await connect(render_server)
    writer.write(frame(payload))
    await wait_disconnected(reader)
    writer.close()


class FullTransport:
    def get_write_buffer_size(self):
        return server_module.MAX_PENDING_BYTES + 1


class FakeWriter:
    transport = FullTransport()

    def __init__(self):
        self.written = []

    def write(self, data):
        self.written.append(data)


def test_frames_for_a_slow_render_are_dropped():
    srv = Server(map_name="m")
    writer = FakeWriter()
    srv.clients["task"] = (None, writer, True)
    srv.send_msg_to_render_engine("task", TCP.AGL, {"agents": []})
    assert writer.written == [] and srv.dropped_frames == 1
    srv.send_msg_to_render_engine("task", TCP.COM, Msg.QUIT)  # control messages still go
    assert len(writer.written) == 1
