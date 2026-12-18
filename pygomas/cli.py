# -*- coding: utf-8 -*-

"""Console script for pygomas."""

import asyncio
import logging
import os
import random
import string

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "hide"
import json
import time
import socket
import sys
from importlib import import_module

from loguru import logger
import click

import spade
from spade.agent import ConnectionFailure
from spade_bdi.bdi import AslProgramError

from pygomas.render import renderlite
from .config import TEAM_ALLIED, TEAM_AXIS
from pygomas.agents.bdifieldop import BDIFieldOp
from pygomas.agents.bdimedic import BDIMedic
from pygomas.agents.bdisoldier import BDISoldier
from .manager import Manager
from .game import Rules
from .game.replay import read_replay
from .web.viewer import (
    DEFAULT_HOST as DEFAULT_WEB_HOST,
    DEFAULT_PORT as DEFAULT_WEB_PORT,
    WebViewer,
)

EMBEDDED_XMPP_DOMAIN = "localhost"

help_config = json.dumps(
    {
        "host": "localhost",
        "manager": "cmanager",
        "service": "cservice",
        "axis": [
            {
                "rank": "BDISoldier",
                "name": "soldier_axis1",
                "password": "secret",
                "asl": "myASL/mybditroop.asl",
            },
            {
                "rank": "BDIMedic",
                "name": "medic_axis1",
                "password": "secret",
                "asl": "myASL/mymedic.asl",
            },
            {
                "rank": "BDIFieldOp",
                "name": "fieldops_axis1",
                "password": "secret",
                "asl": "myASL/myfieldops.asl",
            },
        ],
        "allied": [
            {
                "rank": "mytroops.MySoldier",
                "name": "soldier_allied1",
                "password": "secret",
                "asl": "myASL/mybditroop.asl",
            },
            {
                "rank": "mytroops.MyMedic",
                "name": "medic_allied1",
                "password": "secret",
                "asl": "myASL/mymedic.asl",
            },
            {
                "rank": "mytroops.MyFieldOp",
                "name": "fieldops_allied1",
                "password": "secret",
                "amount": 2,
                "asl": "myASL/myfieldops.asl",
            },
        ],
    },
    indent=4,
)


@click.group()
def cli():
    pass


