# MEMORY.md

Short, living notes for whoever works on this repo next. Keep it under ~40 lines:
replace stale entries instead of appending history (that belongs in `HISTORY.rst`).

## Current state (2026-12-01)
- Version 0.5.1 on `develop`, pinned to SPADE 3.3.2 / spade_bdi 0.3.1 (aioxmpp era).
- Goal in progress: migrate to SPADE 4.1.4 + spade_bdi 0.3.4. Plan: `docs/migration_spade4.md`.
  Not started in code yet.

## Verified facts (don't re-investigate)
- Under SPADE 4 only 3 code changes are needed for a full game to run (local + distributed):
  `sender.bare()`→`.bare`, `jid.localpart`→`jid.local`, and `await spade.wait_until_finished()`
  in `cli.py` (otherwise `pygomas manager`/`run` exit right after starting).
- `spade run` must be started with `--host <jid domain>` or messages are silently lost.
- `spade.run(..., embedded_xmpp_server=True)` removes all loguru sinks.
- Old pins (numpy 1.26, pygame 2.5) don't install on Python 3.13.

## Known issues / tech debt
- No real test suite (tests/ is legacy). Validate with a short real game.
- Render server: `stop()` broken, `QUIT` never reaches renders (see plan §4).
- `60.log` (26 MB) tracked in git.

## Next steps
1. Execute the migration plan phases 0–2, then 3–5.
2. More improvements to be discussed with the maintainer afterwards.
