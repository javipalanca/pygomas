import json

from pygomas.ontology import Action, Belief, Performative, Service


def test_enum_members_behave_as_plain_strings():
    # Message metadata and JSON bodies rely on members being real str values.
    assert str(Performative.INIT) == "init"
    assert f"{Service.AMMO}" == "fieldops"
    assert isinstance(Belief.NAME, str)
    assert json.dumps({Belief.NAME: "a", Action.X: 1}) == '{"name": "a", "x": 1}'
    assert json.loads('{"name": "medic"}')[Belief.NAME] == Service.MEDIC


def test_protocol_values_are_unique_per_enum():
    for enum in (Action, Belief, Performative, Service):
        values = [m.value for m in enum]
        assert len(values) == len(set(values)), enum
