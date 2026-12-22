<!-- PR title format: `type(optional scope): summary`, lowercase, at most 72 characters, no final period, e.g. `fix(cli): resolve relative scenario paths` or `feat(explore): list a store's fields`. The title becomes the CHANGELOG line. -->

## Summary

<!-- 1-3 sentences. What does this change do? Why? -->

## Scope check

- [ ] Stays project-agnostic: no plugin-specific selectors or globals; a new selector goes through
      `lib/selectors.py` with a placeholder default and a `DECKPROBE_*` override.
- [ ] No new third-party dependencies (Python standard library only).
- [ ] Updates [`README.md`](../README.md) and the `--help` text when adding a command, flag or config key.

## Testing

<!-- How was this verified? Offline tests, a run against a client, a UI suite. Paste the command and the relevant output. -->

```
$ python3 -I -m unittest discover -s tests -t .
```

## Compatibility

- [ ] Earlier command names, flags and environment variables keep working, or the change says which ones go.