@cli.command()
@click.option(
    "-j",
    "--jid",
    default="cmanager@localhost",
    help="XMPP manager's JID (default=cmanager@localhost).",
)
@click.option("-p", "--password", default="secret", help="Manager's password (default=secret).")
@click.option(
    "-np",
    "--num-players",
    help="Number of players (required).",
    required=True,
    type=int,
)
@click.option("-m", "--map", "map_name", default="map_01", help="Map name (default=map_01).")
@click.option(
    "-mp",
    "--map-path",
    "map_path",
    default=None,
    help="The path to your custom maps directory.",
)
@click.option(
    "-sj",
    "--service-jid",
    default="cservice@localhost",
    help="XMPP Service agent's JID (default=cservice@localhost).",
)
@click.option(
    "-sp",
    "--service-password",
    default="secret",
    help="Service agent's password (default=secret).",
)
@click.option(
    "-t",
    "--match-time",
    default=360,
    help="Max time in seconds for a match, counted once every player has joined (default=360).",
    type=int,
)
@click.option(
    "--fps",
    default=33,
    help="Frame rate in seconds per frame to inform renders (default=33).",
    type=float,
)
@click.option(
    "--port",
    default=8001,
    help="Port to connect with renders (default=8001).",
    type=int,
)
@click.option(
    "--stats-file",
    default="pygomas_stats.txt",
    help="File where the end-of-game statistics are written (default=pygomas_stats.txt, "
    "relative to the current directory).",
    type=click.Path(dir_okay=False),
)
@click.option(
    "--render-host",
    default="127.0.0.1",
    help="Address where the renders connect (default=127.0.0.1, only this machine). "
    "Use 0.0.0.0 to accept renders from other machines.",
)
@click.option(
    "--xmpp-port",
    default=5222,
    help="Client port of the XMPP server (default=5222). With --embedded-xmpp-server, its "
    "server-to-server port is this one + 47 (5269 by default).",
    type=int,
)
@click.option(
    "--embedded-xmpp-server",
    is_flag=True,
    default=False,
    help="Start SPADE's embedded XMPP server (domain 'localhost') in this process. "
    "All JIDs must then be '<name>@localhost'.",
)
@click.option(
    "--replay",
    "replay_path",
    default=None,
    help="Record the match in this replay file (gzip JSON lines). "
    "Watch it later with 'pygomas replay FILE'.",
    type=click.Path(dir_okay=False, writable=True),
)
@click.option(
    "--web-port",
    default=DEFAULT_WEB_PORT,
    help="Port of the web viewer (default={}). Open http://<web-host>:<port>/ "
    "in a browser to watch the match.".format(DEFAULT_WEB_PORT),
    type=int,
)
@click.option(
    "--web-host",
    default=DEFAULT_WEB_HOST,
    help="Address of the web viewer (default=127.0.0.1, only this machine). "
    "Use 0.0.0.0 to show the match to other machines (a classroom projector...).",
)
@click.option("--no-web", is_flag=True, default=False, help="Do not start the web viewer.")
@click.option(
    "--models",
    "models_dir",
    default=None,
    envvar="PYGOMAS_MODELS",
    help="A directory with 3D models (glTF) and their manifest.json for the 3D view of the "
    "web viewer (or the PYGOMAS_MODELS environment variable).",
    type=click.Path(exists=True, file_okay=False),
)
@click.option(
    "--seed",
    default=None,
    type=int,
    help="Seed of the game's random numbers (spawn points, missed shots, pack positions). "
    "Recorded in the replay and the results.",
)
@click.option(
    "--rules",
    "rules_file",
    default=None,
    type=click.Path(exists=True, dir_okay=False),
    help="JSON file that changes rules of the game, e.g. "
    '{"speed": 2.5, "view_radius": 60, "damage": {"1": 3}}.',
)
@click.option(
    "--results",
    "results_file",
    default=None,
    type=click.Path(dir_okay=False),
    help="Write the result and the statistics of the match to this JSON file.",
)
@click.option(
    "-v",
    "--verbose",
    count=True,
    help="Show verbose debug level: -v level 1, -vv level 2, -vvv level 3, -vvvv level 4",
)
def manager(
    jid,
    password,
    num_players,
    map_name,
    map_path,
    service_jid,
    service_password,
    match_time,
    fps,
    port,
    stats_file,
    render_host,
    xmpp_port,
    embedded_xmpp_server,
    replay_path,
    web_port,
    web_host,
    no_web,
    models_dir,
    seed,
    rules_file,
    results_file,
    verbose,
):
    """Run the manager which controls the game."""
    click.echo("Running manager agent {}".format(jid))

    if embedded_xmpp_server:
        for _jid in (jid, service_jid):
            if _jid.split("@")[-1] != EMBEDDED_XMPP_DOMAIN:
                raise click.BadParameter(
                    f"'{_jid}': the embedded XMPP server only serves "
                    f"'@{EMBEDDED_XMPP_DOMAIN}' JIDs."
                )

    set_verbosity(verbose)
    rules = load_rules(rules_file)

    manager_agent = Manager(
        players=int(num_players),
        name=jid,
        passwd=password,
        map_name=map_name,
        map_path=map_path,
        service_jid=service_jid,
        service_passwd=service_password,
        match_time=match_time,
        fps=fps,
        port=port,
        stats_file=stats_file,
        render_host=render_host,
        xmpp_port=xmpp_port,
        replay_path=replay_path,
        web_viewer=None if no_web else WebViewer(host=web_host, port=web_port, models=models_dir),
        rules=rules,
        seed=seed,
        results_file=results_file,
    )

    async def main(agent):
        if embedded_xmpp_server:
            # SPADE removes every loguru sink when it starts its embedded server.
            set_verbosity(verbose)
        await agent.start()
        await spade.wait_until_finished(agent)

    options = None
    if embedded_xmpp_server and xmpp_port != 5222:
        options = {"client_port": xmpp_port, "server_port": xmpp_port + 47}
    run_spade(
        main(manager_agent),
        embedded_xmpp_server=embedded_xmpp_server,
        xmpp_server_options=options,
    )

    return 0


