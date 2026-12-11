import json
from abc import ABCMeta

from loguru import logger
from spade.agent import Agent
from pygomas.behaviours import OneShotBehaviour
from spade.message import Message

from pygomas.ontology import Performative, Belief

LONG_RECEIVE_WAIT: int = 1000000


class AbstractAgent(object, metaclass=ABCMeta):
    def __init__(self, jid, team=0, service_jid="cservice@localhost"):
        self.services = list()
        self._name = jid
        self.team = team
        self.service_jid = service_jid
        self.alive = True

    async def start(self, auto_register=True, **kwargs):
        # kwargs: SPADE's start() options (timeout, barrier...), used by spade.start_agents
        await Agent.start(self, auto_register=auto_register, **kwargs)
        if self.services:
            for service in self.services:
                logger.info("{} registering service {}".format(self.name, service))
                self.register_service(service)

    async def die(self):
        answers = getattr(self, "data_answers", 0)
        if answers:
            logger.info(
                "[{}] DATA load: {} answers, round trip avg {:.1f} ms max {:.1f} ms, {} resent",
                self.name,
                answers,
                1000 * self.data_rtt_total / answers,
                1000 * self.data_rtt_max,
                self.data_resent,
            )
        await self.deregister_agent()
        self.alive = False
        await self.stop()
        logger.info("Agent {} was stopped.".format(self.name))

    async def send(self, msg):
        if self.is_alive():
            await super().send(msg)

    def register_service(self, service_name):
        class RegisterBehaviour(OneShotBehaviour):
            async def run(self):
                msg = Message(to=self.agent.service_jid)
                msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.REGISTER_SERVICE))
                msg.body = json.dumps({Belief.NAME: service_name, Belief.TEAM: self.agent.team})
                await self.send(msg)

        self.add_behaviour(RegisterBehaviour())

    def deregister_service(self, service_name):
        class DeregisterBehaviour(OneShotBehaviour):
            async def run(self):
                msg = Message(to=self.agent.service_jid)
                msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.DEREGISTER_SERVICE))
                msg.body = json.dumps({Belief.NAME: service_name, Belief.TEAM: self.agent.team})
                await self.send(msg)

        self.add_behaviour(DeregisterBehaviour())

    async def deregister_agent(self):
        class DeregisterAgentBehaviour(OneShotBehaviour):
            async def run(self):
                msg = Message(to=self.agent.service_jid)
                msg.set_metadata(str(Performative.PERFORMATIVE), str(Performative.DEREGISTER_AGENT))
                await self.send(msg)
                logger.info("Agent {}  stopped sends message to deregister to service agent.".format(self.agent.name))

        behav = DeregisterAgentBehaviour()
        self.add_behaviour(behav)
        await behav.join(timeout=5)

    @property
    def name(self):
        return self._name
