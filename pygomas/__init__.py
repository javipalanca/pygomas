import pygomas.utils.sight
import pygomas.agents.service
import pygomas.config
import pygomas.map
import pygomas.agents.agent
import pygomas.server
import pygomas.packs.medicpack

from importlib.metadata import PackageNotFoundError, version as _version

try:
    __version__ = _version("pygomas")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
    __version__ = "0.0.0+unknown"
