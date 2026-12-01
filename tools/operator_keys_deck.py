#!/usr/bin/env python3
"""Presses a short key sequence on the Deck through a virtual keyboard, from the Mac.

    env.sh python3 tools/operator_keys_deck.py ctrl+2 down down
    env.sh python3 tools/operator_keys_deck.py --dry-run esc

Keys: up down left right enter esc tab f9 f12 ctrl+1 ctrl+2. One run is one sequence of at most 12
keys with a pause between them; the keyboard exists only for the run. It never types text.

The same file runs on both sides: here it checks the sequence and sends itself over SSH
(DECK_USER and DECK_HOST come from the environment); on the Deck it creates the keyboard on
/dev/uinput with the standard library and presses the keys. --sudo is for a device node that
refuses the user: DECK_SUDO_PASS then travels only on sudo's standard input.

This is a system keyboard, not a probe: read what is focused before an Enter.
"""
import argparse
import fcntl
import os
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone

KEYS = {"esc": 1, "tab": 15, "enter": 28, "f9": 67, "f12": 88, "up": 103, "left": 105, "right": 106, "down": 108}
CTRL, CHORD_KEYS = 29, {"1": 2, "2": 3}
MAX_KEYS = 12

EV_SYN, EV_KEY = 0, 1
UI_SET_EVBIT, UI_SET_KEYBIT = 0x40045564, 0x40045565
UI_DEV_SETUP, UI_DEV_CREATE, UI_DEV_DESTROY = 0x405C5503, 0x5501, 0x5502

# Skips whatever precedes this file on standard input, so a password line sudo did not consume is
# never run or echoed.
LOADER = "import sys; s = sys.stdin.read(); exec(s[s.index('#!/usr/bin/env python3'):])"


def codes(name):
    """The key codes of one named key, modifier first. Raises ValueError for anything else."""
    key = name.lower()
    if key in KEYS:
        return [KEYS[key]]
    if key.startswith("ctrl+") and key[5:] in CHORD_KEYS:
        return [CTRL, CHORD_KEYS[key[5:]]]
    raise ValueError(f"unknown key {name!r}; use {' '.join(KEYS)} ctrl+1 ctrl+2")


def press_on_device(sequence, pause, hold):
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)

    def emit(kind, code, value):
        os.write(fd, struct.pack("llHHi", 0, 0, kind, code, value))

    try:
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
        # A device with the whole main block is taken for a keyboard; one with a few keys may not be.
        for code in range(1, 112):
            fcntl.ioctl(fd, UI_SET_KEYBIT, code)
        fcntl.ioctl(fd, UI_DEV_SETUP, struct.pack("HHHH80sI", 0x06, 0x1209, 0x5348, 1, b"shprobe operator keys", 0))
        fcntl.ioctl(fd, UI_DEV_CREATE)
        try:
            time.sleep(1.0)  # the compositor needs a moment to adopt a new device
            for name in sequence:
                held = codes(name)
                for code in held:
                    emit(EV_KEY, code, 1)
                    emit(EV_SYN, 0, 0)
                time.sleep(hold)
                for code in reversed(held):
                    emit(EV_KEY, code, 0)
                    emit(EV_SYN, 0, 0)
                print(f"{datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')} {name}", flush=True)
                time.sleep(pause)
        finally:
            fcntl.ioctl(fd, UI_DEV_DESTROY)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("keys", nargs="+", metavar="KEY")
    parser.add_argument("--pause", type=float, default=0.5, help="seconds between keys (default 0.5)")
    parser.add_argument("--hold", type=float, default=0.06, help="seconds a key stays down (default 0.06)")
    parser.add_argument("--dry-run", action="store_true", help="check the sequence and show the plan; nothing is sent")
    parser.add_argument("--sudo", action="store_true", help="open the device node as root")
    parser.add_argument("--on-device", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if len(args.keys) > MAX_KEYS:
        parser.error(f"{len(args.keys)} keys; one sequence has at most {MAX_KEYS}")
    if not 0.05 <= args.pause <= 5 or not 0.02 <= args.hold <= 1:
        parser.error("--pause goes from 0.05 to 5 s and --hold from 0.02 to 1 s")
    try:
        for name in args.keys:
            codes(name)
    except ValueError as e:
        parser.error(str(e))

    if args.on_device:
        try:
            press_on_device(args.keys, args.pause, args.hold)
        except PermissionError:
            print("the device node refused this user; run again with --sudo", file=sys.stderr)
            return 13
        return 0

    remote = f'python3 -I -c "{LOADER}" --on-device --pause {args.pause} --hold {args.hold} ' + " ".join(args.keys)
    if args.sudo:
        remote = "sudo -S -k -p '' " + remote
    if args.dry_run:
        print(f"would press on the Deck: {' '.join(args.keys)} (pause {args.pause} s, hold {args.hold} s)")
        print(f"remote command: {remote}")
        return 0

    user, host = os.environ.get("DECK_USER"), os.environ.get("DECK_HOST")
    if not user or not host:
        print("DECK_USER and DECK_HOST are not set; run through env.sh", file=sys.stderr)
        return 2
    with open(os.path.abspath(__file__), encoding="utf-8") as source:
        payload = source.read()
    if args.sudo:
        password = os.environ.get("DECK_SUDO_PASS")
        if not password:
            print("DECK_SUDO_PASS is not set; run through env.sh", file=sys.stderr)
            return 2
        payload = password + "\n" + payload
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", f"{user}@{host}", remote]
    return subprocess.run(ssh, input=payload, text=True, timeout=120).returncode


if __name__ == "__main__":
    sys.exit(main())
