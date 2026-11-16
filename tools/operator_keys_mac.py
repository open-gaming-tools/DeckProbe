"""Operator keys for the Steam client on macOS: a few key presses that only Steam receives.

    python3 tools/operator_keys_mac.py ctrl+2 down down
    python3 tools/operator_keys_mac.py --dry-run escape
    python3 tools/operator_keys_mac.py --front --log run/keys.jsonl left

Every key is posted to the Steam process that owns the windows, never to the session's event
stream, so the application in front does not see it and the person at the Mac can keep typing.
The client takes most keys this way while it sits in the background. A few focus moves only
apply when it is in front: --front brings it there, checks that it is frontmost right before
each key and gives the front back to the application that had it.

Keys: up, down, left, right, enter, escape, tab, f3, f9, f12 and ctrl+<key>, where <key> is one of those
names, a letter or a digit. At most 12 keys per run and never text.

Posting needs the Accessibility permission of the application this runs under. Without it the
tool says so and exits with 3; it never asks for the permission.
"""
import argparse
import ctypes
import datetime
import json
import subprocess
import sys
import time

MAX_KEYS = 12
CLIENT = "steam_osx"
CLIENT_PATH = "/Steam.AppBundle/Steam/Contents/MacOS/steam_osx"
HELPER_PATH = "/Steam Helper.app/Contents/MacOS/Steam Helper"

# macOS virtual key codes (ANSI layout), from Carbon's Events.h.
NAMED = {
    "up": 126, "down": 125, "left": 123, "right": 124, "enter": 36, "escape": 53, "tab": 48,
    # In Big Picture f3 is the client's key for X and f9 for the menu button (≡).
    "f3": 99, "f9": 101, "f12": 111,
}
LETTERS = dict(zip("asdfhgzxcv", range(10)), b=11, q=12, w=13, e=14, r=15, y=16, t=17, o=31, u=32,
               i=34, p=35, l=37, j=38, k=40, n=45, m=46)
