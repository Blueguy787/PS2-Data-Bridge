"""
sd2psx_bridge.py
Core protocol library for the SD2PSX USB live data bridge.

Speaks the binary protocol defined in usb_bridge.h over a CDC serial port.
Used by both the CLI tool and the GUI application.

Protocol (host -> device):
    [1B magic][1B cmd][3B addr BE][2B len BE][NB data][1B xor-checksum]

Protocol (device -> host):
    [1B response][optional data][1B xor-checksum]
"""

import serial
import serial.tools.list_ports
import struct
import time
from enum import IntEnum
from typing import Optional, Callable


# ── Protocol constants (must match usb_bridge.h) ─────────────────────────────

MAGIC           = 0x5D
VERSION         = 0x01

class Cmd(IntEnum):
    READ   = 0x01
    WRITE  = 0x02
    FLUSH  = 0x03
    STATUS = 0x04

class Rsp(IntEnum):
    OK   = 0xA0
    ERR  = 0xA1
    BUSY = 0xA2

MAX_PAYLOAD     = 512       # bytes per transaction
PS1_CARD_SIZE   = 128 * 1024
PS2_CARD_SIZE   = 8 * 1024 * 1024


# ── Exceptions ────────────────────────────────────────────────────────────────

class BridgeError(Exception):
    pass

class BridgeBusy(BridgeError):
    """Raised when the card is mid-transaction with the console."""
    pass

class BridgeChecksumError(BridgeError):
    pass

class BridgeTimeout(BridgeError):
    pass


# ── Low-level protocol ────────────────────────────────────────────────────────

def _xor_checksum(data: bytes) -> int:
    cs = 0
    for b in data:
        cs ^= b
    return cs


def _build_packet(cmd: Cmd, addr: int, data: bytes = b"") -> bytes:
    length = len(data)
    header = struct.pack(
        ">BBBBHH"[:-1],   # 1+1+3+2 = 7 bytes
        MAGIC,
        int(cmd),
        (addr >> 16) & 0xFF,
        (addr >> 8)  & 0xFF,
        addr         & 0xFF,
        length,
    )
    # pack manually to get 3-byte addr right
    header = bytes([
        MAGIC,
        int(cmd),
        (addr >> 16) & 0xFF,
        (addr >> 8)  & 0xFF,
        addr         & 0xFF,
        (length >> 8) & 0xFF,
        length        & 0xFF,
    ])
    body = header + data
    return body + bytes([_xor_checksum(body)])


def _parse_response(raw: bytes, expected_data_len: int = 0) -> bytes:
    """
    Parse device response. Returns payload bytes (may be empty).
    Raises on error/busy/checksum mismatch.
    """
    min_len = 2  # rsp + checksum
    if expected_data_len:
        min_len += expected_data_len

    if len(raw) < min_len:
        raise BridgeError(f"Response too short: {len(raw)} bytes")

    rsp = raw[0]
    if rsp == Rsp.BUSY:
        raise BridgeBusy("Card is busy with console transaction")
    if rsp == Rsp.ERR:
        raise BridgeError("Device returned ERR")
    if rsp != Rsp.OK:
        raise BridgeError(f"Unknown response byte: {rsp:#04x}")

    payload = raw[1:-1]
    received_cs = raw[-1]
    expected_cs = _xor_checksum(raw[:-1])
    if received_cs != expected_cs:
        raise BridgeChecksumError(
            f"Checksum mismatch: expected {expected_cs:#04x}, got {received_cs:#04x}"
        )

    return payload


# ── Device discovery ──────────────────────────────────────────────────────────

def find_device() -> Optional[str]:
    """
    Scan serial ports for an SD2PSX bridge device.
    Returns the port name (e.g. 'COM3', '/dev/ttyACM0') or None.
    """
    for port in serial.tools.list_ports.comports():
        # RP2040 CDC devices show up with Raspberry Pi VID
        if port.vid == 0x2E8A:
            return port.device
    return None


# ── Bridge class ──────────────────────────────────────────────────────────────

