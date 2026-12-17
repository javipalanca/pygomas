# AGENTS.md

Guidance for AI coding agents (and humans) working on **pygomas** — a capture-the-flag
game where teams of BDI agents (AgentSpeak/ASL) fight, built on the SPADE multi-agent platform.

Read `MEMORY.md` first for the current state of the project and decisions in flight.

## Architecture in one minute

Three kinds of OS processes talk to each other:

1. **Manager process** (`pygomas manager`): the `Manager` agent is the **referee**: it owns a
   `GameWorld` (`pygomas/game/`: state, `Rules`, `GameMode`) and runs it at a fixed tick
   (20/s); + `ServiceAgent` (yellow pages: who offers medic/ammo/backup per team) + a TCP
   render server (`server.py`, port 8001, length-prefixed msgpack) + the web viewer
   (`pygomas/web/`, aiohttp, port 8002) + an optional replay file (`--replay`).
2. **Troops process** (`pygomas run -g game.json`): one `BDITroop` subclass per player
   (`BDISoldier`, `BDIMedic`, `BDIFieldOp`, or user classes loaded via `"rank": "module.Class"`).
   A troop is a BDI mind: it sends **commands** and mirrors its body from **perceptions**.
3. **Viewers**: a browser on the web viewer (main one; `pygomas replay FILE` serves a replay
   file), or `pygomas render | dump | replay --log`: pygame or curses clients of the TCP server.

All agents communicate via XMPP (SPADE 4, slixmpp). An XMPP server is needed: either
`pygomas manager --embedded-xmpp-server` (domain `localhost`) or `spade run --host <domain>`.
The server domain **must equal** the JID domain or messages are silently lost.

Message protocol (v2, 0.7.0): metadata key `"performative"` selects the behaviour (see
`ontology.Performative`). Troop → manager: `init` (repeated until the match starts),
`command` (`{"cmd": goto|stop|look_at|turn|shoot|drop, ...}`). Manager → troop: `init` (map),
`objective` (mode beliefs + first perception), `perception` (10/s: body, fov, events), `game`,
`inspect` (the web viewer wants the troop's mind; the troop answers `inspection` on the same
thread: `agents/inspection.py`, traced only while someone looks).
Viewer-only events (`replay.VIEWER_EVENTS`) include `route` (the path of each `goto`).
The manager never trusts a troop's position/health/ammo: only the world changes them.
Design and plan: `docs/architecture.md`.

## Layout

```
pygomas/
  cli.py            click entry point (manager, run, render, dump, replay, help)
  manager.py        Manager agent: XMPP adapter of the GameWorld (tick, commands, perceptions)
  game/             world.py (GameWorld: state + rules), rules.py, modes.py (CaptureTheFlag), events.py,
                    replay.py (replay files: header + frames + result, gzip JSON lines),
                    results.py (results JSON of a match)
  tournament.py     pygomas tournament: schedule, one process pair per match, ranking
  web/              viewer.py (aiohttp: page, /ws live frames, /api/replay) + static/ (canvas JS, no build step)
  server.py         TCP render server + TCP/Msg IntEnums (127.0.0.1 by default, size limits)
  protocol.py       parse_body / sent_by / bare / REPLY_TIMEOUT: safe message handling
  ontology.py       StrEnums: Action, Performative, Service, Belief  ← protocol vocabulary
  config.py         constants (teams, max health/ammo…) and map data path
  map.py, stats.py  terrain map loading, end-of-game statistics
  agents/           agent.py (AbstractAgent mixin), service.py, bditroop.py (+ soldier/medic/fieldop)
  packs/            pack constants only (packs and the flag are world objects)
  ASL/              default AgentSpeak behaviour per rank
  algorithms/       jps.py (used), a_star.py
  behaviours.py     exception-safe SPADE behaviours (use these)
  render/           renderlite.py (pygame-ce), textviewer.py (curses)
  maps/, assets/    game data shipped with the package
docs/               Sphinx docs (usage.rst is the student manual) + migration_spade4.md
benchmarks/         bench_game.py: real games with 10/30/60 troops, CPU, tick cost, game pace
tests/              pytest: unit tests + test_integration.py (real game, marker `integration`)
pyproject.toml      single source of metadata, deps and version; uv.lock pins everything
.github/workflows/  CI: ruff + pytest on 3.11–3.14 (+ win/mac) + integration game
```

