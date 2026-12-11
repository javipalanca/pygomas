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