@cli.command()
@click.option(
    "-g",
    "--game",
    help="JSON file with game config (pygomas help run to get a sample)",
    type=click.Path(exists=True),
)
@click.option(
    "-mp",
    "--map-path",
    "map_path",
    default=None,
    help="The path to your custom maps directory.",
)
@click.option(
    "--xmpp-port",
    default=None,
    help='Port of the XMPP server (default: "xmpp_port" of the game file, or 5222).',
    type=int,
)
@click.option(
    "-v",
    "--verbose",
    count=True,
    help="Show verbose debug level: -v level 1, -vv level 2, -vvv level 3, -vvvv level 4",
)
@click.option(
    "--seed",
    default=None,
    type=int,
    help='Seed of the troops\' random numbers (default: "seed" of the game file, or none). '
    "Every troop gets its own sequence.",
)
@click.option(
    "--wait",
    default=60.0,
    show_default=True,
    type=float,
    help="Seconds to wait for the XMPP server (the manager) to be up before giving up.",
)
@click.option(
    "-p",
    "--processes",
    default=1,
    show_default=True,
    type=click.IntRange(min=1),
    help="Split the troops among this many processes (one CPU each). A process runs about "
    "100 troops at full speed.",
)
def run(game, map_path, xmpp_port, verbose, seed, wait, processes):
    """Run a JSON game file with the player's definition."""

    set_verbosity(verbose)

    try:
        with open(game) as f:
            config = json.load(f)
    except json.decoder.JSONDecodeError:
        click.echo(
            "{} must be a valid JSON file. Run pygomas help run to see an example.".format(game)
        )
        return -1

    default = {
        "host": "localhost",
        "manager": "cmanager",
        "service": "cservice",
        "xmpp_port": 5222,
        "axis": [],
        "allied": [],
        "seed": None,
    }
    for key in default.keys():
        if key not in config:
            config[key] = default[key]

    host = config["host"]
    port = xmpp_port if xmpp_port is not None else int(config["xmpp_port"])
    if seed is None and config["seed"] is not None:
        seed = int(config["seed"])
    if seed is not None:
        random.seed(seed)  # for Python code of the players that uses the random module
    if processes > 1:
        if not wait_for_server(host, port, wait):
            raise click.ClickException(
                f"nothing answers at {host}:{port} after {wait:g} s. Start the manager first."
            )
        sys.exit(run_in_processes(config, processes, map_path, port, verbose, seed))
    manager_jid = "{}@{}".format(config["manager"], host)
    service_jid = "{}@{}".format(config["service"], host)

    troops = list()

    for troop in config["axis"]:
        new_troops = create_troops(
            troop, host, manager_jid, service_jid, map_path, team=TEAM_AXIS, port=port, seed=seed
        )
        troops += new_troops

    for troop in config["allied"]:
        new_troops = create_troops(
            troop, host, manager_jid, service_jid, map_path, team=TEAM_ALLIED, port=port, seed=seed
        )
        troops += new_troops

    if not wait_for_server(host, port, wait):
        raise click.ClickException(
            f"nothing answers at {host}:{port} after {wait:g} s. Start the manager first "
            f"(e.g. 'pygomas manager --embedded-xmpp-server -np {len(troops)}') and check that "
            "it did not stop with an error."
        )
    run_spade(run_agents(troops))
    return 0


def wait_for_server(host, port, timeout):
    """Wait until something listens at host:port (the XMPP server). False after timeout."""
    deadline = time.monotonic() + max(0.0, timeout)
    told = False
    while True:
        # Never longer than the time left (on Windows a refused connection takes seconds)
        left = deadline - time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=min(1.0, max(0.1, left))):
                return True
        except OSError:
            if not told:  # also when the first attempt used up the whole wait
                click.echo(f"Waiting for the XMPP server at {host}:{port} (start the manager)...")
                told = True
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))


