import json
import time

import pytest
from spade.message import Message

from pygomas.config import TEAM_ALLIED, TEAM_AXIS, TEAM_NONE
from pygomas.manager import Manager, MicroAgent
from pygomas.ontology import Action, Belief, Performative
from pygomas.packs.pack import PACK_MEDICPACK
from pygomas.utils.vector import Vector3D


def behaviour(manager, name):
    return next(b for b in manager.behaviours if type(b).__name__ == name)


def create_message(name, sender, owner_team=TEAM_AXIS, x=50.0, z=60.0):
    msg = Message(to="cmanager@localhost", sender=sender)
    msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.PACK))
    msg.body = json.dumps(
        {
            Belief.NAME: name,
            Belief.TEAM: TEAM_NONE,
            Action.OWNER_TEAM: owner_team,
            Action.ACTION: Action.CREATE,
            Action.TYPE: PACK_MEDICPACK,
            Action.X: x,
            Action.Y: 0,
            Action.Z: z,
        }
    )
    return msg


@pytest.fixture
def manager():
    mgr = Manager(name="cmanager@localhost", map_name="map_arena")
    mgr.map.load_map("map_arena", mgr.config)
    mgr.launch_pack_management_responder_behaviour()
    return mgr


async def test_troop_created_pack_is_a_manager_object(manager):
    responder = behaviour(manager, "PackManagementResponderBehaviour")
    await responder.enqueue(create_message("medicpack_m_1@localhost", "medic@localhost"))
    await responder.run()

    pack = manager.din_objects["medicpack_m_1@localhost"]
    assert not pack.agent_backed
    assert pack.team == TEAM_NONE  # troops see it as packs_in_fov
    assert pack.owner_team == TEAM_AXIS
    assert pack.render_id == 2
    assert pack.expires_at is not None
    stats = manager.game_statistic.team_statistic[TEAM_AXIS].packs[PACK_MEDICPACK]
    assert stats.delivered == 1


async def test_packs_expire_and_count_as_not_taken(manager):
    responder = behaviour(manager, "PackManagementResponderBehaviour")
    await responder.enqueue(create_message("p1", "medic@localhost", owner_team=TEAM_ALLIED))
    await responder.run()
    manager.din_objects["p1"].expires_at = time.monotonic() - 1

    await behaviour(manager, "PackExpiryBehaviour").run()

    assert "p1" not in manager.din_objects
    stats = manager.game_statistic.team_statistic[TEAM_ALLIED].packs[PACK_MEDICPACK]
    assert stats.not_taken == 1


async def test_taking_a_manager_pack_sends_no_message_to_it(manager):
    responder = behaviour(manager, "PackManagementResponderBehaviour")
    await responder.enqueue(create_message("p1", "medic@localhost", x=100, z=100))
    await responder.run()
    troop = MicroAgent()
    troop.jid, troop.team, troop.health = "s@localhost", TEAM_AXIS, 50
    troop.locate.position = Vector3D(x=101, y=0, z=101)
    manager.agents[troop.jid] = troop

    class Recorder:
        sent = []

        async def send(self, msg):
            self.sent.append(msg)

    rec = Recorder()
    packs = await manager.check_objects_at_step(troop.jid, behaviour=rec)

    assert len(packs) == 1 and json.loads(packs[0])[Action.QTY] > 0
    assert rec.sent == []  # no pack agent to notify
    assert "p1" not in manager.din_objects
    stats = manager.game_statistic.team_statistic[TEAM_AXIS].packs[PACK_MEDICPACK]
    assert stats.team_taken == 1
