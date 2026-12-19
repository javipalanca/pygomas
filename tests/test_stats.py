from types import SimpleNamespace as Obj

from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.packs.pack import PACK_AMMOPACK, PACK_MEDICPACK, PACK_OBJPACK
from pygomas.stats import GameStatistic


def pack(type_, team):
    return Obj(type=type_, team=team)


def test_statistics_of_a_match():
    stats = GameStatistic()
    for type_ in (PACK_MEDICPACK, PACK_AMMOPACK):
        for _ in range(4):
            stats.pack_created(pack(type_, TEAM_ALLIED), TEAM_ALLIED)
        stats.pack_taken(pack(type_, TEAM_ALLIED), TEAM_ALLIED)
        stats.pack_taken(pack(type_, TEAM_ALLIED), TEAM_AXIS)
        stats.pack_destroyed(pack(type_, TEAM_ALLIED))
    stats.pack_created(pack(PACK_OBJPACK, TEAM_AXIS), TEAM_AXIS)  # not a pack of a troop
    stats.pack_destroyed(pack(PACK_OBJPACK, TEAM_AXIS))
    stats.pack_taken(pack(PACK_OBJPACK, 0), TEAM_ALLIED)
    stats.pack_taken(pack(PACK_OBJPACK, 0), TEAM_AXIS)
    stats.objective_lost(TEAM_AXIS)
    stats.shoot(None, TEAM_ALLIED)
    stats.shoot(Obj(team=TEAM_ALLIED), TEAM_ALLIED)
    stats.shoot(Obj(team=TEAM_AXIS), TEAM_ALLIED)
    stats.shoot(Obj(team=TEAM_ALLIED), TEAM_AXIS)
    stats.calculate_data(2, 0, 150, 0)
    allied, axis = stats.team_statistic[TEAM_ALLIED], stats.team_statistic[TEAM_AXIS]
    assert allied.packs[PACK_MEDICPACK].delivered == 4
    assert allied.packs[PACK_MEDICPACK].team_taken == 1
    assert allied.packs[PACK_MEDICPACK].enemy_taken == 1
    assert allied.medic_efficiency == allied.fieldops_efficiency == 0.75
    assert allied.medic_anti_efficiency == allied.fieldops_anti_efficiency == 0.25
    assert allied.army_efficiency == 1.0 and allied.army_anti_efficiency == 2.0
    assert (
        allied.total_shots,
        allied.failed_shots,
        allied.team_hit_shots,
        allied.enemy_hit_shots,
    ) == (3, 1, 1, 1)
    assert (
        allied.total_objective_taken,
        axis.total_objective_lost,
        axis.total_objective_taken,
    ) == (1, 2, 1)
    assert allied.average_health == 75 and axis.average_health == 0
    assert axis.army_efficiency == 1.0 - 2 / 1
    stats.match_duration = 61
    text = stats.dumps("ALLIED")
    assert text.startswith("Winner Team: ALLIED\nDuration: [0:01:01]")
    assert "Statistics for AXIS TEAM" in text and "* Delivered:   \t4" in text


def test_statistics_without_anything():
    stats = GameStatistic()
    stats.calculate_data(0, 3, 0, 300)
    axis = stats.team_statistic[TEAM_AXIS]
    assert axis.average_health == 100
    assert axis.medic_efficiency == axis.army_efficiency == axis.army_anti_efficiency == 0
