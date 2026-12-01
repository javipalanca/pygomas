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
   Medic/ammo packs they drop are **separate SPADE agents** started in this process.
3. **Render** (`pygomas render | dump | replay`): pygame or curses client of the TCP server.

All agents communicate via XMPP (SPADE 4, slixmpp). An XMPP server is needed: either
`pygomas manager --embedded-xmpp-server` (domain `localhost`) or `spade run --host <domain>`.
The server domain **must equal** the JID domain or messages are silently lost.

Message protocol: metadata key `"performative"` selects the behaviour (see
`ontology.Performative`), body is JSON whose keys come from `ontology.Action` / `Belief`.
Troops send `DATA` every 50 ms to the manager, which answers with packs taken + objects in FOV;
those become BDI beliefs (`enemies_in_fov`, `friends_in_fov`, `packs_in_fov`, …).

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
  render/           renderlite.py (pygame), textviewer.py (curses)
  maps/, assets/    game data shipped with the package
docs/               Sphinx docs (usage.rst is the student manual) + migration_spade4.md
tests/              pytest: unit tests + test_integration.py (real game, marker `integration`)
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

- An exception inside a `CyclicBehaviour.run` kills that behaviour silently-ish: later
  messages show up as "No behaviour matched". Look for the first traceback.
- An exception inside an ASL internal action kills the whole BDI behaviour of that troop.
- Don't commit logs/replays (`*.log` is ignored; `60.log` was untracked in 0.6.0).
- `spade.run(..., embedded_xmpp_server=True)` wipes loguru sinks; `cli.set_verbosity` is
  re-applied inside `main()` for that reason.
- Integration test and the embedded server use ports 5222, 5269, 9090 and 8001.
- `pygomas_stats.txt` is written to the CWD of the manager process.
