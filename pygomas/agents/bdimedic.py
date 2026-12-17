from pygomas.ontology import Service

from .bditroop import BDITroop, CLASS_MEDIC


class BDIMedic(BDITroop):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.services.append(Service.MEDIC)
        self.eclass = CLASS_MEDIC

    def add_custom_actions(self, actions):
        super().add_custom_actions(actions)

        @actions.add(".cure", 0)
        def _cure(agent, term, intention):
            """Drop medic packs. The manager decides how many (one per POWER_UNIT of power)."""
            self.drop_packs()
            yield

    async def create_medic_pack(self):
        """Drop medic packs (same as ``.cure``)."""
        self.drop_packs()



