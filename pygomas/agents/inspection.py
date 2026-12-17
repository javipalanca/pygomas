"""The mind of a troop, for the web viewer: its BDI state and the trace of its reasoning.

The manager asks a troop (``inspect`` message) when someone looks at it in the web viewer,
and the troop answers (``inspection``) with what SPADE-BDI's inspector shows: beliefs,
intentions (with the ASL line they run), plans (and how many times each one was used)
and the latest steps of its reasoning (plans chosen, goals, actions, beliefs added or
removed by its program).

Tracing costs time in every reasoning cycle, so it is only on while somebody looks at
the troop: it starts with the first request and stops ``TRACE_IDLE`` seconds after the
last one.
"""

import os
import time
from collections import deque

from loguru import logger
from spade_bdi.web import beliefs_info, intentions_info, plans_info

# Seconds without requests before the trace stops
TRACE_IDLE = 10.0
# Steps of the reasoning kept for the viewer
TRACE_SIZE = 300
# Kinds of trace events kept (the rest is noise for the viewer)
TRACE_KINDS = {
    "bdi.plan.selected", "bdi.goal", "bdi.goal.failed", "bdi.intention.finished",
    "bdi.intention.failed", "bdi.action", "bdi.belief.added", "bdi.belief.removed",
}  # fmt: skip
# Beliefs the troop gets from its perceptions change many times per second: the trace
# keeps the ones its own program adds or removes.
MAX_BELIEFS = 400


class MindTracer:
    """Keeps the trace of a troop's reasoning while somebody looks at it."""

    def __init__(self, troop):
        self.troop = troop
        self.events = deque(maxlen=TRACE_SIZE)
        self.seq = 0
        self.last_request = 0.0
        self.on = False

    def _publish(self, kind, **data):
        if kind not in TRACE_KINDS:
            return
        if kind.startswith("bdi.belief") and data.get("source") == "percept":
            return
        self.seq += 1
        data.pop("annotations", None)
        self.events.append({"seq": self.seq, "t": round(self.troop.game_time, 2), "kind": kind[4:], **data})

    def touch(self):
        """A request arrived: trace (from now on) until nobody asks for a while."""
        self.last_request = time.monotonic()
        bdi = self.troop.bdi_agent
        if not self.on and bdi is not None:
            bdi.publish = self._publish
            self.on = True
            logger.debug("{}: tracing its reasoning for the web viewer", self.troop.name)

    def idle(self):
        """Stop tracing if nobody asked for a while."""
        if self.on and time.monotonic() - self.last_request > TRACE_IDLE:
            bdi = self.troop.bdi_agent
            if bdi is not None and getattr(bdi, "publish", None) == self._publish:
                bdi.publish = None
            self.on = False

    def since(self, seq):
        return [e for e in self.events if e["seq"] > seq]


def mind(troop, since=0, plans=True):
    """The BDI state of a troop and the trace after ``since``, as JSON-ready data."""
    tracer = troop.mind_tracer
    tracer.touch()
    bdi = troop.bdi_agent
    state = {
        "troop": troop.jid.local,
        "asl": os.path.basename(troop.asl_file or ""),
        "enabled": bool(troop.bdi_enabled),
        "t": round(troop.game_time, 2),
        "cycles": getattr(bdi, "cycles", 0) if bdi is not None else 0,
        "seq": tracer.seq,
        "trace": tracer.since(since),
        "beliefs": [],
        "intentions": [],
    }
    if bdi is None:
        return state
    beliefs = beliefs_info(bdi)
    state["beliefs"] = [
        {"text": b.get("text") or b.get("belief"), "source": b.get("source")}
        for b in beliefs[:MAX_BELIEFS]
    ]
    state["intentions"] = intentions_info(bdi, troop.asl_source)
    if plans:
        state["plans"] = [
            {k: p.get(k) for k in ("id", "event", "context", "line", "uses", "source")}
            for p in plans_info(bdi)
        ]
    return state
