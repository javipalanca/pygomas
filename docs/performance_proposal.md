# Performance analysis and proposal

Branch `perf/analysis`, 2026-12-01, against `develop` @ 37c483c (0.6.0, SPADE 4.1.4).
Status: **phases A and B implemented** in this branch (results in §0); phase C (M4) not done.
The `benchmarks/` scripts reproduce every number. Sections §1–§6 are the original analysis
and proposal, kept for reference.

## 0. Results (phases A + B)

Same machine, same scripts, `develop` vs this branch. `profile_game.py --troops N --time 30
--no-profile` on map_arena (standalone `spade run`, manager, troops in one process, dump):

| Troops | DATA Hz per troop while alive (target 20) | viewer frames | troops CPU | manager CPU |
|-------:|------------------------------------------:|--------------:|-----------:|------------:|
| 10 | 17.4 → **20.0** | 33/s → 32/s | 11.2 s → **2.8 s** | 5.1 s → **2.1 s** |
| 30 | 4.4 → **19.9** | 33/s → 31/s | 10.5 s → 5.8 s | 6.3 s → 3.9 s |
| 60 | 1.4 → **18.2** | 33/s → 31/s | 19.0 s → 11.7 s | 10.6 s → 7.3 s |
| 100 | 0.5 → **7.8** | **0** (1 troop stuck) → 31/s | 35.4 s → 25.0 s | 13.9 s → 11.7 s |

CPU seconds include start-up; games end at different times (flag captured), so compare Hz.
With 100 troops the single troops process is now the limit (one core): split into two
`pygomas run` processes the same 100 troops get **15.2 Hz**. Other measurements:

| Item | Before | After |
|------|-------:|------:|
| manager `look()` per DATA, 60 agents | 5.5 ms | 0.05 ms (identical results, tested) |
| BDI `step()` calls per idle troop per second | 627–4 775 | ~16 |
| BDI events per perception, 20 enemies in view | 420 | 40 |
| JPS path (avg. of 560 random paths, 14 maps) | 54.6 ms | 4.6 ms (identical paths, tested); cached ~0.005 ms |
| messages piled up in template-less manager behaviours (30 s, 10 troops) | ~2 000 each | 0 |
| troops stuck for the whole game | intermittent (0–27 %) | none seen |

Decisions taken while implementing (all kept backwards compatible for ASL and the Unity
viewer): `*_in_fov` beliefs are removed when the object is no longer visible; medic/ammo packs
are manager objects (`.cure`/`.reload` unchanged); defaults kept at 20 Hz DATA / 33 fps.
New findings while implementing: a template-less SPADE behaviour receives every message
(fixed in `pygomas.behaviours`); pack auto-destroy never reached the manager (wrong
performative) so packs never expired; pack statistics were credited to the wrong team; the
`OBJECTIVE` message could be processed before the map was loaded, losing the flag/base beliefs.

Still open: M4 (manager simulation tick), pyjabber logs an XML parser exception when many
clients disconnect at once at the end of a game (upstream).

## 1. TL;DR

| #  | Problem | Where | Measured | Fix cost |
|----|---------|-------|----------|----------|
| C1 | Troops **freeze for the whole game** when their first `DATA` reaches the manager before their `INIT` (no reply, then `receive(timeout=1_000_000)`). With the 0.6.0 render guard this also leaves **every viewer without a single frame**. | troop `DataFromTroopBehaviour`, manager `DataFromTroopBehaviour` | 1/10, 3/10, 3/30, 5/60, 8/30 troops stuck in different runs | S |
| M1 | Field of view does a wall ray-cast for **every pair of agents before the distance test**, and each ray walks the whole map until it hits a wall. 99 % of the manager's per-message cost. | `Manager.get_objects_in_field_of_view` | 5.5 ms per `DATA` at 60 agents → max 180 msg/s for a demand of 1 200/s (**6.6× overloaded**). Prototype: **×90 faster, identical results** | S |
| T1 | The BDI cycle never sleeps: each troop calls `agentspeak.step()` in a tight loop even with nothing to do. | spade-bdi `BDIBehaviour.run` | 627–4 775 `step()`/s **per troop**; troops process at 105 % CPU with 10 troops | S |
| T2 | Each troop loads and pre-processes the map synchronously, all at the same instant (game start), plus spawn-cell search. Blocks the event loop of *all* troops. | `InitResponderBehaviour`, `generate_spawn_position` | 50 ms + 20 ms per troop → 2 s freeze with 30 troops | S |
| T3 | Path finding (pure-Python JPS on a 256×256 grid) runs synchronously inside `.goto`. | `JPSAlgorithm.get_path` | 32–65 ms per call; event-loop stalls of 1.5–2.7 s in the troops process | M |
| T5 | Perception → beliefs generates **k·(k+1) BDI events per tick** for k visible objects (each `set_belief` removes every previous one). Stale `*_in_fov` beliefs are never removed when nothing is in view. | `DataFromTroopBehaviour` + spade-bdi `set_belief` | 20 enemies in view → 420 events per tick = 8 400 events/s per troop | S |
| R1 | Viewer client draws one frame per message read; if drawing is slower than the send interval, the lag grows without bound and the manager buffers frames without limit (no back-pressure). | `renderlite._main`, `Server.send_msg_to_render_engine` | pygame draw: 4 ms (10 agents), 16 ms (60), 30 ms (120) vs 30 ms between frames | S |
| T6 | Every medic/ammo pack is a full XMPP agent (connect + in-band registration + auth). | `BDIMedic/BDIFieldOp.create_*_pack`, `packs/` | 10 ms client-side init each + server work; up to 4 per `.cure` | M |
| M4 | Perception is computed per request (`DATA` → reply) so the total cost is O(N²) per tick and every troop pays an XMPP round trip to see. | architecture | — | L |

