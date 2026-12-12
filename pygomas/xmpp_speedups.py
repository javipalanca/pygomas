"""Faster XML escaping for slixmpp (SPADE's XMPP library).

slixmpp escapes the text of every stanza it sends one character at a time, with a
generator: with a few hundred troops, the perceptions of the manager (10 per troop and
second) spent most of its time there. This module replaces that function with one that
gives exactly the same result with ``str.replace``. It is installed when pygomas is
imported; nothing else changes.
"""

import importlib

# (slixmpp.xmlstream.tostring is also the name of a function: get the module itself)
_tostring = importlib.import_module("slixmpp.xmlstream.tostring")

_original_escape = _tostring.escape


def escape(text: str, use_cdata: bool = False) -> str:
    """Same as ``slixmpp.xmlstream.tostring.escape``, much faster for long texts."""
    if use_cdata:
        return _original_escape(text, use_cdata)
    if "&" in text:
        text = text.replace("&", "&amp;")
    if "<" in text:
        text = text.replace("<", "&lt;")
    if ">" in text:
        text = text.replace(">", "&gt;")
    if "'" in text:
        text = text.replace("'", "&apos;")
    if '"' in text:
        text = text.replace('"', "&quot;")
    return text


def install():
    _tostring.escape = escape


install()
