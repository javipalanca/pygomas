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

All agents communicate via XMPP (SPADE). An XMPP server must be running (`spade run --host
localhost` on SPADE 4; Prosody/Openfire were used with SPADE 3).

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
tests/              mostly LEGACY (imports old jgomas modules) – do not trust as a safety net
```

## Commands

```bash
pip install -e .                       # dev install (setup.py, requirements.txt pinned)
spade run --host localhost --memory    # SPADE 4 XMPP server (domain MUST match the JIDs)
pygomas manager -np 6 -m map_01 -t 120 -v
pygomas run -g game.json -v            # `pygomas help run` prints a sample game.json
pygomas render                         # pygame viewer; --text for curses
```

There is no working automated test suite yet. To validate a change that touches agents or
messaging, run a short real game (manager + run with 2–3 troops per team, `-t 20`) and check
the logs for tracebacks / "No behaviour matched" and that `pygomas_stats.txt` is written.

## Conventions

- Python, asyncio, SPADE behaviours. Format with **black**; keep imports grouped std/3rd/local.
- Never hard-code protocol strings: add them to `ontology.py` enums. Use
  `str(Performative.X)` in `set_metadata` (SPADE requires `str`).
- Logging with **loguru** (`from loguru import logger`), never `print`.
- Methods in `BDITroop` documented as "very useful to overload" are the public extension API
  used by students; keep their names and signatures stable. Same for ASL internal actions
  (`.goto`, `.shoot`, `.get_medics`, `.create_control_points`, …) and belief names.
- `AbstractAgent.name` returns the **full JID string** (overrides SPADE's localpart `name`).
- Git flow: work on `develop`; releases go through `release/x.y.z` branches; update
  `HISTORY.rst` and bump the version in `setup.py`, `setup.cfg`, `pygomas/__init__.py` together.

## Gotchas

- An exception inside a `CyclicBehaviour.run` kills that behaviour silently-ish: later
  messages show up as "No behaviour matched". Look for the first traceback.
- An exception inside an ASL internal action kills the whole BDI behaviour of that troop.
- `60.log` (26 MB) is tracked by mistake; don't add more large logs/replays.
- `pygomas_stats.txt` is written to the CWD of the manager process.