**Not** bottlenecks: the XMPP transport itself (SPADE + pyjabber do ~4 800 request/response
round trips/s with 10 clients, 1–3 ms latency, vs ~75/s that pygomas achieves) and the size of
viewer frames (4.8 KB/frame with 60 agents ≈ 160 KB/s per viewer).

Recommended: Phase A (C1, M1, T1, T2, T5, R1) — all small, low-risk, no protocol change —
then re-measure before deciding on B/C.

## 2. How it was measured

```bash
uv run python benchmarks/bench_look.py map_arena          # manager per-DATA cost vs N
uv run python benchmarks/bench_xmpp.py --clients 1 10     # raw SPADE/XMPP round trips
uv run python benchmarks/profile_game.py --troops 30 --time 30 [--no-profile] --keep DIR
```

`profile_game.py` runs a real game as separate processes (standalone `spade run`, manager,
troops, and a `dump` viewer), reports CPU per process, troops that never reported, DATA Hz per
troop, and (with cProfile) call rates and hot spots. Machine: the CI-like Linux container used
for this work; absolute numbers will differ, ratios are what matter.

## 3. Baseline (develop, standalone XMPP server, map_arena)

| Troops | Stuck troops | DATA Hz per troop (target 20) | troops CPU | manager CPU | server CPU | frames received by viewer |
|-------:|-------------:|------------------------------:|-----------:|------------:|-----------:|--------------------------:|
| 10 | 1 | 7.6–9.0 | 53 % | 16 % | 8 % | **0** |
| 30 | 3 | 0.7–2.6 | 31 % | 20 % | 7 % | **0** |
| 60 | 5 | 0.7–1.3 | 53 % | 30 % | 10 % | **0** |

Low DATA rates with *no* process saturated point to latency (event-loop stalls, a
request/response loop per troop, stuck troops), not to raw CPU. When the stalls are removed the
manager becomes CPU-bound by M1 (see §4.2).

Instrumented 30-troop run (without cProfile):

| Where | Metric | median | p95 | max |
|-------|--------|-------:|----:|----:|
| manager | `look()` per DATA | 1.6 ms | 3.0 ms | 6.9 ms |
| manager | DATA messages waiting in the behaviour mailbox | 0 | 15 | 22 |
| troops | wait for the DATA reply | 7–38 ms | 55–65 ms | 1.9–2.3 s |
| troops | event-loop lag (10 ms probe) | 0 ms | 0.5–1 ms | **1.5–1.9 s** |

## 4. Findings

### 4.1 Correctness issues that look like performance problems

**C1. Stuck troops.** Troops start `DataFromTroopBehaviour` (period 50 ms) as soon as they
start, together with their `INIT`. If a `DATA` is processed before the manager's
`InitBehaviour` registers that troop, the manager drops it (0.6.0; before, a `KeyError` did the
same) and never replies; the troop waits `receive(timeout=LONG_RECEIVE_WAIT)` = 11.6 days and
never reports again. The manager keeps that troop at (0, 0, 0): it cannot be seen or shot where
it really is. Since 0.6.0 the viewer frame is only sent when *every* agent has reported, so one
stuck troop blanks the viewers for the whole game (the integration test did not catch it: it
only checks that the dump file is not empty).

