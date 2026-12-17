=======
History
=======

0.7.0 (unreleased)
------------------

The manager is now the referee (see ``docs/architecture.md``).

Breaking changes:

* ``*_in_fov`` beliefs: one per visible object, added when it comes into view, removed when
  it leaves and updated when its angle, distance, health or position changes. ID is now the
  same for an object during the whole match (it was its index in the field of view). An
  enemy that stays in view without changing no longer fires ``+enemies_in_fov`` again: the
  default ASL files start an ``!attack`` goal that goes on while there is an enemy in view
  (see "Default Troop Behaviors" in the docs).
  Single-valued beliefs (``health``, ``position``...) still replace their previous value;
  beliefs that game modes give (``flag_taken``...) are added, keeping the others.
* Troops no longer simulate their own body. The manager keeps the state of the game (a
  ``GameWorld``), moves the troops at a fixed tick, counts health, ammo and power, decides
  what shots hit and sends each troop its perceptions. A troop's ``health``, ``ammo``,
  ``movement``, ``destinations`` and ``fov_objects`` are a read-only copy: assigning
  ``self.health``/``self.ammo`` raises an error. Python actions use ``self.goto()``,
  ``self.stop_moving()``, ``self.look_at()``, ``self.turn()``, ``self.shoot()`` and
  ``self.drop_packs()``. ASL actions and beliefs are unchanged.
* New troop/manager protocol: troops send ``command`` messages and receive ``perception``
  messages (10 per game second). ``DATA``, ``SHOOT`` and ``PACK`` from troops are gone, and
  so are the flag agent (``ObjectivePack``) and the old medic/ammo pack agents.
* The manager enforces the rules: speed, shots per command (5) and per second (10), ammo per
  shot, power per pack, walkable cells. A troop cannot teleport, heal itself or shoot without
  ammo anymore.
* Game time: the match length counts game seconds. If the manager is overloaded the whole game
  slows down the same for everybody (before, the troops of a loaded process moved slower).

New:

* Web viewer: *Troop speed* buttons (½× to 5×) change how fast the troops walk during a
  live match (``POST /api/speed``); the game clock does not change. Zooming keeps troops and
  texts the same size on the screen.
* ``pygomas.game``: ``GameWorld``, ``Rules`` (the numbers of the game as data) and
  ``GameMode`` with ``CaptureTheFlag``; other game modes only need the mode's hooks.
* Seeded random numbers in the world (spawns, missed shots, pack positions).
* Web viewer, served by the manager (``http://127.0.0.1:8002/`` by default; ``--web-port``,
  ``--web-host``, ``--no-web``): map, troops, health and ammo, shots, view cones and a feed of
  kills and flag events, in any browser. Shots are drawn as tracers with muzzle flashes,
  impacts and damage numbers; a replay shows kills and flag events on its timeline. The
  pygame, text and Unity renders still work.
* The mind of a troop in the web viewer: click a troop to see its beliefs, intentions (with
  the ASL line), plans and the log of its reasoning, live. The manager asks the troop
  (``inspect``/``inspection`` messages); the troop traces its reasoning only while someone
  looks at it.
* Routes in the web viewer: the selected troop shows the path it is walking (live and in
  replays), and a switch shows the routes of all troops.
* ``examples/60_troops``: a game with 60 troops.
* Troops react at once to what they see: a troop that falls behind handles only its newest
  perception (with the events of all of them), and it is not given again the enemies it
  still has to deal with (before, with 60 troops one in ten took 8 to 20 s to shoot at an
  enemy in sight; with 200 none shot). Friends and packs in the view cone trigger their
  ``+`` plans when they change, not on every perception.
