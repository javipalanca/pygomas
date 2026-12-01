import socket
import struct

import msgpack

from pygomas.render.renderlite import Render
from pygomas.server import TCP, Msg, Server, encode


def frame(n):
    return {Msg.TYPE: TCP.AGL, Msg.BODY: {Msg.AGENTS: [n], Msg.PACKS: []}}


def test_wire_format_is_unchanged():
    # 4-byte big-endian length + msgpack map, exactly as before: the Unity viewer relies on it.
    for msg_type, body in [(TCP.COM, Msg.WELCOME), (TCP.MAP, "map_01"), (TCP.AGL, {1: [2.5]})]:
        payload = msgpack.packb({Msg.TYPE: msg_type, Msg.BODY: body}, use_bin_type=True)
        assert encode(msg_type, body) == struct.pack(">I", len(payload)) + payload


def test_viewer_keeps_control_messages_and_only_the_newest_frame():
    quit_msg = {Msg.TYPE: TCP.COM, Msg.BODY: Msg.QUIT}
    messages = [frame(1), {Msg.TYPE: TCP.MAP, Msg.BODY: "map_01"}, frame(2), quit_msg, frame(3)]
    kept = Render.latest_frame_only(messages)
    assert kept == [messages[1], quit_msg, frame(3)]


def test_viewer_reads_every_complete_message_and_keeps_partial_ones():
    viewer = Render(maps=None)
    viewer.s, manager = socket.socketpair()
    viewer.s.settimeout(0.1)
    try:
        data = b"".join(encode(TCP.AGL, {Msg.AGENTS: [i], Msg.PACKS: []}) for i in range(3))
        partial = encode(TCP.AGL, {Msg.AGENTS: [3], Msg.PACKS: []})
        manager.sendall(data + partial[:5])
        got = viewer.read_msgs()
        assert [m[Msg.BODY][Msg.AGENTS] for m in got] == [[0], [1], [2]]
        manager.sendall(partial[5:])
        assert [m[Msg.BODY][Msg.AGENTS] for m in viewer.read_msgs()] == [[3]]
        assert viewer.read_msgs() == []  # nothing new: returns after the socket timeout
        manager.close()
        viewer.read_msgs()
        assert viewer.quit  # the manager went away
    finally:
        viewer.s.close()


class FakeTransport:
    def __init__(self, buffered):
        self.buffered = buffered

    def get_write_buffer_size(self):
        return self.buffered


class FakeWriter:
    def __init__(self, buffered=0):
        self.transport = FakeTransport(buffered)
        self.data = []

    def is_closing(self):
        return False

    def write(self, data):
        self.data.append(data)


def test_frames_are_encoded_once_and_slow_viewers_skip_them():
    server = Server(map_name="map_01")
    fast, also_fast, slow, not_ready = FakeWriter(), FakeWriter(), FakeWriter(10**6), FakeWriter()
    server.clients = {
        "a": (None, fast, True),
        "b": (None, also_fast, True),
        "c": (None, slow, True),
        "d": (None, not_ready, False),
    }
    assert server.send_frame(TCP.AGL, {Msg.AGENTS: [], Msg.PACKS: []}) == 2
    assert fast.data == also_fast.data and fast.data[0] is also_fast.data[0]  # one encoding
    assert slow.data == [] and not_ready.data == []
