# pygomas 0.7.0 architecture: the manager is the referee

Status: **approved direction, in progress** (2026-12-11). Supersedes the "troops simulate their
own body" design of 0.6 and earlier. Decisions taken by the maintainer:

- The manager is the only authority on the game state: a troop can no longer teleport, heal
  itself, shoot without ammo or fire more than the rules allow. No transition period: no
  course assignment writes `self.health`, `self.ammo` or `self.movement` from Python.
- A **web viewer** becomes the main viewer; the pygame viewer (and any client of the TCP render
  protocol, such as the Unity one) keeps working.
- **Replays**, **reproducible games** (seeds) and a **tournament mode** are wanted.
- Future (not now): the **rules of the game are a BDI program of the manager**, so a match can be
  capture the flag, all against all or other modes. The design below prepares that.

## 1. Why

In 0.6 every troop computes its own movement, health, ammo and power, and reports them in
`DATA`; the manager copies them. Students can write Python troops, so any of them can set
`self.health = 100`, move through walls or send a shot with `shots = 1000`. Each troop also
moves on its own 50 ms timer with a fixed `dt`, so the troops of an overloaded process move
slower than the others, and the health of a troop lives in two places (manager and troop),
which can disagree. The request/answer `DATA` every 50 ms is also the main message load.

## 2. Target design

```
 Troops (students: ASL + Python)            Manager                                 Viewers
 ┌──────────────────────────┐   commands    ┌──────────────────────────────────┐
 │ BDI mind                 │ ────────────▶ │ XMPP adapter (thin)              │
 │ .goto .stop .turn        │  (XMPP)       │   │ commands      ▲ perceptions  │   snapshots
 │ .look_at .shoot          │               │   ▼               │              │ ───────────▶ web viewer (WebSocket)
 │ .cure .reload            │ ◀──────────── │ GameWorld: state, rules,         │              TCP render (pygame, Unity)
 │ read-only body mirror    │  perceptions  │ fixed tick, physics, sight,      │              replay file
 └──────────────────────────┘  (push)       │ shots, packs, events             │
        ▲   troop ↔ troop: XMPP (.send)     │   ▲ events      │ operations     │
        └────────────────────────────       │ GameMode (capture the flag now,  │
                                            │ a BDI program of the manager     │
                                            │ later)                           │
                                            └──────────────────────────────────┘
```

### 2.1 `GameWorld` (`pygomas/game/`, plain Python, no SPADE)

- Owns the whole state: troops (position, heading, velocity, path, health, ammo, power,
  alive), objects on the map (medic/ammo packs, the flag), the map and its path finder, the
  game clock and a seeded `random.Random`.
- `step(dt)` advances the game by one **fixed tick** (20 per second by default). Game time is
  `ticks × dt`, not the wall clock: if the manager is overloaded the whole game slows down the
  same for everybody. The match length counts game seconds.
- Commands are validated against `Rules` (speed, ammo, shots per command and per second,
  power to drop packs, walkable cells) and applied at the next tick:
  `goto(x, z)` (the manager computes the path with JPS, ~2 ms), `stop`, `look_at`, `turn`,
  `shoot(shots, x, z)`, `drop(medic|ammo)`.
- Each tick produces **events** (`moved`, `target_reached`, `hit`, `died`, `pack_taken`,
  `pack_expired`, `object_taken`, `object_dropped`...) and, per troop, a **perception**: its
  own body, what it sees (same field-of-view rules as now) and its events since the last one.
- `snapshot()` gives what the viewers draw (same fields as the current render protocol).
- Tested with plain unit tests: no XMPP, deterministic with a seed.

### 2.2 `Rules` (data, not code)

A dataclass with the numbers of the game: speed per class, damage per class, ammo per shot,
miss probability, view radius and angle, pack quantity and lifetime, power regeneration, medic
self-healing, pick-up distance, tick rate and perception rate. The defaults reproduce 0.6.
A game file can override them; the replay header records them.

### 2.3 `GameMode`: the rules that change between modes

The world knows nothing about flags or who wins. A `GameMode` does:

```python
class GameMode:
    teams: tuple[int, ...]                       # teams allowed to join
    def setup(self, world): ...                  # place objectives (the flag)
    def spawn_area(self, world, troop): ...      # where a troop appears
    def initial_beliefs(self, world, troop): ... # e.g. flag(...), base(...)
    def on_event(self, world, event): ...        # react: pick up / drop / return the flag
    def on_tick(self, world): ...                # end conditions: world.finish(winner, reason)
```

