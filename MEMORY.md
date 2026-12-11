# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-01)
- `develop` = 0.6.0 (unreleased): SPADE 4.1.4 + spade_bdi 0.3.4, Python 3.10–3.13, uv + pyproject.
- SPADE 4 migration done; plan and leftovers in `docs/migration_spade4.md` (§7).
- Tests: 46 unit (3.10–3.13) + 1 integration game, all green, also on
  GitHub CI (Ubuntu 3.10–3.13, Windows/macOS 3.13). Integration includes a headless pygame render.

## Verified facts (don't re-investigate)
- XMPP server domain must equal JID domain (`spade run --host localhost`); otherwise
  messages vanish silently.
- `spade.run(..., embedded_xmpp_server=True)` removes all loguru sinks.
- Troops send `DATA` before the manager processes their `INIT` → manager ignores them.
- `map_arena` gives combat within seconds; on `map_01` a 20 s game had no contact.
- Cells next to walls are obstacles in `cost_terrain`; `JPSAlgorithm.get_path` routes through
  the nearest free cell when start/goal is one of them (fixed: troops used to stay still).
- Match clock (`-t`) starts when all troops joined (`InitBehaviour` launches the timeout).

- pygame-ce replaced pygame (3.14 wheels). Python capped `<3.14` only because spade 4.1.4
  declares `Requires-Python <=3.14` (pip rejects 3.14.x); uv-based runs on 3.14 pass.
- Behaviours (`pygomas.behaviours`) and the troops' BDI survive exceptions/plan failures.

## Known issues / tech debt
- Upstream (SPADE/spade-bdi, same maintainer): fix `<=3.14`; embedded server wipes loguru
  sinks; BDIBehaviour dies on plan failures; asyncio policy API deprecated in 3.16.
- No `--xmpp-port`; no pyjabber benchmark with 60 agents; ruff `F841` ignored.

## Next steps
1. Maintainer: review, tag/publish 0.6.0 (`uv build && uv publish`).
2. Stability/speed plan for 0.7.0 (SPADE 4.3, SPADE-BDI 0.4): `docs/improvement_plan.md`.
   Decisions D1–D3 pending. Upgrading as-is breaks `*_in_fov` (only last value kept) and
   the integration test (pyjabber 0.5.2 shutdown traceback).
