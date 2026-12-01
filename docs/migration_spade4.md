# Migration plan: SPADE 3.3 → SPADE 4.x

Status: **implemented in 0.6.0** (2026-12-01). Written against pygomas 0.5.1; each phase below
is annotated with what was actually done. Open items are listed in §7.

## 1. Where we are and where we go

| Package      | Current (pinned) | Target       | Notes |
|--------------|------------------|--------------|-------|
| spade        | 3.3.2 (aioxmpp)  | **4.1.4**    | XMPP stack moved to `slixmpp`; ships its own XMPP server (`pyjabber`); Python 3.10–3.14; uvloop by default on Linux/macOS |
| spade_bdi    | 0.3.1            | **0.3.4**    | Same public API (`BDIAgent`, `add_custom_actions`, `bdi.set_belief`, `pause_bdi/resume_bdi`) |
| agentspeak   | (transitive)     | 0.2.2        | `actions.add`, `actions.add_function`, `asp.grounded` unchanged |
| Python       | 3.6/3.7 classifiers, 3.9 in docs | **3.10 – 3.13** | 3.14 once pygame/numpy wheels are confirmed |

## 2. What actually breaks (verified)

A throw-away venv with SPADE 4.1.4 + spade_bdi 0.3.4 on Python 3.13 was used to run
(a) an in-process game with `embedded_xmpp_server=True` and (b) the real distributed setup
(`spade run` + `pygomas manager` + `pygomas run`, 6 troops, map_01).
With the fixes B1–B4 applied both games ran to the end (`GAME FINISHED`, statistics written,
all troops said `Bye!`) with zero tracebacks.

| #  | Where | Problem under SPADE 4 | Fix |
|----|-------|-----------------------|-----|
| B1 | `agents/service.py` (6×) | `msg.sender.bare()` → slixmpp `JID.bare` is a **property** (str). `TypeError` kills `RegisterServiceBehaviour` / `DeregisterAgentBehaviour`; every later message is dropped ("No behaviour matched"), so no service ever gets registered. | `msg.sender.bare` |
| B2 | `agents/bditroop.py` (2×), `bdimedic.py`, `bdifieldop.py` | `self.jid.localpart` does not exist in slixmpp. Crashes `.create_control_points` and `.goto` (inside the BDI behaviour → whole BDI loop dies) and medic/ammo pack creation. | `self.jid.local` |
| B3 | `cli.py` (`manager`, `run`) | `spade.run(coro)` stops **all** agents as soon as `coro` returns. Both commands start the agents and exit immediately. | `await spade.wait_until_finished(agents)` after starting them |
| B4 | XMPP server / docs | Prosody/Openfire no longer needed: `spade run` starts `pyjabber`. **Its `--host` must equal the JID domain** (`spade run --host localhost`); with the default `0.0.0.0` the server tries s2s routing and messages are silently lost (manager waits forever for troops). | Document it; optionally add an embedded-server flag (see §4) |
| B5 | `cli.py:set_verbosity` | Logger names `aioxmpp`, `aioopenssl`, `aiosasl` are gone. | Use `slixmpp`, `pyjabber`, `spade` |
| B6 | `requirements.txt` | `numpy==1.26.2`, `pygame==2.5.2` have no wheels for 3.13; `loguru==0.2.5` is from 2019; `pqdict` is unused; `strenum` is stdlib (`enum.StrEnum`) from 3.11. | See §3 Phase 1 |

Things checked that **do not** need changes: `Agent.__init__(jid, password)`, `start(auto_register=)`,
`setup()`, `add_behaviour(b, template)`, `Template.set_metadata`, `Message.set_metadata` (StrEnum
values are `str`, so OK), `make_reply`, `receive(timeout=)`, `PeriodicBehaviour(period=0)`,
`TimeoutBehaviour(start_at=datetime.now()+…)`, `behaviour.join(timeout=)`, `is_alive()`,
`asyncio.start_server` under uvloop (render server works).

## 3. Phased plan

### Phase 0 – housekeeping ✅
- Untrack `60.log` (26 MB replay committed by mistake; `*.log` is already in `.gitignore`).
  Move it to a release asset or `examples/` (compressed) if it is still wanted.
  *Done: untracked with `git rm --cached` (still in history; not re-published anywhere).*
- Delete legacy tests that import the old Java-port modules (`jgomas.*`, `pygomas.pygomas`).

### Phase 1 – packaging & dependencies ✅ (with uv)
- Replace `setup.py` + `setup.cfg` + `requirements*.txt` with a single `pyproject.toml`
  (setuptools backend; `[project.scripts] pygomas = "pygomas.cli:cli"`; package data for
  `ASL/`, `maps/`, `assets/`).
- Runtime deps (lower bounds, not exact pins):
  `spade>=4.1.4,<5`, `spade_bdi>=0.3.4`, `numpy>=2`, `loguru>=0.7`, `click>=8.1`,
  `pygame>=2.6`, `msgpack>=1.0`, `strenum; python_version<'3.11'`. Drop `pqdict`.
- `ontology.py`: `try: from enum import StrEnum except ImportError: from strenum import StrEnum`.
- Dev extras: `pytest`, `pytest-asyncio`, `ruff` (or black + flake8), `coverage`.
- Replace `bumpversion` (unmaintained) with `bump-my-version` or a single-sourced version.

