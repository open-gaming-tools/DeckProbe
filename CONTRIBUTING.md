# Contributing to DeckProbe

DeckProbe is a developer tool for working against a live Steam client. Contributions are welcome:
commands, snippets, fixes and tests.

## Prerequisites

- Python 3.10 or later.
- For changes that talk to a client: a Steam client with its debugger port on, on this machine or
  on a device reached through `deckprobe device tunnel open`.

## Layout

```
deckprobe            # the command; cli.py builds its parser
commands/            # one module per group: device, capture, measure, test, explore, config
lib/                 # the CDP client, settings, the guarded probe, snippets, captures, SSH
lib/remote/          # scripts that run on the device from standard input
snippets/            # the bundled snippets, for `deckprobe run` and the commands
screenshots/ videos/ # scenario runners and their capture helpers
uitests/             # the UI suite runner and the actions suites share
tools/               # key presses and a session kept through a suspend
tests/               # offline tests, plus one against a headless Chromium
docs/config.schema.json
```

## What stays out

DeckProbe stays project-agnostic. A project's own diagnostic scripts, snippets, UI suites,
screenshot and video scenarios and perf configs live in that project, found through
`deckprobe.config.json`. A selector, route or global a command needs goes through
`lib/selectors.py` with a placeholder default and a `DECKPROBE_*` override, and into
`docs/config.schema.json`.

## Style

- Python standard library only.
- Each function stays at a complexity of 5 or less, snippets included; `ruff check .` and Biome
  enforce it with the rules in `ruff.toml` and `biome.json`.
- Comments say why, not what.
- A snippet is one expression that reads its arguments from `args`, with a first line naming its
  target when it is not `sjc`. It runs in the client as it is, so no imports.
- Page code with more than a couple of branches goes in a snippet, which Python loads with
  `run.bundled`, so Biome checks it too.

## Checks

```bash
python3 -I -m unittest discover -s tests -t .
ruff check .
npx --yes @biomejs/biome@2.6.12 lint snippets
```

## Pull requests

Keep each pull request to one concern and title it `type(optional scope): summary`, in lowercase,
at most 72 characters and without a final period, e.g. `feat(explore): list a store's fields`.
Titles become the release notes. Update the README and the `--help` text when a command, flag or
setting changes.

Security issues go through [`SECURITY.md`](SECURITY.md).