DIGITS = {"1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29}

CONTROL = 0x40000
# Arrow and function keys carry these flags when they come from a real keyboard.
NUMERIC_PAD, SECONDARY_FN = 0x200000, 0x800000
EXTRA_FLAGS = {123: NUMERIC_PAD | SECONDARY_FN, 124: NUMERIC_PAD | SECONDARY_FN,
               125: NUMERIC_PAD | SECONDARY_FN, 126: NUMERIC_PAD | SECONDARY_FN, 111: SECONDARY_FN}
PRIVATE_STATE = -1  # the event's modifiers do not mix with the keys held on the real keyboard

EXIT_USAGE, EXIT_NO_PERMISSION, EXIT_NO_CLIENT, EXIT_NOT_IN_FRONT = 2, 3, 4, 5


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def parse_key(text):
    """Return (key code, flags) for a key name; raises Stop for anything else."""
    name = text.lower()
    control = name.startswith("ctrl+")
    if control:
        name = name[len("ctrl+"):]
    code = NAMED.get(name)
    if code is None and control:
        code = LETTERS.get(name, DIGITS.get(name))
    if code is None:
        raise Stop(EXIT_USAGE, f"unknown key {text!r}; use {', '.join(NAMED)} or ctrl+<key>")
    return code, EXTRA_FLAGS.get(code, 0) | (CONTROL if control else 0)


def run(*command):
    return subprocess.run(command, capture_output=True, text=True).stdout


def find_window_process():
    """The pid of the client's helper that owns the windows; keys posted to the client itself are ignored."""
    pids = run("pgrep", "-x", CLIENT).split()
    if len(pids) != 1:
        raise Stop(EXIT_NO_CLIENT, f"expected one {CLIENT} process, found {len(pids)}")
    client = int(pids[0])
    if not run("ps", "-o", "comm=", "-p", str(client)).strip().endswith(CLIENT_PATH):
        raise Stop(EXIT_NO_CLIENT, f"{CLIENT} (pid {client}) does not run from the Steam bundle")
    helpers = []
    for pid in run("pgrep", "-P", str(client)).split():
        command = run("ps", "-o", "command=", "-p", pid)
        # The helper without a --type argument is the browser process, which owns the windows.
        if HELPER_PATH in command and "--type=" not in command:
            helpers.append(int(pid))
    if len(helpers) != 1:
        raise Stop(EXIT_NO_CLIENT, f"expected one window helper under pid {client}, found {len(helpers)}")
    return helpers[0]


def front_pid():
    info = run("lsappinfo", "info", "-only", "pid", run("lsappinfo", "front").strip())
    digits = "".join(c for c in info if c.isdigit())
    return int(digits) if digits else None


def activate(pid):
    script = ("ObjC.import('AppKit');"
              f"$.NSRunningApplication.runningApplicationWithProcessIdentifier({pid})"
              ".activateWithOptions($.NSApplicationActivateIgnoringOtherApps)")
    subprocess.run(["osascript", "-l", "JavaScript", "-e", script], capture_output=True)


class Keyboard:
    def __init__(self):
        self.lib = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        self.lib.CGPreflightPostEventAccess.restype = ctypes.c_bool
        self.lib.CGEventSourceCreate.restype = ctypes.c_void_p
        self.lib.CGEventSourceCreate.argtypes = [ctypes.c_int32]
        self.lib.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        self.lib.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
        self.lib.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        self.lib.CGEventPostToPid.argtypes = [ctypes.c_int32, ctypes.c_void_p]
        self.lib.CFRelease.argtypes = [ctypes.c_void_p]
        self.source = None

    def allowed(self):
        return bool(self.lib.CGPreflightPostEventAccess())

    def press(self, pid, code, flags):
        if self.source is None:
            self.source = self.lib.CGEventSourceCreate(PRIVATE_STATE)
        for down in (True, False):
            event = self.lib.CGEventCreateKeyboardEvent(self.source, code, down)
            self.lib.CGEventSetFlags(event, flags)
            self.lib.CGEventPostToPid(pid, event)
            self.lib.CFRelease(event)
            time.sleep(0.03)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("keys", nargs="+", metavar="KEY")
    parser.add_argument("--dry-run", action="store_true", help="check everything and print the plan; send nothing")
    parser.add_argument("--front", action="store_true", help="bring Steam to the front for the keys, then give the front back")
    parser.add_argument("--gap-ms", type=int, default=250, help="pause between keys (default 250)")
    parser.add_argument("--log", help="append one JSON line per key to this file")
    args = parser.parse_args()

    try:
        if len(args.keys) > MAX_KEYS:
            raise Stop(EXIT_USAGE, f"at most {MAX_KEYS} keys per run, got {len(args.keys)}")
        if not 50 <= args.gap_ms <= 5000:
            raise Stop(EXIT_USAGE, "--gap-ms goes from 50 to 5000")
        plan = [(key.lower(), *parse_key(key)) for key in args.keys]
        steam = find_window_process()
        keyboard = Keyboard()
        if not keyboard.allowed():
            raise Stop(EXIT_NO_PERMISSION, "macOS does not let this process post key events (no Accessibility "
                       "permission for the application it runs under); nothing was sent")
        if args.dry_run:
            for name, code, flags in plan:
                print(f"would send {name} (key code {code}, flags {flags:#x}) to pid {steam}")
            return 0
        send(keyboard, plan, steam, args)
    except Stop as stop:
        print(stop, file=sys.stderr)
        return stop.code
    return 0


def send(keyboard, plan, steam, args):
    before = front_pid()
    if args.front and before != steam:
        activate(steam)
        time.sleep(0.5)
    try:
        for index, (name, code, flags) in enumerate(plan):
            in_front = front_pid() == steam
            if args.front and not in_front:
                raise Stop(EXIT_NOT_IN_FRONT, f"Steam is not in front; stopped before {name} ({index} sent)")
            keyboard.press(steam, code, flags)
            print(f"sent {name}")
            if args.log:
                stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
                with open(args.log, "a", encoding="utf-8") as out:
                    out.write(json.dumps({"ts": stamp, "key": name, "steamInFront": in_front}) + "\n")
            time.sleep(args.gap_ms / 1000)
    finally:
        if args.front and before not in (None, steam):
            activate(before)


if __name__ == "__main__":
    sys.exit(main())