*Done:* `pyproject.toml` with **hatchling** backend, managed by **uv** (`uv.lock` committed,
`[dependency-groups]` `dev` and `docs`, `uv sync` / `uv run`). Version lives only in
`pyproject.toml` (`uv version --bump …`); `pygomas.__version__` reads it via
`importlib.metadata`. Linter: ruff (`E9`, `F`; `F841` ignored for now). Makefile targets
call uv.

### Phase 2 – code compatibility ✅
- B1, B2, B3, B5 from the table above.
- `server.py`: `asyncio.Task(...)` → `asyncio.create_task(...)`.

### Phase 3 – XMPP server UX ✅ (except `--xmpp-port`)
- Add `--embedded-xmpp-server` (default off) to `pygomas manager`, mapping to
  `spade.run(main, embedded_xmpp_server=True)`. Caveat: SPADE calls `loguru.logger.remove()`
  when starting the embedded server, so `set_verbosity()` must be re-applied inside `main()`.
  Note the embedded server is created with domain `localhost`, so it only serves
  `*@localhost` JIDs; any other domain (e.g. troops on other machines) needs a standalone
  `spade run --host <domain>`.
- Optionally expose `--xmpp-port` (SPADE 4 `Agent(..., port=)`). *Not done: needs plumbing
  through Manager, ServiceAgent, packs and troops.*
- *Done as well:* CLI/sample defaults changed from `127.0.0.1` to `localhost`; the flag refuses
  JIDs outside `@localhost`; pyjabber's loguru output is hidden below `-vvvv`.
- Rewrite the "Install or use a XMPP server" section of `docs/usage.rst` (Prosody/Openfire,
  Anaconda + Python 3.9) and the README quick-start: `spade run --host localhost`.

### Phase 4 – tests ✅
- Unit tests without XMPP: `Vector3D`, `Mobile`, `TerrainMap.load_map`, path finding
  (`jps`, `a_star`), `ServiceAgent.register/get/deregister_service`, `Manager.shoot/look`
  with fake agents.
- One integration test (marked `slow`) that reproduces the verified smoke test: embedded
  server, manager + 2 troops per team, `match_time≈10`, asserts game finished and
  `pygomas_stats.txt` written.

### Phase 5 – CI & release ✅ (release itself pending)
- GitHub Actions matrix 3.10–3.13 (lint + unit; integration on one version). Remove
  `tox.ini` py36 / Travis badge.
- Release **0.6.0** (breaking: Python ≥3.10, SPADE 4) with a HISTORY entry.
  *Version bumped and HISTORY written; tagging/publishing left to the maintainer.*

## 4. Pre-existing bugs found on the way — all fixed in 0.6.0
- `Server.stop()` calls `self.server.stop()` → asyncio servers only have `close()`.
- `Manager.inform_game_finished()` iterates render *tasks* and calls
  `send_msg_to_render_engine` on them; the bare `except` hides the `AttributeError`, so
  renders never receive `QUIT`.
- `Manager.stop()` only `del`s the render server; the listening socket is never closed.
- `InformRenderEngineBehaviour`: `all([[...]])` is always `True` (list inside list).
- `print_statistics()` before the match starts reports `time.time() - 0` as duration.
- (found while testing) Render server looped forever on `b""` when a render disconnected.
- (found while testing) The game could be finished twice (timeout + all allied dead…).
- (found while testing) `DATA` from a troop not yet registered raised `KeyError` (logged).

## 5. Risks / to validate
- **Performance**: every medic/ammo pack is its own XMPP agent (connect + in-band register).
  Benchmark `pyjabber` vs Prosody with a 60-agent game before recommending `pyjabber`
  for classes.
- uvloop is now the default loop: watch for differences in the render TCP server.
- Students' custom troops: only those using `jid.localpart` / `sender.bare()` need edits —
  mention it in the changelog.

## 6. Acceptance criteria
- `pip install -e .[dev]` works on 3.10 and 3.13.
- `spade run --host localhost` + `pygomas manager -np 10` + `pygomas run -g game.json`
  finishes a full match (flag captured or timeout) with no tracebacks; `pygomas render`
  shows it and receives `QUIT` at the end.
- Unit + integration tests green in CI.

## 7. Still open after 0.6.0
- `--xmpp-port` option (see Phase 3).
- Performance benchmark of `pyjabber` with ~60 agents (§5).
- Pre-existing bugs found but **not** fixed (behaviour changes for students, discuss first):
  - A troop spawning on a base cell next to a wall gets no path from JPS (that cell is an
    obstacle in `cost_terrain`), so `.goto` silently does nothing. `generate_spawn_position`
    should pick cells walkable in `cost_terrain`.
  - The match timer starts when the manager starts, not when all troops have joined.
  - `Mobile.calculate_new_destination` has `min`/`max` swapped (always returns the map edge)
    and `generate_escape_position` ignores its return value.
  - `Vector3D.__len__` returns a float, so `len(v)` raises `TypeError`.
- Lint debt: unused locals (`F841`) in renders/manager; code is not fully black/ruff-formatted.
