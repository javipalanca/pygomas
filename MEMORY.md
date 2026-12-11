# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-11)
- `develop` = 0.6.0 (unreleased, not on PyPI): SPADE 4.3 + spade_bdi 0.4, Python 3.11–3.14.
- Improvement plan in `docs/improvement_plan.md`: Phase 1 done; D1 = (b), D2 = fix pyjabber +
  temporary test filter, D3 = packs inside the manager (approved).
- Tests: 58 unit (3.11–3.14) + 1 integration game (packs included), all green.

## Verified facts (don't re-investigate)
- XMPP server domain must equal JID domain (`spade run --host localhost`); otherwise
  messages vanish silently.
- `spade.run(..., embedded_xmpp_server=True)` removes all loguru sinks.
- Cells next to walls are obstacles in `cost_terrain`; `JPSAlgorithm.get_path` routes through
  the nearest free cell when start/goal is one of them.
- Match clock (`-t`) starts when all troops joined (`InitBehaviour` launches the timeout).
- spade-bdi 0.4: repeated `set_belief(name, ...)` still fires `+name` for every value but
  keeps only the last belief → `BDITroop.perceive()` (two `set_beliefs` calls: clear, then
  add) re-perceives every object each tick. One reasoning cycle advances one intention step.
- SPADE 4.3 still kills a behaviour whose `run()` raises → keep `pygomas.behaviours`.
- pyjabber 0.5.2 exit noise (`StreamAlivenessMonitor.__del__`): fixed in PyJabber branch
  `claude/laughing-rubin-4p0ciu` (timer is a `call_later` handle); filtered in the
  integration test until released. SPADE 4.3 requires `pyjabber>=0.5`: no pinning back.

## Known issues / tech debt
- Request/reply not correlated (DATA, service lookups) → Phase 2.
- Render server listens on all interfaces, no max message size → Phase 2.
- No `--xmpp-port`; ruff `F841` ignored; `Vector3D.__len__` returns float.

- Medic/ammo packs live in the manager (D3 done); `packs/medicpack.py`/`ammopack.py` are
  legacy agents nobody uses (kept for old imports; the manager still accepts them).

## Next steps
1. Release pyjabber with the fix, require it, drop the integration-test filter.
2. Phases 2–5 of `docs/improvement_plan.md` (Phase 2: request/reply correlation, render
   server hardening, message validation).
