from dataclasses import asdict, dataclass, field, fields

from pygomas.config import CLASS_SOLDIER


@dataclass
class Rules:
    """The numbers of the game. The defaults are the rules of pygomas 0.6.

    Times are game seconds: the game runs ``tick_rate`` ticks per game second, whatever the
    load of the computer.
    """

    tick_rate: int = 20
    # Perceptions are sent to the troops every this many ticks
    perception_every: int = 2
    match_time: float = 380.0

    max_health: int = 100
    max_ammo: int = 100
    max_power: int = 100
    # Map units per game second
    speed: float = 3.0
    view_radius: float = 50.0
    # Half the angle of the view cone, in radians
    view_angle: float = 1.0

    # Damage of one shot by troop class (classes not listed: default_damage)
    damage: dict = field(default_factory=lambda: {CLASS_SOLDIER: 2})
    default_damage: int = 1
    ammo_per_shot: int = 1
    max_shots_per_command: int = 5
    # Game seconds between two shooting commands of a troop (faster ones are ignored)
    fire_interval: float = 0.1
    miss_probability: float = 0.1
    # Radius of the circle that a shot must cross to hit a troop
    hit_radius: float = 2.0

    pack_quantity: int = 20
    pack_lifetime: float = 25.0
    # Power spent per pack; a troop drops packs while it has this much power
    pack_power: int = 25
    # Packs fall at most this far from the troop (each axis, positive side, as in 0.6)
    pack_offset: float = 5.0
    # A troop takes an object if it is within this distance on both axes
    pickup_distance: float = 3.0
    # Units per game second
    power_regen: float = 1.0
    medic_heal: float = 1.0

    @property
    def dt(self):
        return 1.0 / self.tick_rate

    def damage_of(self, troop_class):
        return self.damage.get(troop_class, self.default_damage)

    def as_dict(self):
        d = asdict(self)
        d["damage"] = {str(k): v for k, v in self.damage.items()}
        return d

    @classmethod
    def from_dict(cls, values):
        """Rules from a dict (game file, replay header); unknown keys raise ValueError."""
        values = dict(values or {})
        names = {f.name for f in fields(cls)}
        unknown = set(values) - names
        if unknown:
            raise ValueError("unknown rules: {}".format(", ".join(sorted(unknown))))
        if "damage" in values:
            values["damage"] = {int(k): int(v) for k, v in values["damage"].items()}
        rules = cls(**values)
        if rules.tick_rate <= 0 or rules.perception_every <= 0:
            raise ValueError("tick_rate and perception_every must be positive")
        return rules
