"""The game itself, without agents: state, rules and game modes.

The manager agent only translates messages into commands for the :class:`GameWorld` and
its perceptions back into messages; everything that decides what happens in a match lives
here and can be tested without XMPP.
"""

from .events import Event
from .modes import CaptureTheFlag, GameMode
from .rules import Rules
from .world import GameObject, GameWorld, TroopState

__all__ = [
    "CaptureTheFlag",
    "Event",
    "GameMode",
    "GameObject",
    "GameWorld",
    "Rules",
    "TroopState",
]
