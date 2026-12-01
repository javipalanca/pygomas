# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-01)
- `develop` = 0.6.0 (unreleased): SPADE 4.1.4 + spade_bdi 0.3.4, Python ≥3.10, uv + pyproject.
- SPADE 4 migration done; plan and leftovers in `docs/migration_spade4.md` (§7).
- Tests: 35 unit (green on 3.10–3.13) + 1 integration game (green on 3.10 and 3.13). CI workflow added but
  not yet seen running on GitHub.

## Verified facts (don't re-investigate)
- XMPP server domain must equal JID domain (`spade run --host localhost`); otherwise
  messages vanish silently.
- `spade.run(..., embedded_xmpp_server=True)` removes all loguru sinks.
- Troops send `DATA` before the manager processes their `INIT` → manager ignores them.
- `map_arena` gives combat within seconds; on `map_01` a 20 s game had no contact.

## Known issues / tech debt (not fixed, may change gameplay → ask maintainer)
- Spawn on a base cell next to a wall → no JPS path, troop never moves.
- Match timer starts at manager start, not when all troops joined.
- `Mobile.calculate_new_destination` min/max swapped; `generate_escape_position` broken.
- No `--xmpp-port`; no pyjabber benchmark with 60 agents; ruff `F841` ignored.

## Next steps
1. Maintainer: review, tag/publish 0.6.0 (`uv build && uv publish`).
2. Further improvements to be discussed (the list above is a good start).
