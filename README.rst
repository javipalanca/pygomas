=======
pygomas
=======


.. image:: https://img.shields.io/pypi/v/pygomas.svg
        :target: https://pypi.python.org/pypi/pygomas

.. image:: https://github.com/javipalanca/pygomas/actions/workflows/ci.yml/badge.svg
        :target: https://github.com/javipalanca/pygomas/actions/workflows/ci.yml

.. image:: https://readthedocs.org/projects/pygomas/badge/?version=latest
        :target: https://pygomas.readthedocs.io/en/latest/?badge=latest
        :alt: Documentation Status




A python capture the flag Game Oriented Multiagent System.


* Free software: GNU General Public License v3
* Documentation: https://pygomas.readthedocs.io
* Requires Python 3.11 to 3.14 and SPADE 4.3


Features
--------

* BDI agents to play a capture the flag game.
* Based on the SPADE Multi-Agent System platform (https://spade-mas.readthedocs.io.)
* Support for different game viewers (pygame, Unity, ncurses...)

===========
Quick Start
===========

Install it (we recommend `uv <https://docs.astral.sh/uv/>`_, ``pip install pygomas`` also works)::

    $ uv tool install pygomas --with-executables-from spade

To run a pygomas game manager together with an embedded XMPP server::

    $ pygomas manager --embedded-xmpp-server --num-players 10 --match-time 120

(or start a standalone XMPP server with ``spade run --host localhost`` and run
``pygomas manager --num-players 10 --match-time 120``; the ``--host`` must match the domain
of the agents' JIDs).

The prepare a JSON file with your agent configuration::

    {
        "host": "localhost",
        "manager": "cmanager",
        "service": "cservice",
        "axis": [
            {
                "rank": "BDISoldier",
                "name": "soldier_axis1",
                "password": "secret",
                "amount": 5
            }
        ],
        "allied": [
            {
                "rank": "BDISoldier",
                "name": "soldier_allied1",
                "password": "secret",
                "amount": 5
            }
        ]
    }


For more complex configuration files run::

    $ pygomas help run


Then run your agents file::

    $ pygomas run --game game.json


To view the game play in real time run::

    $ pygomas render

To dump the game play to a file to be replayed in the future run::

    $ pygomas dump --log my_log_file.log

To replay a game play run::

    $ pygomas replay --game my_log_file.log

Development
-----------

The project is managed with `uv <https://docs.astral.sh/uv/>`_::

    $ uv sync                          # create .venv with runtime + dev dependencies
    $ uv run pytest                    # unit tests
    $ uv run pytest -m integration     # full game with an embedded XMPP server
    $ uv run ruff check pygomas tests

Credits
-------

This package was created with Cookiecutter_ and the `audreyr/cookiecutter-pypackage`_ project template.

.. _Cookiecutter: https://github.com/audreyr/cookiecutter
.. _`audreyr/cookiecutter-pypackage`: https://github.com/audreyr/cookiecutter-pypackage