* Zoom in the web viewer: mouse wheel, drag, double click, and following a troop.
* 3D view in the web viewer (*3D* button or ``V``): the same match in 3D with three.js (from
  a CDN), with sunlight, shadows, ambient occlusion, tracers and muzzle flashes, an orbit
  camera that can follow a troop, and the same selection and mind panel as in 2D. Troops and
  packs can be animated glTF models (``pygomas manager --models DIR`` or ``pygomas replay
  --models DIR``, with a ``manifest.json``). pyGOMAS ships the soldiers and packs of its Unity
  render, converted to glTF, with their animations.
* Big games are faster: the field of view travels as compact lists with rounded numbers
  (perceptions are several times smaller), slixmpp escapes the text of messages with
  ``str.replace`` instead of character by character (``pygomas.xmpp_speedups``), and the
  manager skips walking the line of sight when there is no wall near it. With 200 troops a
  60 s match took 182 s; now about 110 s (half the perceptions, ``"perception_every": 4``:
  84 s).
* Fixed: the line of sight (and the check of shots against walls) walked a ray with a wrong
  slope (since 0.6): troops could see or shoot through some walls, or be stopped by walls
  that were not between them.
* ``pygomas run --processes N`` splits the troops among N processes.
* ``pygomas run`` starts hundreds of troops: it no longer uses SPADE 4.3's start barrier
  (which sends a presence between every pair of agents and, with 200 troops, blocked the
  process until the connections timed out), and each troop has 60 s to connect.
* ``pygomas run`` waits for the XMPP server (the manager) up to ``--wait`` seconds (60 by
  default), so the troops can be started before the manager.
* Replay files: ``pygomas manager --replay FILE`` records the match (gzip JSON lines: map,
  rules, seed, troops, every frame and the result), and ``pygomas replay FILE`` plays it in the
  web viewer (pause, speed, seek). ``pygomas replay --log`` still plays old dump files with
  pygame.
* ``pygomas manager --seed N`` and ``pygomas run --seed N`` (or ``"seed"`` in the game file):
  repeatable random numbers in the world and in each troop (its own ``rng``).
* ``pygomas manager --rules FILE`` changes the rules (speed, view, damage...), and
  ``--results FILE`` writes the result and the statistics as JSON.
* ``pygomas tournament -c FILE``: every team against every other one, on every map and on both
  sides, with points, ranking, and the logs and replay of every match (``--jobs`` to play
  several at once).
* Map files may add a 6th value to ``pygomas_allied_base``/``pygomas_axis_base``: ``0`` hides
  that base in the viewers.

Fixes:

* A pack seen by a troop is a ``packs_in_fov`` belief, whoever dropped it (packs of a team
  were ``friends_in_fov``/``enemies_in_fov``, and the default soldier shot at enemy packs).
* An axis troop that touches a dropped flag sends it back to its place, as the manual says
  (that code could never run).
* The health of a troop lived in the manager and in the troop, and they could disagree.

0.6.0 (unreleased)
------------------

Breaking changes:

* The render server only accepts renders from the same computer by default; use
  ``pygomas manager --render-host 0.0.0.0`` to accept them from other machines.
* Troops only accept ``SHOOT``, ``DATA``, ``INIT``, ``OBJECTIVE`` and end-of-game messages
  from the manager, and the manager only accepts the ``DATA``, ``INIT`` and shots of a troop
  from that troop: an agent can no longer hurt others or speak for them.

* Upgraded to SPADE 4.3 (slixmpp instead of aioxmpp) and spade-bdi 0.4.
* Requires Python 3.11 to 3.14.
* Uses ``pygame-ce`` instead of ``pygame`` (drop-in replacement, still ``import pygame``).
* Default JID domain is now ``localhost`` (was ``127.0.0.1``) in the CLI and the sample
  game file, to match SPADE's XMPP server (``spade run --host localhost``).
* Custom troops must use ``self.jid.local`` instead of ``self.jid.localpart`` and
  ``msg.sender.bare`` instead of ``msg.sender.bare()`` (slixmpp JIDs).

New:

* ``pygomas manager --embedded-xmpp-server`` runs SPADE's XMPP server in the manager process:
  no Prosody/Openfire needed.
