from dataclasses import dataclass, field


@dataclass
class Event:
    """Something that happened in the game during a tick.

    ``kind`` names it (``"hit"``, ``"died"``, ``"pack_taken"``...), ``troop`` is the troop it
    concerns (None for global events) and ``data`` holds the details. Events are plain data:
    they go to the game mode, to the troops (in their perceptions, if ``to_troop``), to the
    statistics and to the replay file.
    """

    kind: str
    troop: str | None = None
    data: dict = field(default_factory=dict)
    # Whether the troop gets this event in its next perception
    to_troop: bool = False

    def as_dict(self):
        d = {"kind": self.kind}
        if self.troop is not None:
            d["troop"] = self.troop
        d.update(self.data)
        return d