`CaptureTheFlag` reproduces the current game (allied carry the flag to their base; axis win
when the time is over or all allied are dead).

**Towards a BDI manager.** A future `BDIGameMode` wraps a SPADE-BDI program: world events
become beliefs (`+troop_died(Name, Team)`, `+object_taken(flag, Name)`, `+tick(T)`) and the
program changes the game through internal actions that call the world's **operations**
(`.finish(Winner, Reason)`, `.place_object(Type, Pos)`, `.give(Troop, health, N)`,
`.score(Team, N)`, `.respawn(Troop)`). To keep that possible, everything a mode needs goes
through `GameMode` hooks and public `GameWorld` operations, never through manager code, and
the world does not assume two teams (all against all = one team per troop, friendly fire on).
Events are buffered between ticks, so an asynchronous BDI program can consume them at its pace
and act before the next tick.

### 2.4 Protocol v2 (XMPP)

| From → to | Performative | Body |
|---|---|---|
| troop → manager | `init` | `{name, type, team}` (unchanged; repeated until the match starts) |
| troop → manager | `command` | `{cmd: goto/stop/look_at/turn/shoot/drop, ...}` |
| manager → troop | `init` | `{map}` (unchanged) |
| manager → troop | `objective` | initial beliefs of the mode (`flag`, `base`) |
| manager → troop | `perception` | `{t, body: {position, velocity, heading, destination, health, ammo, carrying}, fov: [...], events: [...]}` |
| manager → troop | `game` | end of the game (unchanged) |

Gone: `data` (request/answer), `shot` and `pack` from troops, the troop-side movement, health,
ammo, power and stamina, and the flag as an XMPP agent. The yellow pages (service agent) stay
as they are; they could move into the manager later.

Perceptions are pushed every 2 ticks (10 per second, configurable). For ASL nothing changes:
the same beliefs (`position`, `health`, `ammo`, `heading`, `velocity`, `destination`,
`target_reached`, `*_in_fov`, `pack_taken`, `flag_taken`) and actions.

### 2.5 The troop

`BDITroop` keeps the mind (BDI, ASL actions, services, team messages) and a **read-only
mirror** of its body, updated from perceptions: `health`, `ammo`, `movement` (position,
heading, velocity, destination), `destinations`, `fov_objects`, `is_objective_carried`.
Assigning `self.health` raises an error. Python actions use methods that send commands
(`self.goto(...)`, `self.stop()`, `self.look_at(...)`, `self.turn(...)`, `self.shoot(...)`).
The hooks students override (`perform_injury_action`, `get_agent_to_aim`...) stay.

### 2.6 Viewers, replays

- The manager gets a snapshot per tick and sends it to: the TCP render server (unchanged
  format), the **web viewer** (aiohttp, already a SPADE dependency: an HTML canvas page and a
  WebSocket, served on localhost by default) and, if asked, a **replay file**.
- Replay file: gzip JSON lines. First line, a header (format version, pygomas version, map,
  rules, mode, seed, troops); then one line per tick (snapshot + events); last line, the
  result. `pygomas replay FILE` opens it in the web viewer (play, pause, speed, seek).

### 2.7 Reproducible games and tournaments

- `--seed`: the world's random numbers (spawn cells, missed shots, pack positions) and the
  troops' (`.create_control_points`, `.shuffle`...) come from the seed. Same seed, same set-up
  and same luck. Agents think asynchronously, so two runs can still differ in timing: the
  replay file is the exact record of a game.
- `pygomas tournament -c tournament.json`: plays every pair of teams on every map, both sides,
  with the embedded XMPP server, keeps results (JSON written by the manager), statistics and
  replays, and prints a ranking.

## 3. Plan

| Step | Content | Breaks |
|---|---|---|
| 1 ✅ | `pygomas/game/`: `GameWorld`, `Rules`, `GameMode`, `CaptureTheFlag`, events, perceptions, snapshots; unit tests | nothing (new code) |
| 2 ✅ | Manager runs the world on a fixed tick, protocol v2; troops send commands and mirror their body; flag inside the world; integration test and benchmark | protocol between troops and manager; Python troops that wrote their body |
| 3 ✅ | Replay files; web viewer (live and replays); `pygomas replay` | nothing |
| 4 ✅ | `--seed`; results file; `pygomas tournament` | nothing |
| later | `BDIGameMode` and more modes | — |