## Commands

The project is managed with **uv** (Python ≥3.11). Never edit dependencies by hand without
running `uv lock`; commit `uv.lock`.

```bash
uv sync                                 # .venv with runtime + dev deps
uv run pytest                           # unit tests (fast)
uv run pytest -m integration            # real game: embedded XMPP + manager + troops + dump
uv run ruff check pygomas tests         # lint
uv run --python 3.11 pytest             # check the oldest supported Python
uv add <pkg> / uv add --group dev <pkg> # add dependencies
uv version --bump patch                 # bump version (pyproject.toml only)

uv run pygomas manager --embedded-xmpp-server -np 6 -m map_arena -t 60 -v
uv run pygomas run -g game.json -v      # `pygomas help run` prints a sample game.json
uv run pygomas render                   # pygame viewer; --text for curses
```

Any change touching agents, messaging or the manager must pass `pytest -m integration`
(it fails on any traceback or "No behaviour matched" in the logs). `map_arena` is the map
where teams meet quickly (shots, deaths, packs, flag).

## Conventions

- Python, asyncio, SPADE behaviours. Format with **black**; keep imports grouped std/3rd/local.
- Read incoming messages with `pygomas.protocol.parse_body` (invalid → logged, ignored) and
  check the sender with `sent_by` (troops: `self.from_manager(msg)`). Requests that expect an
  answer use their own `thread` and a timeout (`REPLY_TIMEOUT`), never `LONG_RECEIVE_WAIT`.
- Never hard-code protocol strings: add them to `ontology.py` enums. Use
  `str(Performative.X)` in `set_metadata` (SPADE requires `str`).
- Logging with **loguru** (`from loguru import logger`), never `print`.
- Methods in `BDITroop` documented as "very useful to overload" are the public extension API
  used by students; keep their names and signatures stable. Same for ASL internal actions
  (`.goto`, `.shoot`, `.get_medics`, `.create_control_points`, …) and belief names.
- `AbstractAgent.name` returns the **full JID string** (overrides SPADE's localpart `name`).
- SPADE 4 / slixmpp API: `jid.local` (not `localpart`), `msg.sender.bare` is a property,
  `spade.run(coro)` stops all agents when `coro` returns → use `spade.wait_until_finished`.
- Git flow: work on `develop`; releases go through `release/x.y.z` branches; update
  `HISTORY.rst` and bump with `uv version` (the version lives only in `pyproject.toml`).

## Gotchas

- Import behaviours from `pygomas.behaviours`, never from `spade.behaviour`: plain SPADE
  behaviours die on the first exception (later messages show up as "No behaviour matched").
  Ours log the traceback and keep running, so always look for the first traceback.
- Game rules go in `pygomas/game` (world or a `GameMode`), never in the manager or the troops;
  the world has unit tests without XMPP (`tests/test_world.py`).
- A troop's body (`health`, `ammo`, `movement`...) is a read-only mirror: never compute game
  state in `BDITroop`.
- Perceptions with several values (`*_in_fov`): use `BDITroop.perceive(name, values)`, never
  repeated `bdi.set_belief` (spade-bdi ≥0.4 keeps one belief per name and arity).
- Plan failures in a troop's ASL drop the failed intention and the agent goes on (native in
  spade-bdi 0.4; `ResilientBDIBehaviour` is only an alias kept for old imports).
- Troops are created with `trace=False` (no `bdi.*` events); pass `trace=True` to debug them
  with the BDI inspector of SPADE's web interface.
- `import pygame` does not load `pygame.gfxdraw`; keep the explicit import in the renders
  (ruff's unused-import fix removed it once and broke drawing).
- `spade.run(..., embedded_xmpp_server=True)` wipes loguru sinks; `cli.set_verbosity` is
  re-applied inside `main()` for that reason.
- The embedded XMPP server uses 5222/5269 unless `--xmpp-port P` (then P and P+47); the
  integration test uses free ports for XMPP and the render server.
- pyjabber 0.5.2 prints `RuntimeError: Event loop is closed` from
  `StreamAlivenessMonitor.__del__` at exit; the integration test ignores exactly that until the
  fix (PyJabber branch `claude/laughing-rubin-4p0ciu`) is released. Then remove the filter.
- Don't commit logs/replays (`*.log` is ignored).
