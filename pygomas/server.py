import asyncio
import struct
from enum import IntEnum

import msgpack
from loguru import logger


class TCP(IntEnum):
    COM = 0  # COMMUNICATION (ACCEPTED, CLOSED, REFUSED)
    AGL = 1  # AGENT LIST
    MAP = 2  # MAP: NAME, CHANGES, etc.
    TIME = 3  # TIME: LEFT TIME
    ERR = 4  # ERROR


class Msg(IntEnum):
    TYPE = 501
    BODY = 502
    WELCOME = 503
    READY = 504
    QUIT = 505
    ACCEPT = 506
    AGENTS = 1001
    PACKS = 1002
    CONTENT_NAME = 1003
    CONTENT_TYPE = 1004
    CONTENT_TEAM = 1005
    CONTENT_HEALTH = 1006
    CONTENT_AMMO = 1007
    CONTENT_POSITION = 1008
    CONTENT_VELOCITY = 1009
    CONTENT_HEADING = 1010
    CONTENT_CARRYINGFLAG = 1011


# A viewer that has this many bytes still waiting to be sent is too slow: it skips frames
# (it only needs the newest state) instead of the manager buffering them without limit.
MAX_RENDER_BUFFER = 64 * 1024


def encode(msg_type, msg):
    """Wire format shared with every viewer (pygame, curses, Unity): 4-byte big-endian length
    followed by a msgpack map {TYPE: msg_type, BODY: msg}."""
    payload = msgpack.packb({Msg.TYPE: msg_type, Msg.BODY: msg}, use_bin_type=True)
    return struct.pack(">I", len(payload)) + payload


class Server(object):
    def __init__(self, map_name, port=8001):
        self.clients = {}
        self.map_name = map_name
        self.port = port
        self.server = None

    def get_connections(self):
        return self.clients.keys()

    async def start(self):
        self.server = await asyncio.start_server(self.accept_client, "", self.port)
        logger.info("Render Server started: {}".format(self.server))

    async def stop(self):
        """Stop listening and close every render connection."""
        if self.server is None:
            return
        self.server.close()
        for task, (_, writer, _) in list(self.clients.items()):
            task.cancel()
            writer.close()
        await self.server.wait_closed()
        self.server = None

    def send_frame(self, msg_type, msg, max_buffer=MAX_RENDER_BUFFER):
        """Send a game-state frame to every ready viewer.

        The frame is encoded once for all viewers, and viewers that are not keeping up skip it.
        Returns the number of viewers it was sent to.
        """
        data = None
        sent = 0
        for _, writer, ready in list(self.clients.values()):
            if not ready or writer.is_closing():
                continue
            if writer.transport.get_write_buffer_size() > max_buffer:
                continue
            if data is None:
                data = encode(msg_type, msg)
            writer.write(data)
            sent += 1
        return sent

    async def broadcast(self, msg_type, msg, only_ready=True):
        """Send a message to every connected render and flush it."""
        for task, (_, writer, ready) in list(self.clients.items()):
            if only_ready and not ready:
                continue
            self.send_msg_to_render_engine(task, msg_type, msg)
            try:
                await writer.drain()
            except Exception as e:
                logger.warning("Could not flush message to render: {}".format(e))

    def accept_client(self, client_reader, client_writer):
        logger.info("New render connection")
        task = asyncio.create_task(self.handle_client(client_reader, client_writer))
        self.clients[task] = (client_reader, client_writer, False)

        def client_done(task_):
            del self.clients[task_]
            client_writer.close()
            logger.info("End Connection")

        task.add_done_callback(client_done)

    def is_ready(self, task):
        return self.clients[task][2]

    async def handle_client(self, reader, writer):
        task = None
        for k, v in self.clients.items():
            if v[0] == reader and v[1] == writer:
                task = k
                break
        # + ":" + str(self.request)
        logger.info("Preparing Connection to " + str(task))

        try:
            self.send_msg_to_render_engine(task, msg_type=TCP.COM, msg=Msg.WELCOME)
            await writer.drain()
            logger.info("pygomas render engine server v. 0.2.0")
        except Exception as e:
            logger.error("EXCEPTION IN WELCOME MESSAGE")
            logger.error(str(e))

        while True:
            try:
                size_of_msg = await reader.readexactly(4)
            except (asyncio.IncompleteReadError, ConnectionError):
                # EOF: the render went away. (Looping on b"" here used to spin forever.)
                logger.info("Render closed the connection")
                return
            size_of_msg = struct.unpack(">I", size_of_msg)[0]
            logger.debug("Got size " + str(size_of_msg))

            data = bytes()
            while len(data) < size_of_msg:
                packet = await reader.read(size_of_msg - len(data))
                if not packet:
                    break
                data += packet

            if len(data) == 0:
                logger.info("Received no data")
                # exit loop and disconnect
                return

            data = msgpack.unpackb(data, raw=False, strict_map_key=False)

            logger.info("Client says:" + str(data))
            if data[Msg.TYPE] == TCP.COM:
                if data[Msg.BODY] == Msg.READY:
                    logger.info("Server: Connection Accepted")
                    self.send_msg_to_render_engine(task, TCP.COM, Msg.ACCEPT)
                    self.send_msg_to_render_engine(task, TCP.MAP, self.map_name)
                    logger.info("Sending: NAME: " + self.map_name)

                    self.clients[task] = (reader, writer, True)

                elif data[Msg.BODY] == Msg.QUIT:
                    logger.info("Server: Client quitted")
                    self.send_msg_to_render_engine(
                        task, TCP.COM, "Server: Connection Closed"
                    )
                    return
                else:
                    # Close connection
                    logger.info("Socket closed, closing connection.")
                    return

            elif data[Msg.TYPE] == TCP.MAP:
                logger.info("Server: Client requested mapname")
                self.send_msg_to_render_engine(task, TCP.MAP, self.map_name)
                self.clients[task] = (reader, writer, True)

    def send_msg_to_render_engine(self, task, msg_type, msg):
        writer = None
        for k, v in self.clients.items():
            if k == task:
                writer = v[1]
                break
        if writer is None:
            logger.info("Connection for {task} not found".format(task=task))
            return

        try:
            writer.write(encode(msg_type, msg))
        except Exception as e:
            logger.error("EXCEPTION IN SENDMSGTORE: {}".format(e))
