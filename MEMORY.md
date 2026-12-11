# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-11)
- `develop` = 0.6.0 (unreleased, not on PyPI): SPADE 4.3 + spade_bdi 0.4, Python 3.11–3.14.
- Improvement plan in `docs/improvement_plan.md`: Phases 1–3 done; D1 = (b), D2 = fix pyjabber +
  temporary test filter, D3 = packs inside the manager (approved).
- Tests: 86 unit (3.11–3.14) + 1 integration game (packs, free XMPP ports), all green.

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

- Ctrl+C: `pygomas manager`/`run` stop in <1 s, exit 0, no traceback (checked by hand). Test it
  with SIGINT restored: background jobs of a non-interactive shell ignore SIGINT.
- `DATA`: one request in flight per troop (thread `<local>#dataN`), resent after 1 s.
- Messages to an agent that is not online yet are lost (no offline storage): troops resend
  `INIT` + service registrations every 2 s (`JOIN_RETRY`) until the map arrives.
- Speed: `benchmarks/bench_game.py` (numbers in the plan). At 60 troops the troops' process is
  the limit; its top costs were slixmpp XML building and JPS (profile before the JPS change; re-profile).

## Known issues / tech debt
- No automated test for Ctrl+C or for the barrier.

- Medic/ammo packs live in the manager (D3 done); `packs/medicpack.py`/`ammopack.py` are
  legacy agents nobody uses (kept for old imports; the manager still accepts them).

## Next steps
1. Release pyjabber with the fix, require it, drop the integration-test filter.
2. Phase 4 (opt-in `--web` diagnostics) and Phase 5 (release 0.6.0), when asked.
