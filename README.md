# SD2PSX USB Bridge — PC Software

Live data transfer between your laptop and a running PS1/PS2 memory card
via the SD2PSX USB-C port.

## Requirements

```
pip install pyserial
```

tkinter is included with Python on most platforms.
On Linux you may need: `sudo apt install python3-tk`

## Files

| File | Purpose |
|------|---------|
| `sd2psx_bridge.py` | Core protocol library (import this in your own tools) |
| `sd2psx_cli.py`    | Command-line tool |
| `sd2psx_gui.py`    | Graphical interface |

## CLI Usage

```bash
# Check device is alive
python sd2psx_cli.py status

# Push a save file to the running console
python sd2psx_cli.py push mysave.mcr

# Pull current card image from device
python sd2psx_cli.py pull backup.mcr --size ps1

# Pull a PS2 card (8 MB)
python sd2psx_cli.py pull backup.ps2 --size ps2

# Watch a folder — auto-push any .mcr/.ps2 that changes
python sd2psx_cli.py watch ./saves/

# Specify port manually
python sd2psx_cli.py --port COM3 push mysave.mcr
python sd2psx_cli.py --port /dev/ttyACM0 status
```

## GUI Usage

```bash
python sd2psx_gui.py
```

- Device auto-detected on launch
- PUSH: select a .mcr or .ps2 file, transfers live to the console
- PULL: saves current card image to disk
- LIVE WATCH: point at a folder, any file change auto-pushes

## Protocol

The bridge speaks a simple binary protocol over CDC serial:

```
Host → Device:
  [1B magic=0x5D][1B cmd][3B addr BE][2B len BE][NB data][1B xor-checksum]

Device → Host:
  [1B response][NB data][1B xor-checksum]

Commands:  0x01 READ  0x02 WRITE  0x03 FLUSH  0x04 STATUS
Responses: 0xA0 OK    0xA1 ERR    0xA2 BUSY
```

You can speak this protocol from any language — C, Rust, Node, anything
with a serial port library.

## Using the library in your own tools

```python
from sd2psx_bridge import SD2PSXBridge, PS1_CARD_SIZE

with SD2PSXBridge() as bridge:
    # Push a card image
    with open("save.mcr", "rb") as f:
        bridge.write_card(f.read())

    # Pull a card image
    data = bridge.read_card(PS1_CARD_SIZE)
    with open("backup.mcr", "wb") as f:
        f.write(data)

    # Write a specific block (e.g. patch one save slot)
    bridge.write_block(addr=0x2000, data=my_patch_bytes)
    bridge.flush()
```