class SD2PSXBridge:
    """
    High-level interface to the SD2PSX USB bridge.

    Usage:
        bridge = SD2PSXBridge()
        bridge.connect()                        # auto-detect port
        bridge.write_card(data)                 # push full card image
        card_data = bridge.read_card(128*1024)  # pull card image
        bridge.flush()                          # commit to SD
        bridge.disconnect()
    """

    def __init__(self, port: Optional[str] = None, timeout: float = 2.0):
        self.port    = port
        self.timeout = timeout
        self._serial: Optional[serial.Serial] = None

    # ── Connection ────────────────────────────────────────────────────────────

    def connect(self, port: Optional[str] = None) -> str:
        if port:
            self.port = port
        if not self.port:
            self.port = find_device()
        if not self.port:
            raise BridgeError("No SD2PSX bridge device found. Is it plugged in?")

        self._serial = serial.Serial(
            self.port,
            baudrate=115200,
            timeout=self.timeout,
        )
        time.sleep(0.1)  # let CDC enumerate

        # Verify it's really us
        status = self.status()
        return self.port

    def disconnect(self):
        if self._serial and self._serial.is_open:
            self._serial.close()
        self._serial = None

    def is_connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *_):
        self.disconnect()

    # ── Raw transaction ───────────────────────────────────────────────────────

    def _transact(self, cmd: Cmd, addr: int = 0,
                  data: bytes = b"", expected_data_len: int = 0) -> bytes:
        if not self.is_connected():
            raise BridgeError("Not connected")

        packet = _build_packet(cmd, addr, data)
        self._serial.write(packet)
        self._serial.flush()

        # Read response
        rsp_len = 2 + expected_data_len  # rsp byte + payload + checksum
        raw = self._serial.read(rsp_len)
        if len(raw) < 2:
            raise BridgeTimeout("No response from device")

        return _parse_response(raw, expected_data_len)

    # ── Protocol commands ─────────────────────────────────────────────────────

    def status(self) -> dict:
        """Query device status. Returns dict with version and busy flag."""
        payload = self._transact(Cmd.STATUS, expected_data_len=2)
        return {
            "version": payload[0],
            "busy":    bool(payload[1]),
        }

    def read_block(self, addr: int, length: int) -> bytes:
        """Read up to MAX_PAYLOAD bytes from card at addr."""
        if length > MAX_PAYLOAD:
            raise ValueError(f"length {length} exceeds MAX_PAYLOAD {MAX_PAYLOAD}")
        return self._transact(Cmd.READ, addr=addr, expected_data_len=length)

    def write_block(self, addr: int, data: bytes) -> None:
        """Write up to MAX_PAYLOAD bytes to card at addr."""
        if len(data) > MAX_PAYLOAD:
            raise ValueError(f"data length {len(data)} exceeds MAX_PAYLOAD {MAX_PAYLOAD}")
        self._transact(Cmd.WRITE, addr=addr, data=data)

    def flush(self) -> None:
        """Flush PSRAM to SD card."""
        self._transact(Cmd.FLUSH)

    # ── High-level card operations ────────────────────────────────────────────

    def read_card(self, size: int = PS1_CARD_SIZE,
                  progress: Optional[Callable[[int, int], None]] = None) -> bytes:
        """
        Read a full card image from the device.
        size: PS1_CARD_SIZE (128KB) or PS2_CARD_SIZE (8MB)
        progress: optional callback(bytes_done, total)
        """
        result = bytearray()
        addr = 0
        while addr < size:
            chunk = min(MAX_PAYLOAD, size - addr)
            block = self.read_block(addr, chunk)
            result.extend(block)
            addr += chunk
            if progress:
                progress(addr, size)
        return bytes(result)

    def write_card(self, data: bytes,
                   progress: Optional[Callable[[int, int], None]] = None,
                   flush_after: bool = True) -> None:
        """
        Write a full card image to the device.
        flush_after: commit to SD card when done (recommended).
        """
        size = len(data)
        addr = 0
        while addr < size:
            chunk = min(MAX_PAYLOAD, size - addr)
            self.write_block(addr, data[addr:addr + chunk])
            addr += chunk
            if progress:
                progress(addr, size)
        if flush_after:
            self.flush()

    def write_file(self, path: str,
                   progress: Optional[Callable[[int, int], None]] = None) -> None:
        """Load a .mcr/.ps2 file and push it to the device."""
        with open(path, "rb") as f:
            data = f.read()
        self.write_card(data, progress=progress)

    def read_to_file(self, path: str, size: int = PS1_CARD_SIZE,
                     progress: Optional[Callable[[int, int], None]] = None) -> None:
        """Pull card image from device and save to file."""
        data = self.read_card(size=size, progress=progress)
        with open(path, "wb") as f:
            f.write(data)
