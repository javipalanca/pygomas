# Improvement plan after 0.6.0: stability and speed

Status: **in progress** (2026-12-11). Phases 1 and 2 done; decisions D1 (b), D2 (fix upstream +
temporary test filter) and D3 (yes) taken. Scope: make pygomas stable, safe and fast on top of the
releases published this week (SPADE 4.3.0, SPADE-BDI 0.4.0, SPADE-LLM 0.5.0). New game
features are out of scope for now.

## 1. What the new releases change for pygomas

| Release | Change | Effect on pygomas |
|---------|--------|-------------------|
| SPADE 4.3.0 | `requires-python = ">=3.11, <3.15"` | **3.14 unblocked** (our `<3.14` cap can go); **3.10 dropped**. |
| SPADE 4.3.0 | `spade.start_agents(agents, barrier=True)`, `agent.start(barrier=Barrier(...))` | Troops can start together: removes the "DATA before INIT" race and staggered starts. |
| SPADE 4.3.0 | Event bus, web interface, process view (`spade.run(..., web=9000)`), live logs, OpenTelemetry | Debugging tools for free; must be **off by default** in games (cost, open ports). |
| SPADE 4.3.0 | Ctrl+C with the embedded XMPP server ends cleanly | We can drop workarounds and test clean shutdown. |
| SPADE 4.3.0 | Pulls pyjabber 0.5.2 (was 0.4.5) and slixmpp 1.18 | **Integration test fails**: see §2. |
| SPADE-BDI 0.4.0 | A failed intention is dropped and the agent goes on | Native version of our `ResilientBDIBehaviour`: delete ours. |
| SPADE-BDI 0.4.0 | Idle agents sleep (no busy loop: 50 agents went from a full core to ~1 %) | Big CPU win in the troops process with no code change. |
| SPADE-BDI 0.4.0 | `set_belief()` keeps **only the last value** set in a cycle; new `set_beliefs(name, values)` | **Breaks `*_in_fov`**: see §2. |
| SPADE-BDI 0.4.0 | `bdi.*` events + BDI inspector, `trace=False` disables them | Troops should pass `trace=False` unless debugging. |
| SPADE-BDI 0.4.0 | `reload_asl()`, `step_bdi()`, `AslProgramError` with line numbers | Better errors for students' ASL at load time. |
| SPADE-LLM 0.5.0 | LLM agents, inspector, barrier-started examples | No impact on stability; candidate for future features (LLM troops/commanders). |

## 2. Verified on a throw-away copy (pygomas 0.6.0 + SPADE 4.3.0 + SPADE-BDI 0.4.0, Python 3.13)

- `uv lock` / `uv sync` work with `requires-python = ">=3.11,<3.15"`; the 46 unit tests pass.
- `pytest -m integration` **fails**: the game finishes, but at shutdown pyjabber 0.5.2 prints
  `Task was destroyed but it is pending!` and a traceback from
  `pyjabber/network/StreamAlivenessMonitor.__del__` (cancelling its timeout task after the loop
  is closed). Upstream bug in pyjabber (or in how SPADE closes the embedded server).
- CPU of the same 8-troop, 20 s integration game: 25.8 s user (current deps) → 21.9 s user
  (new deps), ~15 % less with a small game; the gain should grow with the number of troops
  (idle BDI agents no longer spin).
- `DataFromTroopBehaviour` calls `bdi.set_belief(ENEMIES_IN_FOV, idx, ...)` once per visible
  object. With SPADE-BDI 0.4 only the **last** one survives: a troop facing three enemies
  believes it sees one. Same for `friends_in_fov` and `packs_in_fov`. It must use
  `set_beliefs()`. Side effects to decide (see §4, D1):
  - with `set_beliefs`, unchanged beliefs generate no event, so `+enemies_in_fov(...)` fires
    again only when something changes (position, health, angle...). A stationary enemy at the
    same angle and distance would not re-trigger the shooting plan;
  - when nothing is in view we currently set nothing, so stale `*_in_fov` beliefs can stay;
    `set_beliefs(name, [])` clears them.

