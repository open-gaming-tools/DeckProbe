# DeckProbe

<div align="center">

<p>
  <img src="assets/logo.svg" alt="DeckProbe" width="352">
</p>

[![CI](https://github.com/open-gaming-tools/deckprobe/actions/workflows/ci.yml/badge.svg)](https://github.com/open-gaming-tools/deckprobe/actions/workflows/ci.yml)
[![Forks](https://img.shields.io/github/forks/open-gaming-tools/deckprobe?style=flat&color=blue)](https://github.com/open-gaming-tools/deckprobe/network/members)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](#requirements)
[![Platform](https://img.shields.io/badge/platform-SteamOS%20%C2%B7%20Linux%20%C2%B7%20macOS%20%C2%B7%20Windows-purple?logo=steamdeck&logoColor=white)](https://github.com/ValveSoftware/SteamOS)

</div>

DeckProbe works against a live Steam client through its debugger port: it reads what the client
holds, runs small scripts in it, takes screenshots and recordings, measures a page and runs UI
test suites. It is written for plugin developers on the Steam Deck and works with the desktop
client too. It needs only Python's standard library.

## Security

The client's debugger port gives full control of the client: whoever reaches it can read
everything the client shows and holds, including the account, friends and library, and can run
code in it. So:

- Reach a device's port only through an SSH tunnel to its loopback address (`deckprobe device
  tunnel open`). DeckProbe refuses a debugger outside `127.0.0.1` and `::1` unless you pass
  `--allow-lan`; the guarded probe and `explore scopes` refuse it even then.
- Close the tunnel when you are done (`deckprobe device tunnel close`, or `deckprobe device
  restore`).
- Turn the port off when you no longer need it: remove the file that turns it on
  (`~/.steam/steam/.cef-enable-remote-debugging`, or `deckprobe device restore --remove-flag`)
  and restart the client.

Captures, recordings and saved outputs can hold account, friends and library data. They go to
`~/.cache/deckprobe/<kind>` unless you name a folder. Keep them out of a repository. Nothing is
masked unless you ask: `--mask SELECTOR` (or `DECKPROBE_MASK_SELECTORS`) blacks out what a capture
should not show. Two named sets go there too: `@account` covers the client's avatars and account
and friend names, plus anything a suite marks with `data-deckprobe-mask`, and `@layout` hides every
text, image and video, leaving only the layout.

## Requirements

- Python 3.10 or later on the machine that runs DeckProbe.
- The client started with its debugger port on (port 8080 on loopback).
- For a device: SSH access, with `DECK_USER` and `DECK_HOST` in the settings.
- `ffmpeg` on the machine that runs DeckProbe, for recordings.

## Quick start

```bash
git clone https://github.com/open-gaming-tools/deckprobe
ln -s "$PWD/deckprobe/deckprobe" ~/.local/bin/deckprobe   # any folder on PATH

deckprobe device tunnel open           # 127.0.0.1:18080 here -> 127.0.0.1:8080 on the device
export DECK_CDP_PORT=18080
deckprobe device targets
deckprobe explore members SteamClient.Apps
deckprobe run probe/smoke
deckprobe device restore               # removes what DeckProbe left in the client, closes the tunnel
```

Against the client on the same machine, skip the tunnel: the default is `127.0.0.1:8080`.

## Commands

`deckprobe --help` and `deckprobe <group> --help` list everything.

| Group | Commands |
|---|---|
| `device` | `targets`, `tunnel open\|close\|status`, `lock [COMMAND...]`, `ssh [--sudo] COMMAND`, `state`, `restart-client`, `plugin install ZIP\|restore FOLDER`, `limits` (fails when `/dev/shm` or `/tmp` on the device is 50 % full or more), `restore [--remove-flag]` |
| `capture` | `screenshot` (a project's scenarios), `video` (a project's scenarios), `shot TARGET OUT.png`, `composite OUT.png` |
| `measure` | `perf` (mount time, longest frame gap and heap, from a perf config) |
| `test` | `ui` (a project's UI suites), `click TARGET TEXT`, `keys deck\|mac KEY...` |
| `explore` | `probe`, `diag list\|run`, `members`, `store`, `react`, `classes`, `elements`, `event`, `compare`, `scopes`, `console` |
| `config` | which `deckprobe.config.json` is in use, and the settings that apply |
| `run` | `run SNIPPET [--target T] [--arg KEY=VALUE]`, `run --expression EXPR`, `run --list` |

Targets are named by alias (`bp` for Big Picture, `qam` for Quick Access, `sjc` for the
SharedJSContext, `mainmenu`), by target id or by a piece of the title.

- `explore members PATH` lists an object's members and their types; `explore store PATH [--where
  FIELD=VALUE]` shows an object's fields, or those of one item of a list.
- `explore react SELECTOR` lists the React components above an element: name, key and prop names.
- `explore classes [PATTERN]` lists the class names the stylesheets use.
- `explore compare BEFORE.json AFTER.json` compares two saved outputs, such as the same command
  run on two client builds.
- `explore scopes PATH` lists the bindings a function closes over, module scopes included, by
  name and kind. It turns the debugger domain on for the read and off again, and works only on
  loopback. Function text and values are never read.
- `explore event PATH` registers a callback on a `RegisterFor...` method and prints the payload
  it got.

Everything prints readable JSON.

### The device

These run over SSH on `DECK_USER@DECK_HOST` (or `--ssh USER@HOST`).

- `device ssh COMMAND` runs a shell command there; `--stdin` passes this machine's standard input
  on (`device ssh --stdin 'bash -s' < script.sh`), and `--sudo` runs it as root, with
  `DECK_SUDO_PASS` on sudo's standard input and nowhere else. The host name is left out of the
  errors.
- `device state` reads, without writing anything: the system build, the client's channel and
  manifest versions, the web helper builds, whether a game runs, how full `/dev/shm`, `/tmp` and
  `/home` are, and on request a plugin host's service (`--service`), its plugin folder
  (`--plugins-dir`, with `--plugin FOLDER` for a version and one SHA-256 over the plugin's files),
  processes by name (`--process`) and path counts (`--count GLOB`).
- `device restart-client` restarts the client's user unit and returns once its debugger targets
  have settled, with one SharedJSContext, then removes the client's shared memory segments in
  `/dev/shm` that are older than the restart and that no process maps. It refuses when the unit
  became active less than a minute ago; `--force` restarts it anyway. Exit code 0 when the client
  settled within 150 s, 1 when it did not, 2 when it refused.
- `device plugin install ZIP` installs a plugin whose host runs as a system service: it stops the
  service, ends whatever the stop left running in the service's control group, puts the ZIP's one
  top folder in the plugin folder, owned by the SSH user except the paths `--root-owned` names,
  starts the service and reports whether the host has loaded again in the SharedJSContext within
  `--timeout-s` (a new context, or `--host-global` appearing, or a fetch from `--host-resource`
  after the restart). The first install keeps the folder it replaced on the device, and
  `device plugin restore FOLDER` puts that one back the same way, so any number of installs ends
  as the device was. An install that finds a folder already kept for the plugin stops before
  changing anything and says since when it is kept: `--kept replace` keeps the folder installed now
  instead, `--kept reuse` keeps the earlier one. Both report the kept folder's time as `keptSince`,
  in UTC. Both compare the files by content and fail, with the service started again,
  when the plugin folder does not match what they copied; when a process of the service outlives
  the stop, they fail before changing anything and leave the service stopped. A running game
  stops both. The check reads through the debugger: `--tunnel` opens the tunnel for it when it is
  closed.
- `capture composite OUT.png` saves the whole screen as gamescope composes it, every window
  included, through its screenshot request. `--mask` applies to the targets `--mask-target` names
  (Big Picture and Quick Access by default) while the frame is taken, and the file on the device
  is deleted once it is here.

```bash
deckprobe device state --service my-host.service --plugins-dir '~/my-host/plugins' --plugin my-plugin
deckprobe device plugin install dist/my-plugin.zip --service my-host.service \
  --plugins-dir /home/deck/my-host/plugins --root-owned bin/helper --tunnel
deckprobe device plugin restore my-plugin --service my-host.service --plugins-dir /home/deck/my-host/plugins
deckprobe capture composite ~/captures/screen.png --mask @account
```

### Snippets

`run` evaluates a snippet: a `.js` file holding one expression, which sees its arguments as
`args`. A first line `// target: qam` names its default target.

```js
// target: sjc
// How many apps the collection holds.
(() => ({ count: collectionStore.allAppsCollection.allApps.length, over: args.min }))()
```

```bash
deckprobe run ./count.js --arg min=10
```

The bundled snippets are under `snippets/`; `DECKPROBE_SNIPPET_DIRS` adds a project's folders, so
`run name` finds `name.js` there too. Replies over 1 MiB are refused (`--max-kb`).

## Guarded probe

`deckprobe explore probe READS.json --run-dir DIR` runs a file of named reads in one session and
closes it, for a client that must not be disturbed.

```json
{"level": "N0", "timeoutMs": 1000, "reads": [
  {"name": "path", "expression": "location.pathname"},
  {"name": "version", "http": "/json/version"}
]}
```

- **Levels.** `N0` reads by value (`Runtime.evaluate` with `returnByValue`, `silent` and
  `timeout`). `N1` adds `Runtime.enable` / `disable`, `Inspector.enable`, `awaitPromise`,
  objects kept by reference (`"keep": true`, released before the session closes), calls on them
  (`"on"` + `"function"`, other kept objects passed with `"refs"`) and their property listings
  (`"properties"`: own properties only, no preview and no getter called, reduced to counts and
  kinds, names with `"names": true`). A listing may keep one value for the next read: `{"own":
  name}`, `{"internal": name}` or `{"scope": position}`. `N2` adds `Runtime.addBinding` /
  `removeBinding` for names starting with `__deckprobe_`; `N3` adds nothing to the probe. `N2`
  and `N3` must also be declared in the file. Page reload, navigation and close, new-document
  scripts, target close and auto-attach, `Runtime.runIfWaitingForDebugger`, `Debugger.*`,
  `Emulation.*`, `Input.*` and `Browser.close` are refused at every level. The whole file is
  checked before anything is sent.
- **Before the reads.** The host must resolve to `127.0.0.1` or `::1`; one session per port for
  the user (`deckprobe-<port>.lock` in the temporary folder, or `DECKPROBE_LOCK_DIR`); when
  `DECKPROBE_EXCLUSIVE_PROCESS` names a process, it must not be running here; the target list
  must hold exactly one target titled `SharedJSContext` (`--target-title`). `--boot-read` takes
  the first listing instead of a settled one.
- **Each read.** A CDP `timeout` of 1000 ms (`timeoutMs` up to 5000), a 10 s deadline, replies up
  to 64 KiB, and the cost measured inside the client, flagged over 50 ms; `delayMs` (up to
  60000) comes before a read. The first error, exception, timeout, oversized reply or closed
  socket ends the run: the socket closes and nothing is retried.
- **Run folder.** `audit.jsonl` (one line per message sent: UTC time, target, method, params with
  long strings cut, reply size, duration, outcome), `targets.jsonl` (each listing) and
  `results.jsonl` (each read and how the run ended). A function's source text never reaches them
  or the terminal, only its length. Exit code 0 when every read ran, 1 when the run ended early,
  2 when it was refused.

Without a reads file, `explore probe --mode smoke|mount|rows|focus|center|center-follow|diff-focus|ancestors`
runs the matching `probe/*` snippet with the project's selectors; `smoke` exits with 2 when the
page fails it, and checks that the mount comes before `BEFORE_SEL` only when that is set.
`center`, `center-follow` and `diff-focus` move focus or scroll.

## Settings

Settings come from the environment first, then from the `DECK_*` and `DECKPROBE_*` keys of the
nearest `.env` going up from the checkout (or the file `DECKPROBE_ENV_FILE` names), then from
`deckprobe.config.json`. Nothing overwrites a variable that is already set, other keys of the
`.env` are ignored, and `DECK_SUDO_PASS` is kept out of the environment: it only goes to `sudo
-S` on standard input.

| Key | What it sets |
|---|---|
| `DECK_CDP_HOST`, `DECK_CDP_PORT` | the debugger (default `127.0.0.1:8080`) |
| `DECK_USER`, `DECK_HOST` | the device for SSH: tunnel, limits, restore, keys |
| `DECK_SUDO_PASS` | what runs as root on the device: `device ssh --sudo`, `device plugin`, `test keys deck --sudo` |
| `DECKPROBE_ALLOW_LAN=1` | the same as `--allow-lan` |
| `DECKPROBE_<KIND>_DIR` | output folders: `SCREENSHOTS`, `VIDEOS`, `UITESTS` |
| `DECKPROBE_MASK_SELECTORS` | comma-separated selectors blacked out in captures, `@account` and `@layout` included |
| `DECKPROBE_TEXTS_DIRS` | a project's message catalogs, for the suite actions (`os.pathsep`-separated) |
| `DECKPROBE_PLUGINS_DIR`, `DECKPROBE_PLUGIN_SERVICE` | the plugin host on the device: its plugin folder and system service |
| `DECKPROBE_PLUGIN_ROOT_OWNED`, `DECKPROBE_PLUGIN_HOST_GLOBAL`, `DECKPROBE_PLUGIN_HOST_RESOURCE` | what `device plugin` gives root, and how it knows the host has loaded |
| `DECKPROBE_SNIPPET_DIRS`, `DECKPROBE_DIAG_DIRS` | a project's snippet and diagnostic folders (`os.pathsep`-separated) |
| `DECKPROBE_EXCLUSIVE_PROCESS` | a process that must not run during the guarded probe |
| `DECKPROBE_LOCK_DIR` | where the session lock goes |

`deckprobe.config.json` keeps a project's values in one place. It is looked for from the current
folder up, then from the checkout up, and only the first one found is read; `deckprobe config` says
which, and what applies. Relative paths are taken from the file's folder. Its schema is
[`docs/config.schema.json`](docs/config.schema.json).

```json
{
  "selectors": {
    "HOME_MOUNT_ID": "my-plugin-root",
    "QAM_SCOPE_SEL": ".my-plugin-qam",
    "ROW_SEL": ".tile-row__scroll",
    "CARD_SEL": ".tile",
    "BEFORE_SEL": ".my-plugin-footer",
    "LOCALE_HOOK": "__myPluginSetLocale"
  },
  "diag_dirs": ["tools/deckprobe/diag"],
  "uitests_suites_dir": "tools/deckprobe/suites",
  "screenshots_scenarios_dir": "tools/deckprobe/screenshots",
  "screenshots_dir": "../captures",
  "perf_bench_config": "tools/deckprobe/perf.json",
  "texts_dirs": ["src/i18n"],
  "plugins_dir": "/home/deck/my-host/plugins",
  "plugin_service": "my-host.service"
}
```

`plugins_dir` and the `plugin_*` keys say what `device plugin` replaces as root on the device, so
they are read only from a file found from the checkout. With the checkout outside the project, pass
the options or set the variables. A file in the current folder's path that belongs to another user
of the machine is not read.

Each selector becomes `DECKPROBE_<KEY>`; the defaults in `lib/selectors.py` are placeholders. Paths
on the device (`plugins_dir`) are taken as they are.

## Scenarios and suites

A project keeps its screenshot and video scenarios and its UI suites in its own folders:

```python
# screenshots/home.py
from deckprobe.screenshots.lib.registry import register
from deckprobe.screenshots.lib import capture, nav

@register("home")
def home(sjc, host, port, out_dir):
    nav.ensure_bp_clean(sjc, host, port)
    return {"home.png": capture.capture_bigpicture(host, port, out_dir / "home.png")}
```

```python
# suites/home.py
from deckprobe.uitests.lib.runner import suite

home = suite("home")

@home.test("shows the mount")
def shows_the_mount(ctx):
    assert ctx.query("#my-plugin-root")
```

Scenario and suite files import DeckProbe as `deckprobe`: run `deckprobe capture screenshot` and
`deckprobe test ui`, which register the checkout under that name, or put a folder named
`deckprobe` that links to the checkout on `PYTHONPATH` and run `python3 -m deckprobe.uitests.run`.
`deckprobe test ui --tunnel` opens the tunnel for the run when it is closed and closes it after.

Suites share the actions in `deckprobe.uitests.lib.actions`: a label in any of the plugin's languages
(`labels`, `assert_label`, `choose`, from the catalogs in `DECKPROBE_TEXTS_DIRS`), clicks by text
(`click_text`), the Quick Access menu and its session (`quick_access`), the client's own tabs
(`client_tab`), a plugin's panel through its own tab or through a host's plugin list in the
strip's last tab (`plugin_panel`), dialogs closed with Escape (`close_dialogs`), the controller's
glyphs back in the footer (`gamepad_glyphs`) and the toast window's own capture (`toast_shot`).

```python
from deckprobe.lib import mask
from deckprobe.uitests.lib import actions
from deckprobe.uitests.lib.runner import suite

panel = suite("panel")

@panel.test("opens and saves")
def opens_and_saves(ctx):
    actions.plugin_panel(ctx, "My Plugin", "#my-plugin-qam")
    actions.choose(ctx, "settings.save", where="qam")
    with mask.also("@account"):
        ctx.screenshot_qam("panel.png")
```

## Earlier names

These keep working through 0.1.x and go in 0.2.0: `cli.py`, `probe`, `diag`, `screenshot`,
`video`, `cdp.py targets|eval|screenshot|click|console`, `perf-bench.py`, `pauseMs` in a reads
file, the `SHELF_SEL` and `NEWS_SEL` selectors, `count_selectors.shelves` and
`shelf_id_attribute` in a perf config, the `__shProbe_` binding prefix and
`DECKPROBE_HUB_PROCESS`.

## Versions

Releases are tagged `v<major>.<minor>.<patch>`. The Prepare release workflow writes each section of
[`CHANGELOG.md`](CHANGELOG.md) from the pull request titles.

## Tests

```bash
python3 -I -m unittest discover -s tests -t .
```

The Chromium tests run when `chromium` is installed; they also compile every bundled snippet.

## License

MIT. See [LICENSE](LICENSE).

## About

DeckProbe is developed by [Jonathan Santos](https://github.com/santojon).

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/santojon)