* Packaging moved to ``pyproject.toml`` managed with uv (``uv.lock``); removed ``setup.py``,
  ``setup.cfg``, ``requirements*.txt``, ``tox.ini`` and ``MANIFEST.in``.
* New pytest suite (unit tests + an end-to-end game) and GitHub Actions CI.
* Behaviours no longer die on the first exception: errors are logged with their traceback
  and the behaviour keeps running.
* A plan failure in a troop's ASL (a test goal with no match, a failing or crashing internal
  action) no longer stops the troop's BDI reasoning for the rest of the game: the failed
  intention is dropped and the agent goes on.
* ``pygomas manager --stats-file PATH`` chooses where the statistics are written.
* Idle troops no longer use CPU while they wait (spade-bdi 0.4), and they don't publish
  their reasoning as events unless they are created with ``trace=True``.
* ``BDITroop.perceive(name, values)`` sets a perception with several values.
* ``pygomas manager --xmpp-port`` / ``pygomas run --xmpp-port`` (or ``"xmpp_port"`` in the
  game file): XMPP server on another port, also the embedded one (several games on one
  computer).
* ``pygomas run`` reports a missing ASL file or the errors of an ASL program (file and line)
  before connecting, and an unreachable XMPP server with one line instead of a traceback.
* Medic and ammo packs are no longer XMPP agents: the troop sends one message and the manager
  keeps the pack (it expires after 25 s, as before). No login per pack, much less load on the
  XMPP server. ``BDITroop.drop_pack()`` does it; ``.cure``/``.reload`` are unchanged. Every
  pack has its own id in the renders (two packs could share one and one was not drawn).

* Faster games with many troops: the manager checks distance and angle before the costly
  raycast to the walls (field of view ~100× faster), path finding is ~60× faster with the same
  paths, and the troops of one process share the map. With 60 troops the manager answers
  ~8× more ``DATA`` per second and the troops' round trip drops from ~775 ms to ~80 ms.
* ``benchmarks/bench_game.py`` plays games with 10/30/60 troops and reports CPU and
  ``DATA`` latency; the manager and the troops log their load at the end of every game.

Fixes:

* Troops started before the manager was online waited forever: their ``INIT`` was lost.
  They now repeat it (and their service registrations) every 2 s until the match starts.
* A troop whose first ``DATA`` arrived before its ``INIT`` was processed waited for the answer
  for the rest of the game (it never reported its position again). ``DATA`` is sent again
  after 1 s without an answer, and late answers are dropped.
* Two service requests at once (``.get_medics`` and ``.get_backups``...) could take each
  other's answer and leave one waiting forever. Each request has its own thread and a 10 s
  timeout.
* Malformed messages (not JSON, missing keys, unknown teams) are logged and ignored by the
  manager, the troops and the service agent.
* The render server no longer reads a message of any size (up to 4 GiB) announced by a
  client, closes connections that send garbage, and drops frames for a render that cannot
  keep up instead of buffering them without limit.
* A repeated ``INIT`` no longer counts as another player.
* ``Vector3D.__len__`` returned a float (``len(v)`` and ``if v:`` raised ``TypeError``); the
  length is ``abs(v)``.

* ``pygomas manager`` and ``pygomas run`` no longer exit right after starting the agents.
* Renders and dumps now receive ``QUIT`` when the game finishes, and the render server is
  properly closed.
* The render server no longer spins forever when a render disconnects.
* The game can no longer be finished (and statistics written) twice.
* Renders are only refreshed once every agent has reported its state.
* Ignore ``DATA`` messages from troops that the manager has not registered yet.
* Match duration is 0 (not ~56 years) if the game ends before it started.
* ``.goto`` to a cell next to a wall (e.g. a control point) found no path and the troop
  silently stayed still; troops spawning next to a wall could not move at all. The path
  finder now goes through the nearest free cell, and troops spawn on free cells.
