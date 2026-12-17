"""SPADE behaviours that survive exceptions.

SPADE kills a behaviour as soon as its ``run()`` raises, so a single bad message (e.g. a
``KeyError`` in the manager) silently stops that behaviour for the rest of the game: later
messages only show up as "No behaviour matched". The behaviours exported here log the
exception with its traceback and keep running. pygomas code should import behaviours from
this module instead of ``spade.behaviour``.
"""

import asyncio
import functools

from loguru import logger
from spade import behaviour as spade_behaviour
from spade_bdi.bdi_behaviour import BDIBehaviour

__all__ = [
    "CyclicBehaviour",
    "PeriodicBehaviour",
    "OneShotBehaviour",
    "TimeoutBehaviour",
]


def _owner(behaviour):
    agent = getattr(behaviour, "agent", None)
    return getattr(agent, "name", "?")


class _Resilient:
    """Wraps the ``run`` coroutine of every subclass so exceptions are logged, not fatal."""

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


# Kept for code that imported it: since spade-bdi 0.4 the BDI behaviour itself drops a
# failed intention and goes on reasoning (it used to die on any plan failure).
ResilientBDIBehaviour = BDIBehaviour