def split_game(config, processes):
    """Split the troops of a game file into ``processes`` game files of about the same size.

    The troops keep their names: a part of an entry gets ``"first"`` (the number of its
    first troop) and its ``"amount"``.
    """
    troops = []
    for team in ("axis", "allied"):
        for entry in config[team]:
            entry = dict(entry)
            if "name" not in entry:
                entry["name"] = "".join(random.choice(string.ascii_lowercase) for _ in range(10))
            first = int(entry.get("first", 0))
            for i in range(int(entry.get("amount", 1))):
                troops.append((team, entry, first + i))
    total = len(troops)
    parts = [dict(config, axis=[], allied=[]) for _ in range(min(processes, max(total, 1)))]
    for k, (team, entry, i) in enumerate(troops):
        part = parts[k * len(parts) // total]
        last = part[team][-1] if part[team] else None
        if last is not None and last["name"] == entry["name"] and last["first"] + last["amount"] == i:
            last["amount"] += 1
        else:
            part[team].append(dict(entry, first=i, amount=1))
    return parts


def run_in_processes(config, processes, map_path, port, verbose, seed):
    """Run the troops of a game in several ``pygomas run`` processes; the worst exit code."""
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory(prefix="pygomas-run-") as tmp:
        children = []
        for n, part in enumerate(split_game(config, processes)):
            path = os.path.join(tmp, f"part{n}.json")
            with open(path, "w") as f:
                json.dump(part, f)
            args = [sys.executable, "-m", "pygomas.cli", "run", "-g", path, "--xmpp-port", str(port)]
            if map_path:
                args += ["--map-path", map_path]
            if seed is not None:
                args += ["--seed", str(seed)]
            if verbose:
                args.append("-" + "v" * verbose)
            count = sum(e["amount"] for team in ("axis", "allied") for e in part[team])
            click.echo(f"Process {n + 1}: {count} troops")
            children.append(subprocess.Popen(args))
        codes = []
        try:
            for child in children:
                codes.append(child.wait())
        except KeyboardInterrupt:  # the children got the Ctrl+C too
            codes = [child.wait() for child in children]
        return max(codes, default=0)


def create_troops(troop, host, manager_jid, service_jid, map_path, team, port=5222, seed=None):
    this_dir, _ = os.path.split(__file__)
    asl_path = f"{this_dir}{os.sep}ASL{os.sep}"
    asl = {
        "BDISoldier": asl_path + "bdisoldier.asl",
        "BDIMedic": asl_path + "bdimedic.asl",
        "BDIFieldOp": asl_path + "bdifieldop.asl",
    }
    assert "rank" in troop, "You must provide a rank for every troop"
    assert "password" in troop, "You must provide a password for every troop"

    name = (
        troop["name"]
        if "name" in troop
        else "".join(random.choice(string.ascii_lowercase) for _ in range(10))
    )

    amount = troop["amount"] if "amount" in troop else 1
    first = int(troop.get("first", 0))  # the number of the first troop (see split_game)
    new_troops = list()
    _class = load_class(troop["rank"])
    for i in range(first, first + amount):
        jid = "{}_{}@{}".format(name, i, host)
        try:
            agent_asl = troop["asl"] if "asl" in troop else asl[troop["rank"]]
        except KeyError:
            click.secho(f"No valid ASL file provided for agent {name}", fg="red", err=True)
            raise click.Abort() from None

        if not os.path.isfile(agent_asl):
            raise click.ClickException(f"the ASL program {agent_asl} of {jid} does not exist")
        try:
            new_troop = _class(
                jid=jid,
                passwd=troop["password"],
                asl=agent_asl,
                team=team,
                map_path=map_path,
                manager_jid=manager_jid,
                service_jid=service_jid,
                port=port,
                **({"seed": seed} if seed is not None else {}),
            )
        except AslProgramError as e:
            # Reported before any troop connects, with the line of each problem.
            raise click.ClickException(
                f"the ASL program {agent_asl} of {jid} has errors: {e}"
            ) from None
        new_troops.append(new_troop)
    return new_troops


@cli.command()
@click.option(
    "--ip",
    default="localhost",
    help="Manager's address to connect the render (default=localhost).",
    type=str,
)
@click.option(
    "--port",
    default=8001,
    help="Manager's port to connect the render (default=8001).",
    type=int,
)
@click.option("--maps", default=None, help="The path to your custom maps directory.")
@click.option("--text", is_flag=True, help="Use the curses text render.")
def render(ip, port, maps, text):
    """Show the render to visualize a game."""
    viewer = renderlite.Render(address=ip, port=port, maps=maps, text=text)
    viewer.main()


@cli.command()
@click.option(
    "--ip",
    default="localhost",
    help="Manager's address to connect the dumper (default=localhost).",
    type=str,
)
@click.option(
    "--port",
    default=8001,
    help="Manager's port to connect the dumper (default=8001).",
    type=int,
)
@click.option("--log", default="/tmp/tv.log", help="File to save the game.")
def dump(ip, port, log):
    """Dump a game play to a file, in order to be replayed later."""
    viewer = renderlite.Render(address=ip, port=port, dump=True, log=log)
    viewer.main()


@cli.command()
@click.argument("file", required=False, type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--log",
    help="An old dump file (pygomas dump) to replay with the pygame render.",
    type=click.Path(exists=True),
)
@click.option(
    "-f",
    "--fps",
    default=0.033,
    help="Frame rate speed to replay the game in seconds per frame.",
    type=float,
)
@click.option("--maps", default=None, help="The path to your custom maps directory.")
@click.option(
    "--web-port",
    default=DEFAULT_WEB_PORT,
    help="Port of the web viewer (default={}).".format(DEFAULT_WEB_PORT),
    type=int,
)
@click.option("--web-host", default=DEFAULT_WEB_HOST, help="Address of the web viewer.")
@click.option(
    "--models",
    "models_dir",
    default=None,
    envvar="PYGOMAS_MODELS",
    help="A directory with 3D models (glTF) and their manifest.json for the 3D view of the "
    "web viewer (or the PYGOMAS_MODELS environment variable).",
    type=click.Path(exists=True, file_okay=False),
)
def replay(file, log, fps, maps, web_port, web_host, models_dir):
    """Watch a replay file (recorded with 'pygomas manager --replay FILE') in the browser.

    With --log, replay an old dump file with the pygame render instead.
    """
    if file is None and log is None:
        raise click.UsageError("Give a replay FILE (or --log for an old dump file).")
    if file is not None:
        try:
            head, frames, result = read_replay(file)
        except (OSError, ValueError) as e:
            raise click.ClickException(str(e)) from None
        click.echo(
            "{}: {} on {}, {} troops, {} frames, {}".format(
                file,
                head["mode"],
                head["map_name"],
                len(head["troops"]),
                len(frames),
                "winner: {}".format(result["winner"]) if result else "unfinished",
            )
        )
        try:
            asyncio.run(serve_replay(file, web_host, web_port, models_dir))
        except KeyboardInterrupt:
            pass
        return
    viewer = renderlite.Render(maps=maps, dump=False, replay=True, log=log, wait_fps=fps)
    viewer.main()


@cli.command()
@click.option(
    "-c",
    "--config",
    "config_file",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Tournament file (JSON). Run 'pygomas help tournament' to see an example.",
)
@click.option(
    "-j",
    "--jobs",
    default=1,
    type=click.IntRange(1, 64),
    help="Matches played at the same time (default=1). Each one uses its own XMPP server.",
)
@click.option("--dry-run", is_flag=True, help="Only list the matches.")
def tournament(config_file, jobs, dry_run):
    """Play every team against every other team, on every map and on both sides."""
    from . import tournament as tour

    try:
        config = tour.load_tournament(config_file)
    except tour.TournamentError as e:
        raise click.ClickException(str(e)) from None
    matches = config.matches()
    click.echo(
        "{} teams, {} maps, {} round(s): {} matches of {} s".format(
            len(config.teams), len(config.maps), config.rounds, len(matches), config.match_time
        )
    )
    if dry_run:
        for match in matches:
            click.echo("  {}  (seed {})".format(match.name, match.seed))
        return

    def report(match, row, total):
        if row["error"]:
            outcome = click.style("error: " + row["error"], fg="red")
        else:
            outcome = "{} wins ({})".format(row["winner"], row["reason"]) if row["winner"] else (
                "draw ({})".format(row["reason"])
            )
        click.echo("[{}/{}] {}: {}".format(match.number, total, match.name, outcome))

    rows, standings = tour.run_tournament(config, jobs=jobs, on_result=report)
    click.echo()
    click.echo(tour.format_ranking(standings))
    click.echo("\nResults, logs and replays in {}".format(config.output))
    if any(row["error"] for row in rows):
        raise SystemExit(1)


@cli.command()
@click.argument("subcommand")
@click.pass_context
def help(ctx, subcommand):
    """Show help about the other commands."""
    subcommand_obj = cli.get_command(ctx, subcommand)
    if subcommand_obj is None:
        click.echo("I don't know that command.")
    elif subcommand == "run":
        click.echo(subcommand_obj.get_help(ctx))
        click.echo("Game config JSON example: ")
        click.echo(help_config)
    elif subcommand == "tournament":
        from . import tournament as tour

        click.echo(subcommand_obj.get_help(ctx))
        click.echo(tour.__doc__)
    else:
        click.echo(subcommand_obj.get_help(ctx))


async def serve_replay(path, host, port, models=None):
    viewer = WebViewer.from_replay(path, host=host, port=port, models=models)
    try:
        await viewer.start()
    except OSError as e:
        raise click.ClickException("Cannot start the web viewer: {}".format(e)) from None
    click.echo("Open {} in a browser (Ctrl+C to quit)".format(viewer.url))
    try:
        await asyncio.Event().wait()
    finally:
        await viewer.stop()


def load_rules(path):
    """Rules of the game, with the changes of a JSON file (None: the default rules)."""
    if path is None:
        return None
    try:
        with open(path) as f:
            values = json.load(f)
        if isinstance(values, dict) and "match_time" in values:
            raise ValueError("the match time is given with -t/--match-time, not in the rules")
        return Rules.from_dict(values)
    except (OSError, TypeError, ValueError) as e:
        raise click.ClickException("{}: {}".format(path, e)) from None


def run_spade(main, **kwargs):
    """``spade.run`` with a short message instead of a traceback when the XMPP server
    cannot be reached."""
    try:
        spade.run(main, **kwargs)
    except ConnectionFailure as e:
        raise click.ClickException(str(e)) from None


# Seconds a troop may take to connect once SPADE lets it try (SPADE lets 100 at a time):
# a busy server takes longer than SPADE's default 10 s to log in hundreds of troops.
CONNECT_TIMEOUT = 60


async def run_agents(troops):
    # No SPADE barrier: the troops talk only to the manager, and the manager starts the
    # match once every troop has joined. (SPADE 4.3's barrier sends a presence between
    # every pair of agents, which with a few hundred troops blocks the process for longer
    # than the connection timeout.)
    started = await asyncio.gather(
        *(t.start(timeout=CONNECT_TIMEOUT) for t in troops), return_exceptions=True
    )
    errors = [r for r in started if isinstance(r, BaseException)]
    if errors:
        await asyncio.gather(*(t.stop() for t in troops if t.is_alive()))
        raise errors[0]
    # spade.run() stops every agent as soon as this coroutine returns.
    await spade.wait_until_finished(troops)


def load_class(class_path):
    """
    Tricky method that imports a class form a string.
    Args:
        class_path (str): the path where the class to be imported is.
    Returns:
        class: the class imported and ready to be instantiated.
    """
    ranks = {"BDISoldier": BDISoldier, "BDIMedic": BDIMedic, "BDIFieldOp": BDIFieldOp}

    if class_path in ranks:
        return ranks[class_path]
    else:
        sys.path.append(os.getcwd())
        module_path, class_name = class_path.rsplit(".", 1)
        mod = import_module(module_path)
        return getattr(mod, class_name)


def set_verbosity(verbose):
    logger.remove()
    if verbose == 0:
        level = "SUCCESS"
    elif verbose == 1:
        level = "INFO"
    else:
        level = "TRACE"

    def _filter(record):
        # The embedded XMPP server (pyjabber) also logs through loguru.
        name = record["name"] or ""
        return verbose > 3 or not name.startswith("pyjabber")

    logger.add(sys.stderr, level=level, filter=_filter)

    # SPADE 4 uses the "SPADE" and "spade.*" loggers; slixmpp replaced aioxmpp.
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    logging.getLogger("SPADE").setLevel(logging.WARNING)
    logging.getLogger("spade").setLevel(logging.WARNING)
    logging.getLogger("slixmpp").setLevel(logging.WARNING)
    if verbose > 2:
        logging.getLogger("SPADE").setLevel(logging.INFO)
        logging.getLogger("spade").setLevel(logging.INFO)
    if verbose > 3:
        logging.getLogger("SPADE").setLevel(logging.DEBUG)
        logging.getLogger("spade").setLevel(logging.DEBUG)
        logging.getLogger("slixmpp").setLevel(logging.INFO)


if __name__ == "__main__":
    sys.exit(cli())  # pragma: no cover
