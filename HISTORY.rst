=======
History
=======

0.6.0 (unreleased)
------------------

Breaking changes:

* Upgraded to SPADE 4.1 (slixmpp instead of aioxmpp) and spade-bdi 0.3.4.
* Requires Python 3.10 to 3.13 (3.14 is blocked by SPADE 4.1.4's metadata).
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

Performance and concurrency (see ``docs/performance_proposal.md``):

* Troops could freeze for the whole game (first ``DATA`` before their ``INIT``) and leave the
  viewers without frames. Troops now report once the manager has registered them, the manager
  always replies and a lost reply is retried after 1 s.
* Manager field of view: cheap distance/angle tests before the wall ray cast, and rays limited
  to the target: ~100x faster, identical results.
* The BDI reasoning cycle sleeps when it has nothing to do (it used to call ``step()``
  thousands of times per second per troop).
* ``*_in_fov`` beliefs are replaced at once: 2·k events per perception for k visible objects
  (was k·(k+1)), and they are removed when nothing is in view (they used to stay forever).
* Maps and path finders are loaded once per process and shared by all troops; JPS is ~12x
  faster (same paths) and caches routes.
* Medic and ammo packs are managed by the manager instead of being one XMPP agent each. They
  now really disappear after 25 s, and pack statistics are counted for the right team.
* Behaviours without a template no longer receive (and pile up) every message of the agent.
* Viewers: frames are encoded once for all viewers and skipped for viewers that do not keep
  up; the pygame/curses viewer draws only the newest frame. Wire format unchanged (Unity).
* New ``pygomas manager --data-hz`` (default 20).

Fixes:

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
