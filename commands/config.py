"""`config`: the project settings in use and the file they came from."""
import os

from . import emit


def add(sub) -> None:
    p = sub.add_parser("config", help="show which deckprobe.config.json is in use and the settings that apply")
    p.set_defaults(func=config)


def config(args) -> int:
    from ..lib import config as settings

    def produce():
        names = sorted(name for name in os.environ if name.startswith("DECKPROBE_"))
        return {
            "file": str(settings.used.path) if settings.used else None,
            "ignored": settings.ignored,
            "settings": {name: os.environ[name] for name in names},
        }

    return emit(produce)
