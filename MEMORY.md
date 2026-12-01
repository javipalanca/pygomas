# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-01)
- `develop` = 0.6.0 (unreleased): SPADE 4.1.4 + spade_bdi 0.3.4, Python 3.10–3.13, uv + pyproject.
- Branch `perf/analysis`: performance phases A+B done, pending maintainer review/merge.
  Results and leftovers in `docs/performance_proposal.md` (§0). 60 troops: 1.4 → 18 Hz.
- Tests: 64 unit + 1 integration game (embedded XMPP, manager, troops, dump, headless pygame).

## Verified facts (don't re-investigate)
- XMPP server domain must equal JID domain (`spade run --host localhost`); otherwise
  messages vanish silently. `spade.run(..., embedded_xmpp_server=True)` removes loguru sinks.
- The XMPP transport is not the bottleneck (~4 800 request/reply per second, 1–3 ms).
- SPADE gives every message to every behaviour whose template matches; no template = all.
- spade-bdi's cycle never awaits and dies on plan failures → `ResilientBDIBehaviour`.
- One `pygomas run` = one core; with ~100 troops split them across processes (15 Hz vs 8 Hz).
- `map_arena` gives combat within seconds; games often end early (flag) → compare Hz, not totals.
- Python capped `<3.14` only because spade 4.1.4 declares `Requires-Python <=3.14`.

## Known issues / tech debt
- Upstream (SPADE/spade-bdi/pyjabber, same maintainer): `<=3.14`; embedded server wipes loguru
  sinks; BDI cycle busy loop + dies on plan failures + O(k²) `set_belief`; asyncio policy API
  deprecated in 3.16; pyjabber XML parser exception when many clients disconnect at once.
- Not done: manager simulation tick (phase C), `--xmpp-port`; ruff `F841` ignored.
- With 20 Hz perception, default ASLs fire `.shoot` far more often than before (it used to
  be throttled by the slow DATA loop): check game balance with the maintainer.

## Next steps
1. Maintainer: review `perf/analysis`, merge, then tag/publish 0.6.0.
2. Optional phase C if games with >100 troops in one process are needed.