## 3. Phases

Each phase ends with `uv run pytest`, `uv run pytest -m integration` and `ruff` green, and
is a separate PR against `develop`.

### Phase 1 – Upgrade to SPADE 4.3 / SPADE-BDI 0.4 (stability baseline) ✅
1. Dependencies: `spade>=4.3,<5`, `spade_bdi>=0.4`, `requires-python = ">=3.11,<3.15"`;
   drop `strenum` (and the `StrEnum` fallback); classifiers and CI matrix 3.11–3.14.
2. Shutdown noise from pyjabber 0.5.2: fix upstream (pyjabber/SPADE) and require the fixed
   version. Pinning `pyjabber<0.5` is **not** possible: SPADE 4.3.0 declares
   `Requires-Dist: pyjabber>=0.5.0`. Until the fix is published, the integration test may
   ignore only that exact message; never relax the "no Traceback" rule globally.
3. FOV perception with `set_beliefs()` (and an empty list when nothing is visible), with a
   unit test that sets 3 enemies and checks the 3 beliefs. Apply decision D1.
4. Review every other `set_belief` that may be called several times per cycle
   (`pack_taken`, services lists...).
5. Delete `ResilientBDIBehaviour` and the behaviour swap in `BDITroop`; keep the test that a
   failing `?belief` / internal action does not stop the troop, now against the native code.
   Keep `pygomas.behaviours` for plain SPADE behaviours unless SPADE 4.3 already survives
   exceptions in `run()` (check it; if it does, alias the classes and deprecate the module).
6. `BDITroop(..., trace=False)` by default (no event bus cost per belief/intention).
7. Start the troops of `pygomas run` with `spade.start_agents(agents, barrier=True)`; then
   remove the "ignore DATA from unregistered troops" workaround only if the manager side is
   also covered (the manager is another process: keep the guard, it is cheap).

### Phase 2 – Protocol and lifecycle robustness ✅
1. **Correlate request/reply**: `DataFromTroopBehaviour` sends `DATA` and then takes *any*
   message reaching its template; a late reply is read as the answer to the next request.
   Same for the `GetService/GetMedic/GetFieldops/GetBackup` one-shots when two run at once.
   Use `thread`/`reply_with` and templates on them; drop stale replies.
2. **Validate messages at the boundaries** (manager and troops): malformed JSON, missing keys
   or unknown senders are logged once and ignored, never raise. Remove the double JSON
   encoding of packs (`json.loads(pack)` inside an already decoded body).
3. **Render server hardening** (`server.py`): bind to `127.0.0.1` by default (today it listens
   on all interfaces) with `--render-host` to open it; maximum message size before
   `readexactly` (a 4-byte length prefix lets any client make us allocate up to 4 GiB);
   per-render bounded send queue that drops frames for slow renders instead of blocking the
   manager.
4. **Clean lifecycle**: stop medic/ammo packs and the flag when the game ends; `pygomas run`
   and `manager` handle Ctrl+C (SPADE 4.3 now ends cleanly) with an integration test for it
   (*checked by hand: both end in <1 s with exit code 0 and no traceback, also mid-game; no
   automated test yet*);
   no `receive(timeout=1000000)` (objective pack).
5. **ASL errors early**: catch `AslProgramError` when a troop loads its ASL and report file and
   line, then fail fast before the game starts instead of a silent troop.
6. Small bugs and debt: `Vector3D.__len__` returns a float; remove `F841` ignore; enable ruff
   `B`, `UP`, `ASYNC`, `SIM`; format with ruff format; `--xmpp-port` option.

### Phase 3 – Speed (measure first) ✅
1. ✅ **Benchmark harness**: `benchmarks/bench_game.py` plays real games (embedded server,
   `map_01`, 30 s) with 10/30/60 troops and prints CPU per process, `DATA` answered per
   second, manager time per answer and troop round trip (avg/max, resends). The manager and
   the troops log these counters at the end of every game.
