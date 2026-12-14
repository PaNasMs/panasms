"""Device identity shared by every interface of a NAS."""

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import DOMAIN
from .coordinator import Coordinator


class NasEntity(CoordinatorEntity[Coordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: Coordinator, key: str):
        super().__init__(coordinator)
        data = coordinator.data
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, data.nas_id)}, manufacturer="PaNasMs", name=data.name
        )
        self._attr_unique_id = f"{data.nas_id}_{key}"
        self.key = key

    @property
    def available(self) -> bool:
        return (
            super().available
            and not self.coordinator.revoked
            and not self.coordinator.data.stale
        )
