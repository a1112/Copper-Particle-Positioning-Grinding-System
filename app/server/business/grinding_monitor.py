from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel

from app.common import save_data

from .base import BusinessService
from .http import HttpBusinessService


class GrindingStatus(BaseModel):
    state: str
    source: str
    telemetry_status: Literal["unavailable", "fresh", "stale"]
    telemetry_age_seconds: float | None
    position: dict[str, float]
    spindle_rpm: float | None
    spindle_torque: float | None
    alarm_active: bool | None


class GrindingResult(BaseModel):
    record_id: int
    source: Literal["record_archive"] = "record_archive"
    particle_count: int | None
    particle_area_mm2: float | None
    max_particle_height_mm: float | None


def _finite_number(value: object) -> float | None:
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


async def read_grinding_status(backend: BusinessService) -> GrindingStatus | None:
    """Project the canonical HTTP bridge status without reading devices."""
    if not isinstance(backend, HttpBusinessService):
        return None
    status = await backend.fetch_status()
    freshness = status.extras.get("telemetry_status")
    if freshness not in ("unavailable", "fresh", "stale"):
        return None

    position = {}
    if isinstance(status.position, Mapping):
        for axis in ("x", "y", "z", "theta"):
            value = _finite_number(status.position.get(axis))
            if value is not None:
                position[axis] = value
    source = status.extras.get("source")
    alarm = status.extras.get("alarm_active")
    return GrindingStatus(
        state=status.state,
        source=source if isinstance(source, str) and source else "http_bridge",
        telemetry_status=freshness,
        telemetry_age_seconds=_finite_number(status.extras.get("telemetry_age_seconds")),
        position=position,
        spindle_rpm=_finite_number(status.spindle_rpm),
        spindle_torque=_finite_number(status.spindle_torque),
        alarm_active=alarm if isinstance(alarm, bool) else None,
    )


def _result_number(result: Mapping[str, object], *keys: str) -> float | None:
    for key in keys:
        number = _finite_number(result.get(key))
        if number is not None:
            return number
    return None


def read_grinding_result(record_id: int) -> GrindingResult | None:
    """Read the three inspection measurements used by the existing workbench."""
    _, result = save_data.load_alg_result(record_id, record_only=True)
    if result is None:
        return None
    defect = result.get("defectResult") or result.get("defect_result")
    if not isinstance(defect, Mapping):
        return None

    count = _result_number(defect, "lzNum", "lz_num")
    particle_count = int(count) if count is not None and count >= 0 and count.is_integer() else None
    area = _result_number(defect, "lzAreaTotalMM", "lz_area_total_mm")
    height = _result_number(defect, "lzHeightMax", "lz_height_max")
    if particle_count is None and area is None and height is None:
        return None
    return GrindingResult(
        record_id=record_id,
        particle_count=particle_count,
        particle_area_mm2=area,
        max_particle_height_mm=height,
    )