2. ✅ **Field of view in the manager**: distance and angle are checked before the raycast to
   the walls. `look()` went from ~10 ms to ~0.1 ms per troop, same results (compared on
   1463 sightings in 12 scenarios).
3. ✅ **Packs without XMPP agents** (D3): `BDITroop.drop_pack`, `Manager.add_pack`,
   `remove_expired_packs`; the flag stays an agent.
4. ✅ **Path finding (JPS)**: the grid is read from Python lists instead of numpy, and the
   straight scans are computed once per row/column and reused (they don't depend on the
   goal). 115 ms → 1.8 ms per path on `map_01`, same paths (200 random pairs per map, plus a
   unit test against the cell-by-cell scan). The troops of one process share the map and
   its path finder instead of loading it once per troop.
5. ✅ **Startup race found by the benchmark**: an `INIT` sent before the manager was online
   was lost and the game never started. Troops repeat `INIT` (and their service
   registrations) every 2 s until the manager sends the map.
6. Not done, not needed now: lighter `DATA` / faster JSON (JSON is not in the profile; the
   troops' remaining cost is slixmpp building XML). Benchmark pyjabber vs Prosody with 60
   agents: not possible in this environment, still open.

Results (30 s games on `map_01`, embedded server):

| troops | | manager CPU | troops CPU | DATA/s | answer | round trip avg / max | resent |
|---|---|---|---|---|---|---|---|
| 10 | before | 62% | 41% | 187 | 1.755 ms | 9.1 / 718 ms | 0 |
| 10 | after | 39% | 39% | 198 | 0.096 ms | 4.3 / 172 ms | 0 |
| 30 | before | 75% | 59% | 120 | 5.144 ms | 215 / 2232 ms | 4 |
| 30 | after | 85% | 86% | 562 | 0.170 ms | 21.9 / 312 ms | 2 |
| 60 | before | 61% | 72% | 70 | 7.797 ms | 775 / 4002 ms | 9 |
| 60 | after | 78% | 95% | 536 | 0.290 ms | 79.3 / 403 ms | 1 |

"Before" is Phase 2. More CPU at 30/60 troops is the game running faster: the manager answers
4–8× more `DATA` per second, so every troop sees the world 4–8× more often. At 60 troops the
troops' process is now the limit (one CPU).

### Phase 4 – Diagnostics (opt-in, still about stability)
- `pygomas manager/run --web [PORT]`: SPADE 4.3 process view + BDI inspector of the troops
  (`trace=True` only then), protected with a token (`SPADE_WEB_TOKEN`), bound to localhost.
  Useful to teach and to debug students' troops; off by default.

### Phase 5 – Release (0.6.0 was never published: these changes go into it)
- HISTORY (breaking: Python ≥3.11; FOV belief semantics; render server on localhost),
  `usage.rst` (FOV perception, `--web`, barrier), MEMORY/AGENTS.
- Optional: move docs to MkDocs at spadeagents.eu like SPADE, SPADE-BDI and SPADE-PubSub.

## 4. Decisions needed from the maintainer
- **D1 – FOV events**: (a) pure `set_beliefs` (events only on change; students' ASL that
  expect a re-trigger every 50 ms must change), or (b) keep "perceived every tick" semantics
  (a removal and an addition of each FOV belief every tick, as 0.3.4 effectively did; more
  events).
  Recommendation: (b) for 0.7.0 so existing ASL keeps working, (a) later behind a flag.
- **D2 – pyjabber**: fix upstream first and wait for the release (preferred), or let the
  integration test tolerate exactly that shutdown message until the fix is published
  (SPADE 4.3 requires `pyjabber>=0.5`, so pinning an older pyjabber is not an option).
- **D3 – Packs inside the manager** (Phase 3.3): internal change, the ASL API stays; it changes
  what students see as agents in an XMPP client.
