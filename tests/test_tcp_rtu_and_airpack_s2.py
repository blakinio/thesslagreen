"""Regression tests for RTU-over-TCP bit operations and AirPack Series 2 (FW 2.0)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from custom_components.thessla_green_modbus.coordinator import ThesslaGreenModbusCoordinator
from custom_components.thessla_green_modbus.scanner.core import (
    SAFE_REGISTERS,
    ThesslaGreenDeviceScanner,
)
from custom_components.thessla_green_modbus.transport.crc import append_crc
from custom_components.thessla_green_modbus.transport.raw import (
    _MAX_READ_BITS,
    RawModbusBitResponse,
    RawModbusWriteResponse,
)
from custom_components.thessla_green_modbus.transport.retry import (
    ErrorKind,
    classify_transport_error,
)
from custom_components.thessla_green_modbus.transport.tcp_rtu import RawRtuOverTcpTransport
from pymodbus.exceptions import ModbusException, ModbusIOException

from .helpers_scanner import _make_ok_response


class _DummyWriter:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self._closed = False

    def write(self, data: bytes) -> None:
        self.buffer.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self._closed = True

    async def wait_closed(self) -> None:
        return None

    def is_closing(self) -> bool:
        return self._closed


def _make_raw_transport(**kwargs: object) -> RawRtuOverTcpTransport:
    defaults: dict[str, object] = {
        "host": "127.0.0.1",
        "port": 8899,
        "max_retries": 1,
        "base_backoff": 0.0,
        "max_backoff": 0.0,
        "timeout": 1.0,
    }
    defaults.update(kwargs)
    return RawRtuOverTcpTransport(**defaults)  # type: ignore[arg-type]


def test_raw_bit_response_and_constant() -> None:
    assert _MAX_READ_BITS == 2000
    empty = RawModbusBitResponse()
    assert empty.bits == []
    assert empty.isError() is False


@pytest.mark.asyncio
async def test_raw_rtu_over_tcp_reads_coils_multibyte(monkeypatch: pytest.MonkeyPatch) -> None:
    # 10 bits LSB-first: byte0=0xA5 (10100101 -> [T,F,T,F,F,T,F,T]), byte1=0x02 (-> [F,T])
    response_frame = append_crc(bytes([0x0A, 0x01, 0x02, 0xA5, 0x02]))
    reader = asyncio.StreamReader()
    reader.feed_data(response_frame)
    reader.feed_eof()
    writer = _DummyWriter()

    async def open_connection(_host: str, _port: int) -> tuple[asyncio.StreamReader, _DummyWriter]:
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    transport = _make_raw_transport()

    resp = await transport.read_coils(0x0A, 0x0000, count=10)

    assert resp.isError() is False
    assert resp.bits == [True, False, True, False, False, True, False, True, False, True]
    assert bytes(writer.buffer) == append_crc(bytes([0x0A, 0x01, 0x00, 0x00, 0x00, 0x0A]))


@pytest.mark.asyncio
async def test_raw_rtu_over_tcp_reads_discrete_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    response_frame = append_crc(bytes([0x0A, 0x02, 0x01, 0x05]))
    reader = asyncio.StreamReader()
    reader.feed_data(response_frame)
    reader.feed_eof()
    writer = _DummyWriter()

    async def open_connection(_host: str, _port: int) -> tuple[asyncio.StreamReader, _DummyWriter]:
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    transport = _make_raw_transport()

    resp = await transport.read_discrete_inputs(0x0A, 0x0002, count=4)

    assert resp.bits == [True, False, True, False]
    assert bytes(writer.buffer) == append_crc(bytes([0x0A, 0x02, 0x00, 0x02, 0x00, 0x04]))


@pytest.mark.asyncio
async def test_raw_rtu_over_tcp_bit_validation_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _make_raw_transport()

    with pytest.raises(ModbusIOException, match="Invalid bit read count=0"):
        await transport.read_coils(10, 0, count=0)
    with pytest.raises(ModbusIOException, match="Invalid bit read count=2001"):
        await transport.read_discrete_inputs(10, 0, count=2001)

    # Mismatched byte count (2 bytes returned for 4 bits, expected 1)
    bad_len_frame = append_crc(bytes([0x0A, 0x01, 0x02, 0x00, 0x00]))
    reader = asyncio.StreamReader()
    reader.feed_data(bad_len_frame)
    reader.feed_eof()
    writer = _DummyWriter()

    async def open_bad_len(_host: str, _port: int) -> tuple[asyncio.StreamReader, _DummyWriter]:
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", open_bad_len)
    with pytest.raises(ModbusIOException, match="Invalid byte count"):
        await transport.read_coils(10, 0, count=4)

    # Modbus exception response for FC 01 (0x81, code 2)
    exc_frame = append_crc(bytes([0x0A, 0x81, 0x02]))
    exc_reader = asyncio.StreamReader()
    exc_reader.feed_data(exc_frame)
    exc_reader.feed_eof()
    exc_writer = _DummyWriter()

    async def open_exc(_host: str, _port: int) -> tuple[asyncio.StreamReader, _DummyWriter]:
        return exc_reader, exc_writer

    monkeypatch.setattr(asyncio, "open_connection", open_exc)
    with pytest.raises(ModbusException, match="Modbus exception 2 for function 129"):
        await transport.read_coils(10, 0, count=1)


@pytest.mark.asyncio
async def test_raw_rtu_over_tcp_write_coil(monkeypatch: pytest.MonkeyPatch) -> None:
    echo_on = append_crc(bytes([0x0A, 0x05, 0x00, 0x03, 0xFF, 0x00]))
    reader = asyncio.StreamReader()
    reader.feed_data(echo_on)
    reader.feed_eof()
    writer = _DummyWriter()

    async def open_connection(_host: str, _port: int) -> tuple[asyncio.StreamReader, _DummyWriter]:
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    transport = _make_raw_transport()

    resp = await transport.write_coil(0x0A, 0x0003, value=True)
    assert isinstance(resp, RawModbusWriteResponse)
    assert bytes(writer.buffer) == echo_on

    # Echo mismatch on value=False
    bad_echo = append_crc(bytes([0x0A, 0x05, 0x00, 0x03, 0xFF, 0x00]))
    bad_reader = asyncio.StreamReader()
    bad_reader.feed_data(bad_echo)
    bad_reader.feed_eof()
    bad_writer = _DummyWriter()

    async def open_bad(_host: str, _port: int) -> tuple[asyncio.StreamReader, _DummyWriter]:
        return bad_reader, bad_writer

    monkeypatch.setattr(asyncio, "open_connection", open_bad)
    transport_bad = _make_raw_transport()
    with pytest.raises(ModbusIOException, match="does not match"):
        await transport_bad.write_coil(0x0A, 0x0003, value=False)


def test_classify_raw_modbus_exception_2_as_unsupported_register() -> None:
    decision = classify_transport_error(ModbusException("Modbus exception 2 for function 131"))
    assert decision.kind is ErrorKind.UNSUPPORTED_REGISTER
    assert decision.retry is False
    assert decision.reason == "illegal_data_address"


@pytest.mark.asyncio
async def test_verify_connection_reads_all_four_date_time_registers() -> None:
    assert (3, "date_time") in SAFE_REGISTERS
    assert (3, "date_time_ddtt") in SAFE_REGISTERS
    assert (3, "date_time_ggmm") in SAFE_REGISTERS
    assert (3, "date_time_sscc") in SAFE_REGISTERS

    scanner = await ThesslaGreenDeviceScanner.create("192.168.1.1", 8899, 10)
    fake_transport = MagicMock()
    fake_transport.ensure_connected = AsyncMock()
    fake_transport.read_input_registers = AsyncMock(return_value=_make_ok_response([2, 0]))
    fake_transport.read_holding_registers = AsyncMock(
        return_value=_make_ok_response([9746, 5634, 5425, 9800])
    )
    fake_transport.close = AsyncMock()

    with patch.object(scanner, "_build_tcp_transport", return_value=fake_transport):
        await scanner.verify_connection()

    fake_transport.read_holding_registers.assert_awaited_once_with(10, 0, count=4)


@pytest.mark.asyncio
async def test_scanner_bit_reads_use_raw_transport_without_client() -> None:
    scanner = await ThesslaGreenDeviceScanner.create("192.168.1.1", 8899, 10, retry=2, backoff=0.0)
    transport = _make_raw_transport()
    transport.read_coils = AsyncMock(  # type: ignore[method-assign]
        return_value=RawModbusBitResponse([True, False])
    )
    transport.read_discrete_inputs = AsyncMock(  # type: ignore[method-assign]
        return_value=RawModbusBitResponse([False, True])
    )
    scanner._transport = transport
    scanner._client = None

    assert await scanner._read_coil(0, 2) == [True, False]
    assert await scanner._read_discrete(0, 2) == [False, True]
    transport.read_coils.assert_awaited_once_with(10, 0, count=2)
    transport.read_discrete_inputs.assert_awaited_once_with(10, 0, count=2)


@pytest.mark.asyncio
async def test_scanner_stops_retrying_on_raw_modbus_exception_2() -> None:
    scanner = await ThesslaGreenDeviceScanner.create("192.168.1.1", 8899, 10, retry=3, backoff=0.1)
    transport = _make_raw_transport()
    exc = ModbusException("Modbus exception 2 for function 131")
    transport.read_input_registers = AsyncMock(side_effect=exc)  # type: ignore[method-assign]
    transport.read_holding_registers = AsyncMock(side_effect=exc)  # type: ignore[method-assign]
    transport.read_coils = AsyncMock(side_effect=exc)  # type: ignore[method-assign]
    scanner._transport = transport
    scanner._client = None

    with patch("asyncio.sleep", AsyncMock()) as sleep_mock:
        assert await scanner._read_input(271, 1) is None
        assert await scanner._read_holding(8144, 1) is None
        assert await scanner._read_coil(10, 1) is None

    transport.read_input_registers.assert_awaited_once()
    transport.read_holding_registers.assert_awaited_once()
    transport.read_coils.assert_awaited_once()
    sleep_mock.assert_not_called()


@pytest.mark.asyncio
async def test_coordinator_reads_and_writes_bits_via_transport_without_client() -> None:
    coord = ThesslaGreenModbusCoordinator.from_params(
        hass=MagicMock(),
        host="192.168.1.1",
        port=8899,
        slave_id=10,
        name="AirPack",
        scan_interval=30,
        timeout=5,
        retry=1,
    )
    dc = coord.device_client
    dc.client = None
    dc._transport = SimpleNamespace(
        is_connected=lambda: True,
        read_coils=AsyncMock(return_value=RawModbusBitResponse([True])),
        read_discrete_inputs=AsyncMock(return_value=RawModbusBitResponse([False])),
        write_coil=AsyncMock(return_value=RawModbusWriteResponse()),
    )
    dc.available_registers = {
        "input_registers": set(),
        "holding_registers": set(),
        "coil_registers": {"bypass"},
        "discrete_inputs": {"expansion"},
    }
    dc._register_groups = {
        "coil_registers": [(0, 1)],
        "discrete_inputs": [(0, 1)],
    }
    dc._failed_registers = set()
    dc.effective_batch = 16
    dc._find_register_name = lambda rt, addr: (
        "bypass"
        if rt == "coil_registers" and addr == 0
        else ("expansion" if rt == "discrete_inputs" and addr == 0 else None)
    )
    dc._clear_register_failure = MagicMock()
    dc._mark_registers_failed = MagicMock()

    coil_data = await dc._read_coil_registers_optimized()
    discrete_data = await dc._read_discrete_inputs_optimized()
    write_resp = await coord._write_coil_single(0, True, 1)

    assert coil_data == {"bypass": True}
    assert discrete_data == {"expansion": False}
    assert isinstance(write_resp, RawModbusWriteResponse)
    dc._transport.read_coils.assert_awaited_once_with(10, 0, count=1, attempt=1)
    dc._transport.read_discrete_inputs.assert_awaited_once_with(10, 0, count=1, attempt=1)
    dc._transport.write_coil.assert_awaited_once_with(10, 0, value=True)
