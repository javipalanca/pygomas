# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-11)
- Branch work = 0.7.0 on top of an unpublished 0.6.0: SPADE 4.3 + spade_bdi 0.4, Python 3.11–3.14.
- 0.7.0 direction (approved, `docs/architecture.md`): the manager is the referee (`GameWorld`),
  troops send commands and mirror their body; web viewer as main viewer (pygame kept);
  replays; seeds + tournaments; later, game rules as a BDI program of the manager
  (`GameMode` hooks + world operations prepare it). Steps 1–4 done (web viewer,
  replays, seeds, results, tournament). Next: `BDIGameMode` / more modes when asked.
- Stability/speed plan (`docs/improvement_plan.md`) Phases 1–3 done.

## Verified facts (don't re-investigate)
- XMPP server domain must equal JID domain (`spade run --host localhost`); otherwise
  messages vanish silently. Messages to an agent not online yet are lost: troops resend
  `INIT` + service registrations every 2 s (`JOIN_RETRY`) until the map arrives.
- `spade.run(..., embedded_xmpp_server=True)` removes all loguru sinks.
- Cells next to walls are obstacles in `cost_terrain`; `JPSAlgorithm.get_path` routes through
  the nearest free cell when start/goal is one of them. The world computes paths (~2 ms).
- `GameWorld.sees` gives the same results as the 0.6 manager (60000 random cases compared).
- spade-bdi 0.4: repeated `set_belief(name, ...)` keeps only the last belief →
  `BDITroop.perceive()` re-perceives every FOV object each perception. `bdi_enabled` means
  "not paused": troops are paused until `objective`, so gate beliefs on `self.bdi is not None`.
- SPADE 4.3 still kills a behaviour whose `run()` raises → keep `pygomas.behaviours`.
- pyjabber 0.5.2 exit noise (`StreamAlivenessMonitor.__del__`): fixed in PyJabber branch
  `claude/laughing-rubin-4p0ciu`; filtered in the integration test and the benchmark until
  released. SPADE 4.3 requires `pyjabber>=0.5`: no pinning back.
- Ctrl+C: `pygomas manager`/`run` stop in <1 s with exit 0 (checked by hand with 0.7;
  a behaviour blocked without timeout delays it 5 s). Background jobs of a shell ignore SIGINT.
- Speed (0.7, 60 s games on map_01): 60 troops = game time equals wall time, manager 43 % CPU,
  troops 67 %, 9.9 ms per tick, 575 perceptions/s (`benchmarks/bench_game.py`).

- Web viewer: frames every `perception_every` ticks (10/s), the page interpolates; a slow
  page drops frames (queue of 8), never slows the game. Checked with Playwright (live + replay).

- Troop minds in the viewer: `/api/mind/<troop>` → manager → XMPP `inspect` → troop (~7 ms);
  tracing on for 10 s after the last request; live only. Plan "uses" count only while traced.

## Known issues / tech debt
- No automated test for Ctrl+C.
- `pygomas run` does NOT use SPADE's start barrier: in SPADE 4.3.0 it is O(N^2) presences
  (with a name made of every JID); 200 troops time out. Fixed on SPADE's branch, not released.
- Same seed ≠ identical match: troops run at their own pace (XMPP timing).
- A troop's class comes from its INIT (`eclass`); a tournament should check it against the
  game file.

## Next steps
1. Phases 4–5 of `docs/improvement_plan.md` (optional `--web` diagnostics, release 0.7.0).
2. Release pyjabber with the fix, require it, drop the test/benchmark filters.
