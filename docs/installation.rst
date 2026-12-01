.. highlight:: shell

============
Installation
============


Stable release
--------------

pygomas requires Python 3.10 or newer. To install it as a command line tool with
`uv`_ (it also exposes SPADE's ``spade`` command, used to run a XMPP server):

.. code-block:: console

    $ uv tool install pygomas --with-executables-from spade

Or with pip, inside a virtual environment:

.. code-block:: console

    $ pip install pygomas

This is the preferred method to install pygomas, as it will always install the most recent stable release.

If you don't have `pip`_ installed, this `Python installation guide`_ can guide
you through the process.

.. _uv: https://docs.astral.sh/uv/
.. _pip: https://pip.pypa.io
.. _Python installation guide: http://docs.python-guide.org/en/latest/starting/installation/


From sources
------------

The sources for pygomas can be downloaded from the `Github repo`_.

You can either clone the public repository:

.. code-block:: console

    $ git clone https://github.com/javipalanca/pygomas

Or download the `tarball`_:

.. code-block:: console

    $ curl  -OL https://github.com/javipalanca/pygomas/tarball/master

Once you have a copy of the source, you can set up a development environment with `uv`_:

.. code-block:: console

    $ uv sync
    $ uv run pygomas --help

or install it with pip:

.. code-block:: console

    $ pip install .


.. _Github repo: https://github.com/javipalanca/pygomas
.. _tarball: https://github.com/javipalanca/pygomas/tarball/master
