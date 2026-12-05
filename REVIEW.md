# Code and architecture review (`tmux-python/tmuxp`)

Posture: `stable` (declarative workspace manager and CLI built on `libtmux`; fix asymmetric or leaky boundaries at the owning module and update callers, docs, and `CHANGES` in the same diff; keep released workspace files and CLI behavior working, or ship a deprecation path).

[Posture](https://github.com/tmux-python/.github/blob/HEAD/CONTRIBUTING.md#posture) defines `experimental`, `stable` and `private`.

Review the complete change against `<base>`, including untracked files. Report all findings in one pass without editing files. [Writing conventions](.github/WRITING.md) · [Contributing gates](.github/CONTRIBUTING.md) · [AI policy](https://github.com/tmux-python/.github/blob/HEAD/AI_POLICY.md).

## 1. Layer ownership

`tmuxp` owns workspace file discovery, YAML/JSON trickledown normalization, workspace building and freezing, plugin hook dispatch, and CLI commands. `libtmux` owns tmux daemon execution, target resolution, format queries, and `Server` / `Session` / `Window` / `Pane` state.

| Layer | Modules | Owns | Must not own |
| --- | --- | --- | --- |
| CLI and REPL surface | `src/tmuxp/cli/*`, `src/tmuxp/shell.py` | Argument parsing (`load`, `freeze`, `convert`, `import_config`, `edit`, `ls`, `search`, `shell`, `debug_info`), exit codes, and terminal formatting | Workspace trickledown validation, raw `tmux` subprocesses, or `libtmux._internal` imports |
| Workspace engine and plugins | `src/tmuxp/workspace/*`, `src/tmuxp/plugin.py` | Workspace discovery (`finders.py`), trickledown inheritance (`loader.py`), schema validation (`validation.py`), `WorkspaceBuilder` (`builder/*`), `freezer.py`, `importers.py`, and `TmuxpPlugin` hooks | CLI exit calls (`sys.exit`), import-time logging configuration, or re-implementing `libtmux` option/target parsing |
| Shared config and support | `src/tmuxp/_internal/*`, `types.py`, `exc.py`, `log.py`, `util.py` | `ConfigReader`, path shortening, typed structures, `TmuxpException` hierarchy, and structured log formatting | Mutating caller config dictionaries in place or spawning `tmux` directly |
| `tmux` substrate (`libtmux`) | External `tmux-python/libtmux` public API | `Server`, `Session`, `Window`, `Pane`, options, hooks, and `libtmux.test.retry` | `tmuxp` YAML/JSON workspace schemas or CLI progress output |

### Changing the map

Do not `BLOCK` against `<base>:REVIEW.md`'s prior owner row when a pull request migrates an invariant cleanly to a single owner, updates callers, tests, and `REVIEW.md` in the same diff, and states the old and new owner in the pull request description.

### Adapters and format leaks

- **Adapter versus duplicated rule**: CLI subcommands (`src/tmuxp/cli/*`) and importers (`importers.py`) translate flags and external tmuxinator/teamocil layouts into `tmuxp` workspace dicts. Block when CLI modules duplicate `loader.py` trickledown rules or `validation.py` schema checks, or when new code imports `libtmux._internal` symbols (existing `ObjectDoesNotExist` imports in `exc.py` and `workspace/builder/classic.py` are migration debt, not precedent).
- **Zero-import format leaks**: Check dependency direction even when imports look clean. Block `workspace/*` or `_internal/*` modules that parse CLI output strings, snapshot `.ambr` headers, or `PYTEST_CURRENT_TEST` environment state, or attach test-only fields to workspace builders.

### Rejected here

- **Direct `subprocess` calls to `tmux`**: Route tmux operations through `libtmux`'s `Server`, `Session`, `Window`, and `Pane` APIs; extend `libtmux` upstream when a capability is missing.
- **Mutating caller or default workspace dictionaries in place**: Copy input mappings before expanding trickledown session/window/pane defaults in `loader.py` and `ConfigReader`.
- **Silent partial multi-step build state**: `WorkspaceBuilder` creates sessions, windows, panes, options, and plugin hooks sequentially. When step `N` or a plugin hook fails after creating tmux objects, ensure callers learn whether a live session already exists on the server before retrying or detaching.
- **Fixed `time.sleep()` waits in tests or builders**: Use `retry_until` (`libtmux.test.retry`) or deterministic tmux state queries against an isolated `tmux -L` server.
- **Unpinned upstream workarounds**: Record temporary `libtmux`, `PyYAML`, or `tmux` version workarounds in `.github/workarounds.toml` verified by the shared `check-workarounds` action in CI.

## 2. Regression baseline and decision

1. For bug fixes and behavioral changes, reproduce the failure on `<base>` (or on `<pre_fix_head>` when fixing a defect introduced earlier in the same open pull request) through the public CLI or `WorkspaceBuilder` / `loader` entry point, checking sibling subcommands (`load`, `freeze`, `convert`, `import_config`).
2. Verify the production-only revert check fails the new test inside the real owner call (for behavioral changes), then run `uv run ruff check . .github/scripts`, `uv run ruff format . .github/scripts --check`, `uv run ty check`, `uv run py.test`, and the shared `libtmux/.github/actions/check-workarounds` action, which CI runs.
3. Emit `BLOCK` or `NO FINDINGS` (plus optional non-blocking `NOTE` items). Before emitting `BLOCK` on placement, weigh the strongest boundary-adapter or ownership-transfer counter-case and state a concrete test, command, or code observation that would prove the finding wrong.

## 3. Verdict

These rules decide which findings block.

- **Base run**: A finding that code misbehaves shows its check run on `<base>` and on the change, with one line of output from each.
- **Existing and separate**: Behavior `<base>` already has does not block. Report it as a `NOTE`, unless the change adds a promise the behavior breaks; then the broken promise is the finding.
- **Unverified**: A gate nobody ran is unverified. Name the command that would run it. It holds the merge until someone runs it, and it does not make the verdict `BLOCK`.
- **Behavior defects**: A behavior defect blocks when a caller can reach it in a supported environment, or when it breaks a promise in the pull request description, a docstring, help text or the changelog. Otherwise it is a `NOTE`.
- **Checks and claims**: A weakened check, a rule written in a second place and a behavior claimed as tested with no test that bites block whether or not a caller reaches them.
