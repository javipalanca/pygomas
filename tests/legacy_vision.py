"""Reference copy of the manager's vision code before the 0.6.0 performance work.

Used only by tests to check that the optimised version returns exactly the same results.
"""

import math

from loguru import logger

from pygomas.config import MIN_HEALTH
from pygomas.utils.sight import Sight
from pygomas.utils.vector import Vector3D


class LegacyVision:
    def __init__(self, manager):
        self.agents = manager.agents
        self.din_objects = manager.din_objects
        self.map = manager.map

    def get_objects_in_field_of_view(self, id_agent):
        objects_in_sight = list()
        agent = None

        # for k, a in self.agents.items():
        #    if a.jid == id_agent:
        #        agent = a
        #        break
        agent = self.agents[id_agent]

        if agent is None or agent.locate.heading.length() == 0:
            return objects_in_sight

        dot_angle = float(agent.locate.angle)

        # am I watching agents?
        for a in self.agents.values():
            if a.jid == id_agent:
                continue
            if (
                    a.health <= MIN_HEALTH
            ):  # WARNING, we may be interested in seeing dead agents
                continue

            v = Vector3D(v=a.locate.position)
            v.sub(agent.locate.position)

            distance = v.length()

            # check distance
            # get distance to the closest wall
            distance_terrain = self.intersect_with_walls(
                agent.locate.position, v
            )  # a.locate.heading)

            # check distance
            if distance < agent.locate.view_radius and distance < distance_terrain:

                # check angle
                angle = agent.locate.heading.dot(v)
                try:
                    angle /= agent.locate.heading.length() * v.length()
                except ZeroDivisionError:
                    angle = 0

                if angle >= 0:
                    angle = min(1, angle)
                    angle = math.acos(angle)
                    if angle <= dot_angle:
                        s = Sight()
                        s.distance = distance
                        s.m_id = a.jid
                        s.position = a.locate.position
                        s.team = a.team
                        s.type = a.type
                        s.angle = angle
                        s.health = a.health
                        objects_in_sight.append(s)

        # am I watching objects?
        if len(self.din_objects) > 0:

            for din_object in self.din_objects.values():

                v = Vector3D(v=din_object.position)
                v.sub(agent.locate.position)

                distance = v.length()

                # check distance
                # get distance to the closest wall
                distance_terrain = self.intersect_with_walls(
                    agent.locate.position, v
                )  # a.locate.heading)

                if distance < agent.locate.view_radius and distance < distance_terrain:

                    angle = agent.locate.heading.dot(v)
                    try:
                        angle /= agent.locate.heading.length() * v.length()
                    except ZeroDivisionError:
                        angle = 0

                    if angle >= 0:
                        angle = min(1, angle)
                        angle = math.acos(angle)
                        if angle <= dot_angle:
                            s = Sight()
                            s.distance = distance
                            s.m_id = din_object.jid
                            s.position = din_object.position
                            s.team = din_object.team
                            s.type = din_object.type
                            s.angle = angle
                            s.health = -1
                            objects_in_sight.append(s)

        return objects_in_sight

    def intersect_with_walls(self, origin, vector, distance=1e10):
        """
        :param origin:
        :param vector:
        :param distance:
        :return: 0.0 if it does not intersect
        """

        try:

            if vector.length() == 0:
                return 0.0

            step = Vector3D(v=vector)
            step.normalize()
            inc = 0
            sgn = 1.0
            e = 0.0

            if abs(step.x) > abs(step.z):

                if step.z < 0:
                    sgn = -1

                step.x /= abs(step.x)
                step.z /= abs(step.x)
            else:

                if step.x < 0:
                    sgn = -1

                inc = 1
                step.x /= abs(step.z)
                step.z /= abs(step.z)

            error = Vector3D(x=0, y=0, z=0)
            point = Vector3D(v=origin)

            while True:

                if inc == 0:

                    if e + abs(step.z) + 0.5 >= 1:
                        point.z += sgn
                        e -= 1

                    e += abs(step.z)
                    point.x += step.x
                else:

                    if e + abs(step.x) + 0.5 >= 1:
                        point.x += sgn
                        e -= 1

                    e += abs(step.x)
                    point.z += step.z

                if not self.map.can_walk(
                        int(math.floor(point.x)), int(math.floor(point.z))
                ):
                    return error.length()

                if point.x < 0 or point.y < 0 or point.z < 0:
                    break
                if point.x >= (self.map.get_size_x()) or point.z >= (
                        self.map.get_size_z()
                ):
                    break
                error.add(step)
                if error.length() > distance:
                    return error.length()
        except Exception as e:
            logger.error(
                "INTERSECT FAILED: (origin: {}) (vector: {}): {}".format(
                    origin, vector, e
                )
            )

        return 0.0
