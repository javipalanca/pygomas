import importlib
import random

import pygomas.xmpp_speedups as speedups


def test_escape_is_installed_and_gives_the_same_result():
    tostring = importlib.import_module("slixmpp.xmlstream.tostring")
    assert tostring.escape is speedups.escape
    rng = random.Random(1)
    samples = ["", "plain", '{"a":"<b> & \'c\'"}', "&amp; already", "]]>"]
    samples += ["".join(rng.choice("ab&<>'\" é{}:,") for _ in range(200)) for _ in range(50)]
    for text in samples:
        assert speedups.escape(text) == speedups._original_escape(text)
        assert speedups.escape(text, True) == speedups._original_escape(text, True)
