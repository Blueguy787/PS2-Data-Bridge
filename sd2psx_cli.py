#!/usr/bin/env python3
"""
sd2psx_cli.py
Command-line interface for the SD2PSX USB live data bridge.

Usage:
    python sd2psx_cli.py status
    python sd2psx_cli.py push save.mcr
    python sd2psx_cli.py pull output.mcr --size ps1
    python sd2psx_cli.py push save.mcr --port COM3
    python sd2psx_cli.py watch ./saves/  (auto-push on file change)
"""

import argparse
import sys
import os
import time

from sd2psx_bridge import (
    SD2PSXBridge, BridgeError, BridgeBusy,
    PS1_CARD_SIZE, PS2_CARD_SIZE, find_device
)


# ── Progress bar ──────────────────────────────────────────────────────────────

def progress_bar(done: int, total: int, width: int = 40):
    pct  = done / total
    fill = int(width * pct)
    bar  = "█" * fill + "░" * (width - fill)
    kb_done  = done  // 1024
    kb_total = total // 1024
    print(f"\r  [{bar}] {kb_done}/{kb_total} KB", end="", flush=True)
    if done >= total:
        print()


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_status(bridge: SD2PSXBridge, args):
    print("  Querying device...")
    st = bridge.status()
    print(f"  Bridge version : {st['version']}")
    print(f"  Card busy      : {'YES (console is active)' if st['busy'] else 'no'}")
    print(f"  Port           : {bridge.port}")
    print()
    print("  ✓ SD2PSX USB bridge is live.")


def cmd_push(bridge: SD2PSXBridge, args):
    path = args.file
    if not os.path.exists(path):
        print(f"  ✗ File not found: {path}")
        sys.exit(1)

    size = os.path.getsize(path)
    print(f"  Pushing {path} ({size // 1024} KB) to device...")

    try:
        bridge.write_file(path, progress=progress_bar)
        print("  ✓ Done. Card updated and flushed to SD.")
    except BridgeBusy:
        print("  ✗ Card is busy with console. Wait for a menu or idle state.")
        sys.exit(1)


def cmd_pull(bridge: SD2PSXBridge, args):
    size = PS2_CARD_SIZE if args.size == "ps2" else PS1_CARD_SIZE
    path = args.file
    print(f"  Pulling {size // 1024} KB from device → {path} ...")
    bridge.read_to_file(path, size=size, progress=progress_bar)
    print(f"  ✓ Saved to {path}")


def cmd_watch(bridge: SD2PSXBridge, args):
    """
    Watch a directory for .mcr/.ps2 file changes and auto-push.
    Useful for a dev workflow where a tool writes saves to disk
    and the bridge pushes them live.
    """
    directory = args.directory
    if not os.path.isdir(directory):
        print(f"  ✗ Not a directory: {directory}")
        sys.exit(1)

    print(f"  Watching {directory} for changes...")
    print(f"  Drop a .mcr or .ps2 file here to push it live.")
    print(f"  Ctrl+C to stop.\n")

    seen_mtimes = {}

    try:
        while True:
            for fname in os.listdir(directory):
                if not (fname.endswith(".mcr") or fname.endswith(".ps2")):
                    continue
                fpath = os.path.join(directory, fname)
                mtime = os.path.getmtime(fpath)
                if seen_mtimes.get(fpath) != mtime:
                    seen_mtimes[fpath] = mtime
                    if seen_mtimes.get(fpath) is not None:
                        # File changed — push it
                        print(f"  ↑ Detected change: {fname}")
                        try:
                            bridge.write_file(fpath, progress=progress_bar)
                            print(f"  ✓ Pushed {fname}")
                        except BridgeBusy:
                            print(f"  ✗ Card busy, skipping. Will retry on next change.")
                        except BridgeError as e:
                            print(f"  ✗ Error: {e}")
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n  Stopped.")


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        prog="sd2psx_cli",
        description="SD2PSX USB live data bridge — command line tool",
    )
    parser.add_argument("--port", "-p", default=None,
                        help="Serial port (auto-detected if omitted)")

    sub = parser.add_subparsers(dest="command", required=True)

    # status
    sub.add_parser("status", help="Query device status")

    # push
    p_push = sub.add_parser("push", help="Push a .mcr/.ps2 file to the device")
    p_push.add_argument("file", help="Path to .mcr or .ps2 file")

    # pull
    p_pull = sub.add_parser("pull", help="Pull current card image from device")
    p_pull.add_argument("file", help="Output file path")
    p_pull.add_argument("--size", choices=["ps1", "ps2"], default="ps1",
                        help="Card size (default: ps1 = 128KB)")

    # watch
    p_watch = sub.add_parser("watch", help="Watch a folder and auto-push changes")
    p_watch.add_argument("directory", help="Directory to watch")

    args = parser.parse_args()

    print()
    print("  SD2PSX USB Bridge")
    print("  ─────────────────")

    # Auto-detect port
    port = args.port
    if not port:
        port = find_device()
        if port:
            print(f"  Found device on {port}")
        else:
            print("  ✗ No SD2PSX device found. Check USB connection.")
            sys.exit(1)

    try:
        with SD2PSXBridge(port=port) as bridge:
            if args.command == "status":
                cmd_status(bridge, args)
            elif args.command == "push":
                cmd_push(bridge, args)
            elif args.command == "pull":
                cmd_pull(bridge, args)
            elif args.command == "watch":
                cmd_watch(bridge, args)
    except BridgeError as e:
        print(f"  ✗ Bridge error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
