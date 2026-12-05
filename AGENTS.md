# AGENTS.md

tmuxp is a session manager for tmux: it saves and loads tmux sessions,
windows, and panes from declarative YAML or JSON workspace files, built on
[libtmux](https://github.com/tmux-python/libtmux).

Follow the conventions already in the tree, and keep a change scoped to what
was asked for.

## What is here

| Path                     | What it is                                       |
| ------------------------- | ------------------------------------------------- |
| `src/tmuxp/cli/`          | Subcommands: load, freeze, convert, import, edit, ls, search, shell, debug-info |
| `src/tmuxp/workspace/`    | `ConfigReader`, `WorkspaceBuilder`, workspace finders and freezer |
| `src/tmuxp/plugin.py`     | `TmuxpPlugin` base class and hook dispatch        |
| `src/tmuxp/exc.py`        | Exception hierarchy rooted at `TmuxpException`     |
| `src/tmuxp/_internal/`    | `ConfigReader` backend, `Colors`, non-public helpers |
| `tests/`                  | pytest suite; runs against a real tmux server      |
| `docs/`                   | Sphinx documentation source                        |
| `CHANGES`                 | Changelog, rendered as the docs changelog page      |
| `MIGRATION`               | Deprecation and migration notes                    |
| `.tmuxp.yaml`             | This project's own dev workspace file (`tmuxp load .`) |

## Which policy applies

- Documentation, user-facing text, `CHANGES`, release notes, commit messages,
  docstrings, and source comments:
  [.github/WRITING.md](.github/WRITING.md)
- Design, planning, and pull request review decisions:
  [REVIEW.md](REVIEW.md)
- Environment, the gates, tests, documentation builds, releases, and pull
  requests: [.github/CONTRIBUTING.md](.github/CONTRIBUTING.md)

Each of those is the single home for its subject. Where a rule seems to be
stated twice, the file listed above is the one that governs.

Logging conventions and CLI color semantics are scoped to `src/tmuxp/` and
live in [src/tmuxp/AGENTS.md](src/tmuxp/AGENTS.md).

## Change discipline

- Make the smallest coherent change that solves the verified problem; keep
  unrelated cleanup out of it.
- Reuse an existing file, helper, API, or test before adding a new one.
- Add a file only for a durable boundary — a distinct responsibility,
  independent reuse, or splitting an oversized module — not for a
  single-use helper or a one-line re-export.
- Add a test for every user-visible behaviour change, and a `CHANGES` entry
  for every change to the public API, CLI, configuration, or output.
- A passing gate is evidence only once it has been shown capable of failing.
  Pair a new test with a deliberate break that proves it bites.
- Before planning code changes, check the owning module and sibling entry
  points against [REVIEW.md](REVIEW.md).

## Python typing

Give callers the most precise signature that covers supported behavior. Use
`object` for a parameter only when every value is valid or when the function
accepts unknown input for validation. Narrow unknown values before using them.
Reserve `Any` for an inherently dynamic interface where Python cannot express
the input contract. Explain the reason there and keep unchecked values out of
the rest of the API.

Before weakening a type, inspect real callers and try a precise alternative.
A union can describe known alternatives, a protocol can name the operations a
caller must provide, and a type parameter can preserve the relationship between
an input and its result. Try both a supported call and a plausible misuse with
ty. Check what downstream callers infer, whether the error is understandable,
and whether existing valid calls still work. Never widen a type, cast a value,
or suppress a diagnostic solely to make the checker pass.

## Domain facts

- tmux 3.3a+, Python 3.11+ (`requires-python` in `pyproject.toml`); ty runs
  in strict mode.
- One console script (`tmuxp`) and one plugin entry-point group
  (`tmuxp.workspace_builders`).
- A workspace file is YAML or JSON; values trickle down session → window →
  pane, so a key set at the session level is a default a window or pane can
  override.
- Tests get tmux from libtmux's pytest plugin. The `server` and `session`
  fixtures give an isolated server and a session on it, `TestServer` builds
  further independent servers, and overriding `session_params` changes how
  the session is created. Use them in place of hand-built tmux setup or
  teardown.

## References

- Changelog: `CHANGES` (rendered at <https://tmuxp.git-pull.com/history/>)
- Docs: <https://tmuxp.git-pull.com>
- Upstream: <https://github.com/tmux-python/libtmux>
