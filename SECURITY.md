# Security Policy

DeckProbe is a developer tool. It runs on a developer's machine, reaches a Steam client through
its debugger port, usually on a device over an SSH tunnel, and never ships inside a plugin.

## Supported versions

Only the latest release, and `main`, get security fixes.

## Reporting a vulnerability

Report it privately through GitHub Security Advisories:
<https://github.com/open-gaming-tools/deckprobe/security/advisories/new>

Please include the steps to reproduce, what you expected and what happened, the impact (on the
developer's machine, the device, or both) and, if you have one, a suggested fix. Do not disclose
the issue publicly before a fix is released. Fixes are listed in the release notes and, when
warranted, in an advisory.

## What the debugger port gives

The port gives full control of the client: whoever reaches it can read the account, friends,
library and everything else the client holds, and run code in it. DeckProbe refuses a debugger
outside loopback unless `--allow-lan` is passed, and the guarded probe and `explore scopes`
refuse it even then. Reach a device through an SSH tunnel, close the tunnel when you are done,
and turn the port off when you no longer need it (see the README's Security section).

## What changes the client or the device

These change the client or the device; everything else DeckProbe does is a read.

- `run` evaluates the snippet or expression it is given, and `explore diag run` runs a project's
  script, whatever those do.
- `explore probe --mode diff-focus`, `center` and `center-follow` move focus or scroll; `diff-focus`
  also adds the focus class to the first card.
- `explore event` registers a callback and keeps its payload in a `__deckprobe_event` global
  until it is collected.
- `explore scopes` turns the debugger domain on for its read and off again.
- The guarded probe at `N1` keeps objects in an object group it releases before closing; at `N2`
  it adds bindings named `__deckprobe_*`.
- Captures with a mask add a style element for the capture and remove it after; screenshot and
  video scenarios, UI suites and `measure perf` open and close panels, navigate and click as
  their authors wrote them.
- `test click` sends a mouse click. `test keys deck` creates a virtual keyboard on the device for
  the run, as root with `--sudo`; `test keys mac` posts key presses to the Mac client.
- `device restore` deletes the `__deckprobe_*` globals; with `--remove-flag`, after a
  confirmation, it deletes the file that turns the debugger port on.
- `tools/session_through_suspend.py` suspends the device and wakes it with the RTC alarm.
- `device ssh` runs the command it is given, as root with `--sudo`.
- `device restart-client` restarts the client and deletes the client's shared memory segments in
  `/dev/shm` that no process maps.
- `device plugin install` and `restore`, as root, stop and start the plugin host's service and
  replace a plugin folder; the folder an install replaced is kept in
  `~/.cache/deckprobe/kept/<folder>` until `restore` puts it back. The ZIP passes through
  `/tmp/deckprobe-plugin`, removed afterwards.
- `capture composite` sets and removes gamescope's screenshot request on the X root window; the
  image passes through a folder in `/tmp`, removed once it is copied.

On the device itself DeckProbe also writes files when it runs there: the guarded probe's run
folder and its lock file, and the folder `session_through_suspend.py` is given.

## Sensitive data

- `DECK_SUDO_PASS` is kept out of the environment, so no child process inherits it, and only
  goes to `sudo -S` on standard input. Only the `DECK_*` and `DECKPROBE_*` keys of a `.env` are
  loaded; nothing a `.env` holds overwrites the environment.
- Captures, recordings and saved outputs can hold account, friends and library data. They go to
  the user's cache unless a folder is named; mask what a capture should not show, and keep them
  out of repositories.
- DeckProbe sends nothing anywhere but to the debugger and the SSH host it is pointed at.

## Out of scope

- A project's own code. `test ui`, `capture screenshot`, `capture video` and `explore diag run` run
  the Python of the project whose `deckprobe.config.json` applies, `run` its snippets in the client,
  and they write where it says: use them only in a project you trust. A file found only from the
  current folder cannot do more than that: it cannot name the folder or service `device plugin`
  changes as root, nor set any other option of DeckProbe's.
- Disturbing a client you point DeckProbe at on purpose.
- Attacks that already need a shell on the developer's machine.

## Dependencies

DeckProbe uses only Python's standard library; `ffmpeg` is called for recordings, and `ssh` and
`scp` for devices.