Fix:
- troops start `DataFromTroopBehaviour` (and `MoveBehaviour`) when the `INIT` from the manager
  arrives (`InitResponderBehaviour`), not at `start()`;
- the manager always answers `DATA` (empty perception if unknown);
- the troop waits the reply with a short timeout (e.g. 1 s) and simply sends again;
- the viewer frame includes the agents that already reported instead of waiting for all;
- integration test asserts that the dump contains frames and every troop reported.

### 4.2 Manager

**M1. Field of view (the hot loop).** For each `DATA`, `get_objects_in_field_of_view` loops
over every other agent and pack and calls `intersect_with_walls` *first*, with
`distance=1e10`, so each ray steps cell by cell (Vector3D allocations, `can_walk` on a numpy
array) until it hits a wall — ~127 steps on average. Only afterwards it checks the 50-unit view
radius and the view angle. With 60 agents only 135 of the 3 540 pairs are actually visible.

| Agents | `look()` now | Max DATA/s | Demand at 20 Hz | Load |
|-------:|-------------:|-----------:|----------------:|-----:|
| 10 | 1.2 ms | 866 | 200 | 23 % |
| 20 | 2.1 ms | 475 | 400 | 84 % |
| 40 | 4.4 ms | 228 | 800 | 351 % |
| 60 | 5.5 ms | 180 | 1 200 | 665 % |
| 100 | 9.6 ms | 104 | 2 000 | 1 916 % |

Prototype (distance² test → angle test → ray limited to the target distance): 0.017 / 0.070 /
0.108 ms for 20 / 60 / 100 agents — **×86–102**, and the visible sets are identical to the
current code for every agent. Further optional gains: a precomputed boolean walkability list
instead of `numpy` element access and integer DDA instead of `Vector3D` arithmetic in
`intersect_with_walls` (also used by `shoot`).

**M2. Per-message overhead (minor once M1 is fixed).** JSON encode/decode with the `packs`
list double-encoded (JSON strings inside JSON); eager `"...".format()` in `logger.info` calls
on hot paths (shots, packs) even when the log level filters them out (loguru supports lazy
`logger.info("{}", x)`).

**M4. Architecture (optional, bigger).** Today each troop pulls its perception with a request
/ reply every 50 ms; the manager computes N separate field-of-view queries, each O(N). A
simulation tick in the manager (e.g. 20 Hz) that receives position updates asynchronously,
computes the visibility of all pairs once (pairs are symmetric, and with M1 cheap), and *pushes*
perceptions to troops would halve the XMPP traffic (no requests) and remove the round-trip
latency from the troops' loop. It changes the message protocol between troops and manager
(not the ASL API nor the viewer protocol).

### 4.3 Troops

**T1. BDI busy loop.** spade-bdi's `BDIBehaviour.run()` processes pending events and calls
`agentspeak.Agent.step()` without ever awaiting anything; SPADE's loop only does
`await asyncio.sleep(0)` between iterations. Measured 627–4 775 `step()` calls per second per
troop doing nothing, burning the CPU that `DATA`, movement and XMPP need. `step()` returns
`False` when there was nothing to run, so `ResilientBDIBehaviour` can wait for "new event or
message" (an `asyncio.Event` set by `set_belief`/`remove_belief`/message arrival) with a short
timeout (needed for `.wait` and time-based intentions). Should also go upstream to spade-bdi.

**T2. Map loading and spawn at game start.** Every troop parses the map text files and builds
`cost_terrain` with Python loops over 256×256 cells (50 ms) and then lists the free cells of its
base (20 ms on map_arena, added in 0.6.0) — all synchronously, all troops at the same time when
the `INIT` broadcast arrives (2 s freeze with 30 troops). Maps are read-only: cache one
`TerrainMap` (and the free-cell array, via `numpy.argwhere`) per map per process.

**T3. Path finding.** `.goto` runs JPS on the 256×256 grid synchronously: 32–65 ms per call,
more for long paths; many troops issuing `.goto` at the same time (start of the game, flag
taken) freeze the whole troops process for seconds. Options, cheapest first:
- cache paths by (start cell, goal) — many troops share goals (flag, bases, control points);
- search on the 32×32 tile grid (maps are 32×32 tiles scaled ×8; `JPSAlgorithm` already has an
  unused `downsample` flag) and refine locally;
- per-goal distance fields (one BFS per goal shared by all troops);
- run the search in a worker thread (does not reduce CPU, but keeps other troops responsive).

