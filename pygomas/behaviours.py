"""SPADE behaviours that survive exceptions.

SPADE kills a behaviour as soon as its ``run()`` raises, so a single bad message (e.g. a
``KeyError`` in the manager) silently stops that behaviour for the rest of the game: later
messages only show up as "No behaviour matched". The behaviours exported here log the
exception with its traceback and keep running. pygomas code should import behaviours from
this module instead of ``spade.behaviour``.
"""

import asyncio
import functools

import agentspeak as asp
from loguru import logger
from spade import behaviour as spade_behaviour
from spade_bdi.bdi_behaviour import BDIBehaviour

__all__ = [
    "CyclicBehaviour",
    "PeriodicBehaviour",
    "OneShotBehaviour",
    "TimeoutBehaviour",
    "ResilientBDIBehaviour",
]


def _owner(behaviour):
    agent = getattr(behaviour, "agent", None)
    return getattr(agent, "name", "?")


class _Resilient:
    """Wraps the ``run`` coroutine of every subclass so exceptions are logged, not fatal.

    Also: a pygomas behaviour **without a template receives no messages**. SPADE delivers
    every incoming message to every behaviour whose template matches, and "no template"
    matches everything, so periodic behaviours that never call ``receive()`` used to
    accumulate every message of the agent (plus one asyncio task per message) all game long.
    """

    def match(self, message):
        return self.template is not None and self.template.match(message)

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        run = cls.__dict__.get("run")
        if run is None or getattr(run, "_pygomas_resilient", False):
            return

        @functools.wraps(run)
        async def resilient_run(self, *args, **kw):
            try:
                return await run(self, *args, **kw)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "[{}] {} raised an exception; the behaviour keeps running",
                    _owner(self),
                    type(self).__name__,
                )

        resilient_run._pygomas_resilient = True
        cls.run = resilient_run


class CyclicBehaviour(_Resilient, spade_behaviour.CyclicBehaviour):
    pass


class PeriodicBehaviour(_Resilient, spade_behaviour.PeriodicBehaviour):
    pass


# One-shot behaviours end anyway; they are wrapped for uniform logging only.
class OneShotBehaviour(_Resilient, spade_behaviour.OneShotBehaviour):
    pass


class TimeoutBehaviour(_Resilient, spade_behaviour.TimeoutBehaviour):
    pass


class ResilientBDIBehaviour(BDIBehaviour):
    """BDI reasoning cycle that survives plan failures.

    agentspeak raises from ``step()`` on *any* plan failure: a Python exception in an internal
    action, an action that fails, a test goal (``?belief``) with no match... spade-bdi lets that
    exception kill the whole BDI behaviour, so the troop stops reasoning for the rest of the
    game. Here the failed intention is dropped (as in Jason) and the agent goes on.
    """

    # Longest nap when idle; events (beliefs, messages) wake the cycle up immediately.
    IDLE_MAX_SLEEP = 0.1

    def __init__(self):
        super().__init__()
        self._wakeup = asyncio.Event()

    def wake(self):
        """Something happened (belief change, message...): run the reasoning cycle now."""
        self._wakeup.set()

    def set_belief(self, name, *args):
        super().set_belief(name, *args)
        self.wake()

    def remove_belief(self, name, *args):
        super().remove_belief(name, *args)
        self.wake()

    async def enqueue(self, message):
        await super().enqueue(message)
        self.wake()

    async def run(self):
        await self._reason()
        if self.agent.bdi_enabled and self._idle():
            await self._sleep()

    def _idle(self):
        """No pending events or messages and no intention that can make progress now."""
        if self.agent.bdi_intention_buffer or self.mailbox_size():
            return False
        env = self.agent.bdi_env
        for stack in self.agent.bdi_agent.intentions:
            if stack and (stack[-1].waiter is None or stack[-1].waiter.poll(env)):
                return False
        return True

    async def _sleep(self):
        # spade-bdi's cycle never awaits, so an idle troop used to call step() thousands of
        # times per second. Sleep until woken up or until the next `.wait(ms)` deadline.
        timeout = self.IDLE_MAX_SLEEP
        deadline = self.agent.bdi_agent.shortest_deadline()
        if deadline is not None:
            timeout = max(0.0, min(timeout, deadline - self.agent.bdi_env.time()))
        self._wakeup.clear()
        try:
            await asyncio.wait_for(self._wakeup.wait(), timeout)
        except asyncio.TimeoutError:
            pass

    async def _reason(self):
        buffer = self.agent.bdi_intention_buffer
        head = buffer[0] if buffer else None
        try:
            await super().run()
        except asyncio.CancelledError:
            raise
        except (asp.AslError, asp.AggregatedError) as exc:
            logger.warning("[{}] plan failure, intention dropped: {}", _owner(self), exc)
            self._drop_failed_event(head)
        except Exception:
            logger.exception("[{}] error in the BDI reasoning cycle", _owner(self))
            self._drop_failed_event(head)

    def _drop_failed_event(self, head):
        # If the failure happened while delivering a buffered event (it is still at the head of
        # the buffer), drop it; otherwise it would be retried, and fail, on every cycle.
        # Events added during this cycle (e.g. beliefs set by actions) are different objects.
        buffer = self.agent.bdi_intention_buffer
        if head is not None and buffer and buffer[0] is head:
            buffer.popleft()
