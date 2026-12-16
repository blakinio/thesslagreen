"""Helper utilities for ThesslaGreen Modbus device scanning."""

from __future__ import annotations

from collections.abc import Callable

from ..const import (
    MAX_BATCH_REGISTERS,
    SENSOR_UNAVAILABLE,
    UART_OPTIONAL_REG_END,
    UART_OPTIONAL_REG_START,
)
from ..utils import (
    BCD_TIME_PREFIXES,
    TIME_REGISTER_PREFIXES,
    _decode_aatt,
    _decode_register_time,
    decode_bcd_time,
)

# Specific registers may only accept discrete values
REGISTER_ALLOWED_VALUES: dict[str, set[int]] = {
    "mode": {0, 1, 2},
    "season_mode": {0, 1},
    "special_mode": set(range(0, 12)),
    "antifreeze_mode": {0, 1},
}

# Registers storing combined airflow and temperature settings
SETTING_PREFIX = "setting_"


def _format_register_value(name: str, value: int) -> int | str | None:
    """Return a human-readable representation of a register value."""
    if name == "manual_airing_time_to_start":
        raw_value = value
        swapped_value = ((value & 255) << 8) | ((value >> 8) & 255)
        decoded = _decode_register_time(swapped_value)
        if decoded is None:
            return None if raw_value == SENSOR_UNAVAILABLE else f"{raw_value} (invalid)"
        return f"{decoded // 60:02d}:{decoded % 60:02d}"

    if name.startswith(BCD_TIME_PREFIXES):
        if value > 0x2359:
            return None if value == SENSOR_UNAVAILABLE else f"{value} (invalid)"
        bcd_decoded = decode_bcd_time(value)
        if bcd_decoded is None:
            return None if value == SENSOR_UNAVAILABLE else f"{value} (invalid)"
        return bcd_decoded

    if name.startswith(TIME_REGISTER_PREFIXES):
        time_decoded = _decode_register_time(value)
        if time_decoded is None:
            return None if value == SENSOR_UNAVAILABLE else f"{value} (invalid)"
        return f"{time_decoded // 60:02d}:{time_decoded % 60:02d}"

    if name.startswith(SETTING_PREFIX):
        aatt_decoded: dict[str, float | int | None] | None = _decode_aatt(value)
        if aatt_decoded is None:
            return None if value == SENSOR_UNAVAILABLE else value
        airflow = aatt_decoded.get("airflow_pct")
        temp = aatt_decoded.get("temp_c")
        if airflow is None:
            return None if value == SENSOR_UNAVAILABLE else value
        if temp is None:
            return f"{airflow}%"
        temp_str = f"{temp:g}"
        return f"{airflow}% @ {temp_str}°C"

    return None if value == SENSOR_UNAVAILABLE else value


def _decode_season_mode(value: int) -> int | None:
    """Decode season mode register which may place value in high byte."""
    if value in (65280, 65535, SENSOR_UNAVAILABLE):
        return None
    high = (value >> 8) & 255
    low = value & 255
    if high and low:
        return None
    return high or low


SPECIAL_VALUE_DECODERS: dict[str, Callable[[int], int | None]] = {
    "season_mode": _decode_season_mode,
}

# Maximum registers per batch read (defined in ``const`` for reuse)

# Optional UART configuration registers (Air-B and Air++ ports)
# According to the Series 4 Modbus documentation, both the Air-B
# (1164-1167 hex) and Air++ (1168-116B hex) register blocks are
# optional and may be absent on devices without the corresponding
# hardware. They are skipped by default unless UART scanning is
# explicitly enabled.
UART_OPTIONAL_REGS = range(UART_OPTIONAL_REG_START, UART_OPTIONAL_REG_END)

# Registers considered safe to read when verifying connectivity.
# Each entry is a tuple of Modbus function code and register name. The
# corresponding addresses are resolved from the JSON register definitions at
# runtime, ensuring we do not hardcode register addresses here.
SAFE_REGISTERS: list[tuple[int, str]] = [
    (4, "version_major"),
    (4, "version_minor"),
    (3, "date_time"),
    (3, "date_time_ddtt"),
    (3, "date_time_ggmm"),
    (3, "date_time_sscc"),
]

__all__ = [
    "MAX_BATCH_REGISTERS",
    "REGISTER_ALLOWED_VALUES",
    "SAFE_REGISTERS",
    "SETTING_PREFIX",
    "SPECIAL_VALUE_DECODERS",
    "UART_OPTIONAL_REGS",
]
