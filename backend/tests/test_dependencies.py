import pytest

from ogi.api import dependencies
from ogi.engine.entity_registry import EntityRegistry
from ogi.engine.transform_engine import TransformEngine


@pytest.fixture(autouse=True)
def reset_singletons(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(dependencies, "_transform_engine", None)
    monkeypatch.setattr(dependencies, "_entity_registry", None)


@pytest.mark.parametrize(
    ("getter", "name"),
    [
        (dependencies.get_transform_engine, "Transform engine"),
        (dependencies.get_entity_registry, "Entity registry"),
    ],
)
def test_singleton_getters_raise_when_uninitialized(getter, name: str):
    with pytest.raises(RuntimeError, match=f"{name} has not been initialized"):
        getter()


def test_singleton_getters_return_initialized_instances():
    transform_engine = TransformEngine()
    entity_registry = EntityRegistry.instance()

    dependencies.init_transform_engine(transform_engine)
    dependencies.init_entity_registry(entity_registry)

    assert dependencies.get_transform_engine() is transform_engine
    assert dependencies.get_entity_registry() is entity_registry