* The match time (``-t``) now counts from the moment every player has joined, not from the
  manager start.
* ``enemies_in_fov``, ``friends_in_fov`` and ``packs_in_fov`` keep one belief per object in
  the field of view (with spade-bdi 0.4 only the last one was kept), and they are removed
  when the objects are no longer in view (they used to stay). As before, their ``+`` plans
  run for every object on every perception.
* ``Mobile.calculate_new_destination`` clamped to the wrong limits (always the map corner)
  and ``generate_escape_position`` ignored its result and could loop forever.

0.5.1 (2024-03-20)
------------------

* Upgraded to spoade_bdi 0.3.1
* Fixed missing files in last release

0.5.0 (2024-02-13)
------------------

* Upgraded to SPADE 3.3.2
* Upgraded to spade-bdi 0.3.0
* File refactoring
* Constants moved to Enums

0.4.7 (2022-05-09)
------------------

* Added internal action .delete

0.4.6 (2022-04-05)
------------------

* SPADE version upgraded

0.4.5 (2020-05-12)
------------------

* Fixed minor bug when deregistering services.

0.4.4 (2020-04-13)
------------------

* Upgraded spade and spade-bdi versions.
* Fixed shot method with negative values.

0.4.3 (2020-03-11)
------------------

* Fixed BDI initialization.
* Fixed allied uniform color.
* New pack sprites.
* Default asl now generates packs at target_reached for axis troops

0.4.2 (2020-03-09)
------------------

* Pygame render improvements.
* Sprite size modified.
* Help dialog.
* Show/hide info (health bars and names).

0.4.1 (2020-03-06)
------------------

* Hotfix: fixed bug with flag sprite.

0.4.0 (2020-03-06)
------------------

* Improved create_control_points.
* Fixed import bug.
* New pygame render. With new sprites and animations.

0.3.7 (2020-03-05)
------------------

* Added warning when goto tries to go to invalid coordinates.
* Fixed dump and replay options.
* Changed map_arena.

0.3.6 (2020-02-28)
------------------

* Added new maps.

0.3.5 (2020-02-25)
------------------

* Increased agents velocity.
* Fixed render messaging initialization.
* Fixed look ZeroDivisionError bug.
* Improved pygomas render with tiles.
* Improved pygomas render supporting invisible bases.

0.3.4 (2020-02-24)
------------------

* Added add_custom_actions support.
* Improved create_control_points custom action.
* Updated spade_bdi requirement to 0.2.0.
* Fixed maps path in render.

0.3.3 (2020-02-24)
------------------

* Minor bug fix.
* Upgraded reference to github repository.

0.3.2 (2020-02-19)
------------------

* Added friendly fire.
* Added a probability to miss a shot.
* Fixed agent stop when there are pending messages to be sent.
* Fixed max length bug in text render.
* Moved ontology constants to a new file.


0.3.1 (2020-02-17)
------------------

* Fixed adding new actions in inherited classes.
* Improved logger.
* Added verbosity parameter.
* Improved jps and a* algorithms by avoiding being near walls.


0.3.0 (2020-02-10)
------------------

* Migrated msg format to msgpack.
* Black sttyle applied to code.
* Major refactoring of code in renders.

0.2.3 (2019-07-10)
------------------

* Upgrade default ASLs.
* Agent name in JSON file is no longer required.

0.2.2 (2019-07-10)
------------------

* Change all coordinate actions and beliefs to tuple of coordinates.
* Update spade-bdi.

0.2.1 (2019-07-08)
------------------

* Change the .create_control_points from action to function.
* Change all coordinate actions and beliefs to tuple of coordinates.

0.2.0 (2019-07-05)
------------------

* Added game replay support.
* Added action to register generic services.
* Added turn action for the troop agents.
* Added a new map (map_08)
* Minor bug fixes.

0.1.0 (2019-06-13)
------------------

* First release on PyPI.
