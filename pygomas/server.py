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


# Renders only send small control messages: a bigger length prefix closes the connection
# (it used to be read whole, up to 4 GiB).
MAX_CLIENT_MESSAGE: int = 64 * 1024
# Bytes waiting to be sent to a render (it reads slower than the game runs): above this,
# the agent list frames for that render are dropped until it catches up.
MAX_PENDING_BYTES: int = 4 * 1024 * 1024
DEFAULT_HOST = "127.0.0.1"


class Server(object):
    def __init__(self, map_name, port=8001, host=DEFAULT_HOST):
        """Render server.

        Args:
            map_name: name of the map, sent to every render.
            port: TCP port.
            host: address to listen on. Only this machine by default; ``0.0.0.0`` (or
                ``""``) accepts renders from other machines.
        """
        self.clients = {}
        self.map_name = map_name
        self.port = port
        self.host = host
        self.server = None
        self.dropped_frames = 0

    def get_connections(self):
        return self.clients.keys()

    async def start(self):
        self.server = await asyncio.start_server(self.accept_client, self.host or None, self.port)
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
            if size_of_msg == 0 or size_of_msg > MAX_CLIENT_MESSAGE:
                logger.warning("Render sent a message of {} bytes: disconnected".format(size_of_msg))
                return

            try:
                data = await reader.readexactly(size_of_msg)
            except (asyncio.IncompleteReadError, ConnectionError):
                logger.info("Render closed the connection")
                return

            try:
                data = msgpack.unpackb(data, raw=False, strict_map_key=False)
            except Exception as e:
                logger.warning("Render sent data that is not msgpack ({}): disconnected".format(e))
                return
            if not isinstance(data, dict) or Msg.TYPE not in data or Msg.BODY not in data:
                logger.warning("Render sent an unexpected message: disconnected")
                return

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

        transport = getattr(writer, "transport", None)
        if (
            msg_type == TCP.AGL
            and transport is not None
            and transport.get_write_buffer_size() > MAX_PENDING_BYTES
        ):
            # A slow render: skip this frame instead of buffering it without limit.
            self.dropped_frames += 1
            if self.dropped_frames % 100 == 1:
                logger.warning(
                    "A render is too slow: {} frames dropped".format(self.dropped_frames)
                )
            return

        msg_to_send = msgpack.packb(
            {Msg.TYPE: msg_type, Msg.BODY: msg}, use_bin_type=True
        )
        size_of_package = len(msg_to_send)

        try:
            msg = struct.pack(">I", size_of_package) + msg_to_send
            writer.write(msg)
        except Exception as e:
            logger.error("EXCEPTION IN SENDMSGTORE: {}".format(e))
