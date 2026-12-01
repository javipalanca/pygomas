"""Request/response throughput between SPADE agents in two processes (no pygomas logic).

Mimics troops -> manager DATA traffic: K clients send a message and wait for the reply.

    uv run python benchmarks/bench_xmpp.py --clients 10 --seconds 10 [--embedded]
"""

import argparse
import asyncio
import statistics
import subprocess
import sys
import time

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour
from spade.message import Message
from spade.template import Template


class Echo(Agent):
    async def setup(self):
        class Reply(CyclicBehaviour):
            async def run(self):
                msg = await self.receive(timeout=10)
                if msg:
                    reply = msg.make_reply()
                    reply.body = msg.body
                    await self.send(reply)

        self.add_behaviour(Reply())


class Client(Agent):
    def __init__(self, *args, seconds, **kw):
        super().__init__(*args, **kw)
        self.seconds = seconds
        self.latencies = []

    async def setup(self):
        agent = self

        class Ping(CyclicBehaviour):
            async def run(self):
                end = time.monotonic() + agent.seconds
                while time.monotonic() < end:
                    t = time.monotonic()
                    await self.send(Message(to="echo@localhost", body="x" * 300))
                    if await self.receive(timeout=5) is None:
                        print("timeout", flush=True)
                        continue
                    agent.latencies.append(time.monotonic() - t)
                self.kill()

        self.add_behaviour(Ping(), Template())


def run_echo(embedded):
    async def main():
        echo = Echo("echo@localhost", "x")
        await echo.start()
        print("READY", flush=True)
        await spade.wait_until_finished(echo)

    spade.run(main(), embedded_xmpp_server=embedded)


def run_clients(k, seconds):
    async def main():
        clients = [Client(f"c{i}@localhost", "x", seconds=seconds) for i in range(k)]
        await asyncio.gather(*(c.start() for c in clients))
        await asyncio.sleep(seconds + 1)
        lat = [x for c in clients for x in c.latencies]
        n = len(lat)
        print(
            f"clients={k:3}  round-trips/s={n / seconds:7.0f}  per client={n / seconds / k:6.1f}/s"
            f"  latency median={1000 * statistics.median(lat):6.1f} ms"
            f"  p95={1000 * sorted(lat)[int(0.95 * n)]:6.1f} ms"
        )
        await asyncio.gather(*(c.stop() for c in clients))

    spade.run(main())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", default="driver")
    ap.add_argument("--clients", type=int, nargs="+", default=[1, 10, 30])
    ap.add_argument("--seconds", type=int, default=8)
    ap.add_argument("--embedded", action="store_true")
    o = ap.parse_args()
    if o.role == "echo":
        run_echo(o.embedded)
    elif o.role == "clients":
        run_clients(o.clients[0], o.seconds)
    else:
        server = None
        if not o.embedded:
            server = subprocess.Popen(
                ["spade", "run", "--host", "localhost", "--memory"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
            time.sleep(3)
        echo = subprocess.Popen(
            [sys.executable, __file__, "--role", "echo"] + (["--embedded"] if o.embedded else []),
            stdout=subprocess.PIPE, text=True,
        )
        while "READY" not in echo.stdout.readline():
            pass
        for k in o.clients:
            subprocess.run(
                [sys.executable, __file__, "--role", "clients", "--clients", str(k),
                 "--seconds", str(o.seconds)]
            )
        echo.kill()
        if server:
            import os, signal  # noqa: E401
            os.killpg(server.pid, signal.SIGKILL)
