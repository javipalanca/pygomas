"""The results of a match as data (``pygomas manager --results FILE``, tournaments)."""

from pygomas import __version__
from pygomas.config import PACK_AMMOPACK, PACK_MEDICPACK, TEAM_ALLIED, TEAM_AXIS
from pygomas.game.modes import TEAM_NAMES

FORMAT = "pygomas-results"


def _pack(p):
    return {
        "delivered": p.delivered,
        "team_taken": p.team_taken,
        "enemy_taken": p.enemy_taken,
        "not_taken": p.not_taken,
    }


def match_results(world, map_name):
    """A JSON-ready summary of a finished (or stopped) match."""
    result = world.result or {"winner": None, "reason": "unfinished", "time": world.time}
    teams = {}
    for team in (TEAM_ALLIED, TEAM_AXIS):
        stats = world.stats.team_statistic[team]
        troops = [t for t in world.troops.values() if t.team == team]
        teams[TEAM_NAMES[team]] = {
            "team": team,
            "troops": len(troops),
            "alive": sum(1 for t in troops if t.alive),
            "health": sum(t.health for t in troops if t.alive),
            "shots": stats.total_shots,
            "enemy_hits": stats.enemy_hit_shots,
            "team_hits": stats.team_hit_shots,
            "missed": stats.failed_shots,
            "flag_taken": stats.total_objective_taken,
            "flag_lost": stats.total_objective_lost,
            "medic_packs": _pack(stats.packs[PACK_MEDICPACK]),
            "ammo_packs": _pack(stats.packs[PACK_AMMOPACK]),
        }
    winner = result["winner"]
    return {
        "format": FORMAT,
        "pygomas": __version__,
        "map": map_name,
        "mode": world.mode.name,
        "seed": world.seed,
        "rules": world.rules.as_dict(),
        "winner": winner,
        "winner_name": TEAM_NAMES.get(winner) if winner is not None else None,
        "reason": result["reason"],
        "time": round(result["time"], 2),
        "teams": teams,
        "troops": [
            {
                "name": t.local,
                "team": t.team,
                "type": t.type,
                "alive": t.alive,
                "health": t.health,
                "ammo": t.ammo,
            }
            for t in world.troops.values()
        ],
    }