**T4. DATA loop design.** `PeriodicBehaviour(0.05)` that sends and then *waits for the reply*
inside the same `run()`: the period is not kept when replies are slow, and a lost reply blocks
for 11.6 days (C1). With C1 fixed, consider a configurable rate (e.g. `--data-hz`, default 20)
and handling replies in a separate `CyclicBehaviour` so sending is never blocked.

**T5. Perception to beliefs.** For each object in view the troop calls
`set_belief("enemies_in_fov", idx, …)`. spade-bdi's `set_belief` queues a removal for every
existing belief of that functor that does not unify — including the ones added in the
previous tick — so k objects produce k·(k+1) events per tick:

| k visible | events per tick now | with replace-all |
|----------:|--------------------:|-----------------:|
| 1 | 2 | 2 |
| 5 | 30 | 10 |
| 10 | 110 | 20 |
| 20 | 420 | 40 |

Fix without changing what ASL plans see: per tick, remove the previous set once and add the
new set (2k events, `+enemies_in_fov(...)` still fires every tick for each visible object).
Related semantic bug to decide on: when nothing is in view the old `*_in_fov` beliefs are
never removed, so plans keep seeing enemies that are gone.

**T6. Packs as XMPP agents.** Each medic/ammo pack is a SPADE agent: XMPP connection,
in-band registration and authentication on the server, two behaviours, and messages for
creation, `pack_taken` and auto-destroy. Proposal: the medic/fieldop sends one "create packs"
message to the manager with the positions; the manager owns packs (it already tracks them in
`din_objects`) and their 25 s timeout. `.cure` / `.reload` keep working the same for ASL; the
`packs/` classes become internal (the objective pack can stay an agent or move too).

### 4.4 Viewers (render server and clients)

**R1. Server side.**
- frames are packed with msgpack once *per client* — pack once per frame;
- `writer.write()` without back-pressure: a slow or paused viewer makes the manager buffer
  frames without limit (memory) — skip frames for a client whose transport buffer is above a
  threshold (latest-state semantics; a viewer only needs the newest frame);
- frames are built and sent at a fixed rate (`--fps`, default 33) even when nothing changed;
  consider a 20 fps default (its help text also wrongly says "seconds per frame").

**R2. Client side (`renderlite`, also `textviewer`).**
- the loop draws once per message read; when drawing takes longer than the send interval
  (16 ms at 60 agents headless, 30 ms at 120; slower on a real display) the backlog grows
  forever and the viewer shows the past — read *all* pending messages (non-blocking) and draw
  only the newest frame;
- sprites are loaded lazily on the first frame (70–150 ms freeze) — load them with the map;
- `recv(4)` may return fewer than 4 bytes and a timeout inside the body loop raises; read
  exactly N bytes robustly;
- replay does `list.pop(0)` per frame (O(n²) on long games) and keeps the whole file in memory.

The message format must stay as is: the Unity viewer speaks the same protocol.

## 5. Proposed plan

**Phase A — small, low risk, no protocol change, re-measure afterwards**
1. C1 stuck troops + render guard + stronger integration test.
2. M1 field of view (+ use the same early-out in `shoot`).
3. T1 sleep the BDI cycle when idle (in `ResilientBDIBehaviour`; upstream to spade-bdi).
4. T2 per-process map cache and vectorised spawn cells.
5. T5 replace-all perception beliefs.
6. R1/R2 pack once, back-pressure, client draws latest frame only, preload sprites.

Expected: no stuck troops; manager per-DATA cost ÷~50; troops CPU dominated by real work instead
of idle stepping; 60 troops at 20 Hz within the manager's budget. Validation: the three
benchmark scripts + `profile_game.py --troops 60` before/after, and the integration test.

**Phase B — medium**
7. T3 path cache + coarse-grid search.
8. T4 configurable DATA rate, non-blocking DATA loop.
9. T6 packs managed by the manager.

**Phase C — architectural (only if A+B are not enough)**
10. M4 manager simulation tick pushing perceptions.

## 6. Decisions needed

1. T5: keep "fires every tick for every visible object" (proposed) and **also clear**
   `*_in_fov` beliefs when nothing is in view (fixes stale enemies, but changes behaviour that
   some student ASL may rely on)?
2. T6: OK to turn packs into manager-owned objects (internal `packs/` API changes; ASL
   `.cure`/`.reload` unchanged)?
3. Default DATA rate and viewer fps (keep 20 Hz / 33 fps?).
4. T1 and the `set_belief` behaviour also belong upstream in spade-bdi: fix there too?
