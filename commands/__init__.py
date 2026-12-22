"""The command groups. Each module adds its parsers and imports the library only when a command runs."""
import sys


def emit(produce) -> int:
    """Print what `produce()` returns as JSON; a connection or client error becomes exit code 2."""
    from ..lib.run import show

    try:
        value = produce()
    except (OSError, RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(show(value))
    return 0
