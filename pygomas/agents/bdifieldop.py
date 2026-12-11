from pygomas.ontology import Service

from .bditroop import BDITroop, CLASS_FIELDOPS


class BDIFieldOp(BDITroop):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.services.append(Service.AMMO)
        self.eclass = CLASS_FIELDOPS

    def add_custom_actions(self, actions):
        super().add_custom_actions(actions)

        @actions.add(".reload", 0)
        def _reload(agent, term, intention):
            """Drop ammo packs. The manager decides how many (one per POWER_UNIT of power)."""
            self.drop_packs()
            yield

    async def create_ammo_pack(self):
        """Drop ammo packs (same as ``.reload``)."""
        self.drop_packs()
