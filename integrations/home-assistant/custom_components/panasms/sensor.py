"""Cached NAS, storage and transfer readings."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    UnitOfDataRate,
    UnitOfInformation,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import Coordinator, NasEntry
from .entity import NasEntity

PARALLEL_UPDATES = 0


def metric(
    key: str, unit: str | None = None, kind: SensorDeviceClass | None = None
) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        translation_key=key.lower(),
        device_class=kind,
        native_unit_of_measurement=unit,
        state_class=SensorStateClass.MEASUREMENT if key != "coolingProfile" else None,
    )


SENSORS = (
    metric("cpu", PERCENTAGE),
    metric("memory", PERCENTAGE),
    metric("systemFree", UnitOfInformation.BYTES, SensorDeviceClass.DATA_SIZE),
    metric("temperature", UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    metric("fan", REVOLUTIONS_PER_MINUTE),
    metric("received", UnitOfDataRate.BYTES_PER_SECOND, SensorDeviceClass.DATA_RATE),
    metric("sent", UnitOfDataRate.BYTES_PER_SECOND, SensorDeviceClass.DATA_RATE),
    metric("activeTasks"),
    metric("raidDegraded"),
    metric("diskWarnings"),
    metric("diskTemperature", UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    metric("storageTotal", UnitOfInformation.BYTES, SensorDeviceClass.DATA_SIZE),
    metric("storageFree", UnitOfInformation.BYTES, SensorDeviceClass.DATA_SIZE),
    metric("coolingProfile"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NasEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        NasSensor(entry.runtime_data, description) for description in SENSORS
    )


class NasSensor(NasEntity, SensorEntity):
    def __init__(self, coordinator: Coordinator, description: SensorEntityDescription):
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | int | str | None:
        return self.coordinator.data.value(self.key)
