from pygomas.agents.service import ServiceAgent
from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.ontology import Belief, Service


def descriptor(name, team):
    return {Belief.NAME: name, Belief.TEAM: team}


def test_register_get_deregister_service():
    agent = ServiceAgent(jid="cservice@localhost")
    agent.register_service(descriptor(Service.MEDIC, TEAM_ALLIED), "medic1@localhost")
    agent.register_service(descriptor(Service.MEDIC, TEAM_ALLIED), "medic2@localhost")
    agent.register_service(descriptor(Service.MEDIC, TEAM_AXIS), "medic3@localhost")

    # The questioner is never returned, and teams are isolated.
    assert agent.get_service(descriptor(Service.MEDIC, TEAM_ALLIED), "medic1@localhost") == [
        "medic2@localhost"
    ]
    assert agent.get_service(descriptor(Service.MEDIC, TEAM_AXIS), "x@localhost") == [
        "medic3@localhost"
    ]
    assert agent.get_service(descriptor(Service.AMMO, TEAM_AXIS), "x@localhost") == []

    agent.deregister_service(descriptor(Service.MEDIC, TEAM_ALLIED), "medic2@localhost")
    assert agent.get_service(descriptor(Service.MEDIC, TEAM_ALLIED), "x@localhost") == [
        "medic1@localhost"
    ]


def test_deregister_agent_removes_all_its_services():
    agent = ServiceAgent(jid="cservice@localhost")
    agent.register_service(descriptor(Service.MEDIC, TEAM_AXIS), "a@localhost")
    agent.register_service(descriptor(Service.BACKUP, TEAM_AXIS), "a@localhost")
    agent.register_service(descriptor(Service.BACKUP, TEAM_AXIS), "b@localhost")
    agent.deregister_agent("a@localhost")
    assert agent.get_service(descriptor(Service.MEDIC, TEAM_AXIS), "x@localhost") == []
    assert agent.get_service(descriptor(Service.BACKUP, TEAM_AXIS), "x@localhost") == [
        "b@localhost"
    ]
