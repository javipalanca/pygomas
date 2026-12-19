import json

import pytest

from pygomas.agents import service as module
from pygomas.agents.service import ServiceAgent
from pygomas.config import TEAM_ALLIED, TEAM_AXIS
from pygomas.ontology import Belief, Performative, Service

from .test_protocol import behaviour_of, message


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


# --- the behaviours of the service agent ---------------------------------------------------

SERVICE = "cservice@localhost"


def request(body, performative, sender="a@localhost"):
    msg = message(body, sender=sender, to=SERVICE)
    msg.set_metadata(str(Performative.PERFORMATIVE), str(performative))
    return msg


@pytest.fixture
def service():
    return ServiceAgent(jid=SERVICE, password="secret")


async def run(agent, behaviour_class, *msgs):
    behaviour = behaviour_of(agent, behaviour_class(), list(msgs))
    for _ in msgs:
        await behaviour.run()
    await behaviour.run()  # nothing arrives: nothing happens
    return behaviour.sent


async def test_service_behaviours(service):
    medic = descriptor(Service.MEDIC, TEAM_ALLIED)
    await run(
        service,
        module.RegisterServiceBehaviour,
        request(medic, Performative.REGISTER_SERVICE, "m@localhost"),
        request(
            descriptor(Service.AMMO, TEAM_ALLIED), Performative.REGISTER_SERVICE, "f@localhost"
        ),
        request(
            descriptor(Service.BACKUP, TEAM_ALLIED), Performative.REGISTER_SERVICE, "s@localhost"
        ),
        request(descriptor("radio", TEAM_ALLIED), Performative.REGISTER_SERVICE, "r@localhost"),
        request("not json", Performative.REGISTER_SERVICE),
    )
    sent = await run(
        service,
        module.GetServiceBehaviour,
        request(medic, Performative.GET),
        request(descriptor(Service.AMMO, TEAM_ALLIED), Performative.GET),
        request(descriptor(Service.BACKUP, TEAM_ALLIED), Performative.GET),
        request(descriptor("radio", TEAM_ALLIED), Performative.GET),
        request("[]", Performative.GET),
    )
    performatives = [m.get_metadata(str(Performative.PERFORMATIVE)) for m in sent]
    assert performatives == [
        str(Performative.CFM), str(Performative.CFA), str(Performative.CFB), "radio",
    ]  # fmt: skip
    assert [json.loads(m.body) for m in sent] == [
        ["m@localhost"], ["f@localhost"], ["s@localhost"], ["r@localhost"],
    ]  # fmt: skip
    await run(
        service,
        module.DeregisterServiceBehaviour,
        request(medic, Performative.DEREGISTER_SERVICE, "m@localhost"),
        request("{}", Performative.DEREGISTER_SERVICE),
    )
    assert service.get_service(medic, "a@localhost") == []
    await run(
        service,
        module.DeregisterAgentBehaviour,
        request("", Performative.DEREGISTER_AGENT, "f@localhost"),
    )
    assert service.get_service(descriptor(Service.AMMO, TEAM_ALLIED), "a@localhost") == []


async def test_service_setup_adds_its_behaviours(service):
    await service.setup()
    assert len(service.behaviours) == 4
