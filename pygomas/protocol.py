"""Helpers to read the messages of the pygomas protocol safely.

Every handler of an incoming message should go through :func:`parse_body`: a malformed
message (not JSON, not an object, a missing key) is logged and ignored instead of raising
inside a behaviour. :func:`sent_by` checks who sent a message, so that an agent cannot
speak for another one (e.g. a troop reporting the position or the shots of another troop,
or any agent sending damage to a troop).
"""

import json

from loguru import logger
from slixmpp import JID

# Seconds to wait for the answer of a request (service lookups...). Before, troops waited
# ~11 days (LONG_RECEIVE_WAIT) and a lost answer blocked the behaviour for the whole game.
REPLY_TIMEOUT: float = 10.0


def bare(jid) -> str:
    """The bare JID (``name@domain``) of a JID, a string or None, as a string."""
    if jid is None:
        return ""
    if not isinstance(jid, JID):
        jid = JID(str(jid))
    return str(jid.bare)


def sent_by(msg, jid) -> bool:
    """Whether ``msg`` comes from ``jid`` (any resource)."""
    return msg is not None and bare(msg.sender) == bare(jid)


def parse_body(msg, *required, kind=dict):
    """The JSON body of ``msg``, or None (logged) if it is not valid.

    Args:
        msg: the message.
        *required: keys that must be in the body (when it is an object).
        kind: the type the decoded body must have (``dict`` or ``list``).
    """
    try:
        content = json.loads(msg.body)
    except (TypeError, ValueError):
        logger.warning("Ignoring a message from {} that is not JSON: {!r}", msg.sender, msg.body)
        return None
    if not isinstance(content, kind):
        logger.warning("Ignoring a message from {} with an unexpected body: {!r}", msg.sender, msg.body)
        return None
    missing = [key for key in required if key not in content]
    if missing:
        logger.warning("Ignoring a message from {} without {}: {!r}", msg.sender, missing, msg.body)
        return None
    return content


# A seen object travels in a perception as a list with these fields, in this order (a dict
# per object, with its keys and 17-digit floats, made perceptions several times bigger).
SIGHT_FIELDS = ("id", "team", "type", "angle", "distance", "health", "x", "y", "z")


def _r(value, digits):
    return round(value, digits) if isinstance(value, float) else value


def wire_perception(perception):
    """A perception of the world as the manager sends it: compact and rounded."""
    body = {k: [_r(v, 3) for v in value] if isinstance(value, list) and k != "path" else _r(value, 3)
            for k, value in perception["body"].items()}  # fmt: skip
    fov = [
        [s.get("id", 0), s["team"], s["type"], _r(s["angle"], 4), _r(s["distance"], 3),
         s["health"], _r(s["x"], 3), _r(s["y"], 3), _r(s["z"], 3)]  # fmt: skip
        for s in perception["fov"]
    ]
    return dict(perception, body=body, fov=fov)


def sight(entry):
    """A seen object of a perception as a dict (from the list on the wire, or a dict)."""
    if isinstance(entry, dict):
        return entry
    return dict(zip(SIGHT_FIELDS, entry, strict=False))
