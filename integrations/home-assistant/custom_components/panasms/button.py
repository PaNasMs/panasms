"""Commands authorized independently of monitoring."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import COMMANDS
from .coordinator import Coordinator, NasEntry
from .entity import NasEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NasEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    added = set()

    @callback
    def add_authorized() -> None:
        new = [
            key
            for key, scope in COMMANDS.items()
            if key not in added and scope in coordinator.data.scopes
        ]
        if new:
            added.update(new)
            async_add_entities(NasButton(coordinator, key) for key in new)

    entry.async_on_unload(coordinator.async_add_listener(add_authorized))
    add_authorized()


class NasButton(NasEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: Coordinator, key: str):
        super().__init__(coordinator, key)
        self._attr_translation_key = key

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.allowed(self.key)

    async def async_press(self) -> None:
        await self.coordinator.command(self.key)
