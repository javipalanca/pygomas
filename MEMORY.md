# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-01)
- `develop` = 0.6.0 (unreleased): SPADE 4.1.4 + spade_bdi 0.3.4, Python ≥3.10, uv + pyproject.
- SPADE 4 migration done; plan and leftovers in `docs/migration_spade4.md` (§7).
- Tests: 42 unit (3.10–3.13) + 1 integration game, all green. CI on GitHub green except
  lint, fixed afterwards (it ran on Python 3.14, where pygame can't install).

## Verified facts (don't re-investigate)
- XMPP server domain must equal JID domain (`spade run --host localhost`); otherwise
  messages vanish silently.
- `spade.run(..., embedded_xmpp_server=True)` removes all loguru sinks.
- Troops send `DATA` before the manager processes their `INIT` → manager ignores them.
- `map_arena` gives combat within seconds; on `map_01` a 20 s game had no contact.
- Cells next to walls are obstacles in `cost_terrain`; `JPSAlgorithm.get_path` routes through
  the nearest free cell when start/goal is one of them (fixed: troops used to stay still).
- Match clock (`-t`) starts when all troops joined (`InitBehaviour` launches the timeout).

## Known issues / tech debt
- pygame 2.6.1 has no Python 3.14 wheels → install fails on 3.14 (pygame-ce? cap?).
- No `--xmpp-port`; no pyjabber benchmark with 60 agents; ruff `F841` ignored.

## Next steps
1. Maintainer: review, tag/publish 0.6.0 (`uv build && uv publish`).
2. Further improvements to be discussed (the list above is a good start).
