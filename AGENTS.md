# AGENTS.md

Guidance for AI coding agents (and humans) working on **pygomas** — a capture-the-flag
game where teams of BDI agents (AgentSpeak/ASL) fight, built on the SPADE multi-agent platform.

Read `MEMORY.md` first for the current state of the project and decisions in flight.

## Architecture in one minute

Three kinds of OS processes talk to each other:

1. **Manager process** (`pygomas manager`): `Manager` agent (game referee, physics, line of
   sight, shots, packs, end-of-game) + `ServiceAgent` (yellow pages: who offers medic/ammo/
   backup per team) + `ObjectivePack` agent (the flag) + a TCP render server (`server.py`,
   port 8001, length-prefixed msgpack).
2. **Troops process** (`pygomas run -g game.json`): one `BDITroop` subclass per player
   (`BDISoldier`, `BDIMedic`, `BDIFieldOp`, or user classes loaded via `"rank": "module.Class"`).
   Medic/ammo packs they drop are plain objects owned by the manager (`drop_packs` sends one
   `pack`/`CREATE` message each; they expire after 25 s). All troops of a process share one
   CPU core: big games can be split across several `pygomas run` processes.
3. **Render** (`pygomas render | dump | replay`): pygame or curses client of the TCP server.

All agents communicate via XMPP (SPADE 4, slixmpp). An XMPP server is needed: either
`pygomas manager --embedded-xmpp-server` (domain `localhost`) or `spade run --host <domain>`.
The server domain **must equal** the JID domain or messages are silently lost.

Message protocol: metadata key `"performative"` selects the behaviour (see
`ontology.Performative`), body is JSON whose keys come from `ontology.Action` / `Belief`.
After the manager's `INIT` (which carries the map and `data_hz`), each troop sends `DATA` at
`data_hz` (default 20) with at most one request in flight (retried after 1 s);
`PerceptionBehaviour` handles the reply (packs taken + objects in FOV), which
`update_fov_beliefs` turns into `enemies_in_fov`/`friends_in_fov`/`packs_in_fov` beliefs,
replacing the previous set. The render server pushes one frame per `--fps` tick; the wire
format must not change (the Unity viewer, which we cannot modify, speaks it).

## Layout

```
pygomas/
  cli.py            click entry point (manager, run, render, dump, replay, help)
  manager.py        Manager agent (largest file; game logic lives here)
  server.py         TCP render server + TCP/Msg IntEnums
  ontology.py       StrEnums: Action, Performative, Service, Belief  ← protocol vocabulary
  config.py         constants (teams, max health/ammo…) and map data path
  map.py, stats.py  terrain map loading, end-of-game statistics
  agents/           agent.py (AbstractAgent mixin), service.py, bditroop.py (+ soldier/medic/fieldop)
  packs/            Pack agents: medic, ammo, objective (flag)
  ASL/              default AgentSpeak behaviour per rank
  algorithms/       jps.py (used), a_star.py
  behaviours.py     exception-safe SPADE behaviours + ResilientBDIBehaviour (use these)
  render/           renderlite.py (pygame-ce), textviewer.py (curses)
  maps/, assets/    game data shipped with the package
docs/               Sphinx docs (usage.rst is the student manual) + migration_spade4.md
tests/              pytest: unit tests + test_integration.py (real game, marker `integration`);
                    legacy_*.py are frozen copies of old code used as oracles
benchmarks/         bench_look.py, bench_xmpp.py, profile_game.py: measure before/after
pyproject.toml      single source of metadata, deps and version; uv.lock pins everything
.github/workflows/  CI: ruff + pytest on 3.10–3.13 (+ win/mac) + integration game
```

## Commands

The project is managed with **uv** (Python ≥3.10). Never edit dependencies by hand without
running `uv lock`; commit `uv.lock`.

```bash
uv sync                                 # .venv with runtime + dev deps
uv run pytest                           # unit tests (fast)
uv run pytest -m integration            # real game: embedded XMPP + manager + troops + dump
uv run ruff check pygomas tests         # lint
uv run --python 3.10 pytest             # check the oldest supported Python
uv add <pkg> / uv add --group dev <pkg> # add dependencies
uv version --bump patch                 # bump version (pyproject.toml only)

uv run pygomas manager --embedded-xmpp-server -np 6 -m map_arena -t 60 -v
uv run pygomas run -g game.json -v      # `pygomas help run` prints a sample game.json
uv run pygomas render                   # pygame viewer; --text for curses
```

Performance work: measure with `uv run python benchmarks/profile_game.py --troops 60 --time 30
--no-profile` (and without `--no-profile` for hot spots) before and after; see
`docs/performance_proposal.md` for the baseline numbers.

Any change touching agents, messaging or the manager must pass `pytest -m integration`
(it fails on any traceback or "No behaviour matched" in the logs). `map_arena` is the map
where teams meet quickly (shots, deaths, packs, flag).

## Conventions

- Python, asyncio, SPADE behaviours. Format with **black**; keep imports grouped std/3rd/local.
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
- SPADE delivers each message to **every** behaviour whose template matches, and "no
  template" matches everything. pygomas behaviours without a template receive nothing; give a
  template to any behaviour that calls `receive()`.
- Never block the event loop: one process runs many agents, so a 50 ms synchronous call
  stalls all of them (that is why maps are cached per process and JPS was optimised).
  Maps (`TerrainMap.load_cached`) are shared and read-only (numpy arrays are not writeable).
- The BDI cycle (`ResilientBDIBehaviour`) sleeps when idle and is woken by `set_belief`,
  `remove_belief`, messages or `wake()`. If you push events into `bdi_intention_buffer`
  directly, call `self.bdi.wake()`.
- Plain spade-bdi's BDI behaviour dies on *any* plan failure (failed `?belief`, failing or
  crashing internal action). `BDITroop` swaps in `ResilientBDIBehaviour`, which drops the
  failed intention and goes on (Jason semantics).
- `import pygame` does not load `pygame.gfxdraw`; keep the explicit import in the renders
  (ruff's unused-import fix removed it once and broke drawing).
- `spade.run(..., embedded_xmpp_server=True)` wipes loguru sinks; `cli.set_verbosity` is
  re-applied inside `main()` for that reason.
- The embedded XMPP server always takes ports 5222/5269; the integration test fails fast if
  they are busy and uses a random port for the render server.
- Python 3.14 is blocked only by spade 4.1.4's `Requires-Python <=3.14` (pip reads it as
  3.14.0); lift our `<3.14` cap once SPADE publishes `<3.15`.
- Optimised hot code (`Manager.intersect_with_walls`, `get_objects_in_field_of_view`,
  `JPSAlgorithm.jump`) must keep returning exactly what the old code did:
  `tests/test_vision.py` and `tests/test_pathfinding.py` compare against `tests/legacy_*.py`.
- Don't commit logs/replays (`*.log` is ignored).
