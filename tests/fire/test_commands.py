"""Observe which commands run, in what order, and at which boundaries."""

from __future__ import annotations

import json
import pathlib
import shlex
import sys
import typing as t

import pytest
from libtmux.test.retry import retry_until

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


def _append(value: str, destination: str | pathlib.Path = "trace") -> str:
    return f"printf '%s\\n' {shlex.quote(value)} >> {shlex.quote(str(destination))}"


def _terminal(
    workspace: WorkspaceRun,
    panes: list[object],
    *,
    window: t.Mapping[str, object] | None = None,
    **session: object,
) -> None:
    config = {
        "session_name": "fire",
        "windows": [{"window_name": "commands", "panes": panes, **(window or {})}],
        **session,
    }
    workspace.load(workspace.write("commands.json", config))


def _trace(workspace: WorkspaceRun, path: pathlib.Path, last: str) -> list[str]:
    return workspace.read_result(path, ending=f"{last}\n").splitlines()


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        pytest.param(_append("one command"), ["one command"], id="inline-pane-command"),
        pytest.param(
            {"shell_command": _append("one field")},
            ["one field"],
            id="scalar-command-field",
        ),
        pytest.param(
            [_append("first"), _append("done")],
            ["first", "done"],
            id="inline-command-list-order",
        ),
        pytest.param(
            {"shell_command": [{"cmd": _append("structured"), "enter": True}]},
            ["structured"],
            id="command-record",
        ),
    ],
)
def test_shell_command_forms(
    workspace: WorkspaceRun, definition: object, expected: list[str]
) -> None:
    """Execute supported command forms and observe their marker sequence."""
    _terminal(workspace, [definition])
    workspace.observe(
        "actual command markers",
        _trace(workspace, workspace.directory / "trace", expected[-1]),
        expected,
    )


@pytest.mark.parametrize("scope", ["session", "window", "pane"])
def test_scope_before_command(workspace: WorkspaceRun, scope: str) -> None:
    """Run a command from the named before scope ahead of the pane body."""
    prepend = {"shell_command_before": _append(scope)}
    pane: dict[str, object] = {"shell_command": _append("done")}
    if scope == "pane":
        pane.update(prepend)
    _terminal(
        workspace,
        [pane],
        window=prepend if scope == "window" else None,
        **(prepend if scope == "session" else {}),
    )
    workspace.observe(
        "before command then body",
        _trace(workspace, workspace.directory / "trace", "done"),
        [scope, "done"],
    )


def test_nested_before_commands_and_split_cwds(workspace: WorkspaceRun) -> None:
    """Compose before scopes while pane commands stay in their own directories."""
    jobs = [workspace.directory / label for label in ("left pane", "right pane")]
    for cwd in jobs:
        cwd.mkdir()
    left, right = jobs
    _terminal(
        workspace,
        [
            {
                "start_directory": str(left),
                "shell_command_before": [_append("left-only")],
                "shell_command": _append("left-done"),
            },
            {
                "start_directory": str(right),
                "shell_command_before": [_append("right-only")],
                "shell_command": _append("right-done"),
            },
        ],
        window={"shell_command_before": [_append("window-1"), _append("window-2")]},
        shell_command_before=_append("session"),
    )
    workspace.observe(
        "left launch chronology",
        _trace(workspace, left / "trace", "left-done"),
        ["session", "window-1", "window-2", "left-only", "left-done"],
    )
    workspace.observe(
        "right launch chronology",
        _trace(workspace, right / "trace", "right-done"),
        ["session", "window-1", "window-2", "right-only", "right-done"],
    )


def test_yaml_block_command_runs_shell_conditional(workspace: WorkspaceRun) -> None:
    """Keep line breaks and branch syntax in a YAML block command."""
    source = workspace.write(
        "multiline.yml",
        """
session_name: fire
windows:
  - window_name: commands
    panes:
      - shell_command: |-
          if true; then
            printf '%s\\n' ready >> trace
            printf '%s\\n' done >> trace
          fi
""",
    )
    workspace.load(source)
    workspace.observe(
        "block command markers",
        _trace(workspace, workspace.directory / "trace", "done"),
        ["ready", "done"],
    )


def test_enter_false_leaves_input_pending_until_native_enter(
    workspace: WorkspaceRun,
) -> None:
    """Witness the exact unsubmitted command, then submit it from the owned server."""
    command = _append("submitted")
    _terminal(workspace, [{"enter": False, "shell_command": command}])
    (pane,) = workspace.panes("fire:commands")
    assert retry_until(
        lambda: command in workspace.tmux("capture-pane", "-p", "-t", pane),
        seconds=8,
        raises=False,
    ), "the staged command never appeared in the pane"
    receipt = workspace.directory / "trace"
    workspace.observe(
        "receipt absent before explicit submission", receipt.exists(), False
    )
    workspace.tmux("send-keys", "-t", pane, "Enter")
    workspace.observe(
        "native submission executed the input",
        _trace(workspace, receipt, "submitted"),
        ["submitted"],
    )


def test_enter_per_command_overrides_pane_default(workspace: WorkspaceRun) -> None:
    """Submit a command whose pane leaves input pending by default."""
    _terminal(
        workspace,
        [
            {
                "enter": False,
                "shell_command": [{"cmd": _append("explicit-enter"), "enter": True}],
            }
        ],
    )
    workspace.observe(
        "structured enter receipt",
        _trace(workspace, workspace.directory / "trace", "explicit-enter"),
        ["explicit-enter"],
    )


def test_command_arguments_keep_metacharacters_literal(workspace: WorkspaceRun) -> None:
    """Read literal dollar signs, globs and apostrophes after shell parsing."""
    literal = "price $7 * build's output"
    _terminal(workspace, [_append(literal)])
    workspace.observe(
        "literal shell value",
        _trace(workspace, workspace.directory / "trace", literal),
        [literal],
    )


def test_bootstrap_relative_script_precedes_workspace_command(
    workspace: WorkspaceRun,
) -> None:
    """Run a relative before_script and make the pane consume the emitted artifact."""
    script = workspace.write(
        "project/bootstrap", "#!/bin/sh\nprintf '%s\\n' boot > ready\n"
    )
    script.chmod(0o700)
    source = workspace.write(
        "project/workspace.json",
        {
            "session_name": "fire",
            "start_directory": "./",
            "before_script": "./bootstrap",
            "windows": [
                {
                    "window_name": "commands",
                    "panes": ["test -s ready && printf '%s\\n' used > trace"],
                }
            ],
        },
    )
    workspace.load(workspace.short_source_path(source))
    workspace.observe(
        "bootstrap artifact contents", (script.parent / "ready").read_text(), "boot\n"
    )
    workspace.observe(
        "pane ran after bootstrap",
        _trace(workspace, script.parent / "trace", "used"),
        ["used"],
    )


def test_bootstrap_runs_in_configured_session_directory(
    workspace: WorkspaceRun,
) -> None:
    """Read the actual bootstrap working directory from a child receipt."""
    destination = workspace.directory / "checkout"
    destination.mkdir()
    program = workspace.write(
        "bootstrap.py",
        "import pathlib\n"
        "pathlib.Path('bootstrap-cwd').write_text(str(pathlib.Path.cwd()))\n",
    )
    _terminal(
        workspace,
        [None],
        start_directory=str(destination),
        before_script=shlex.join([sys.executable, str(program)]),
    )
    workspace.observe(
        "bootstrap process cwd",
        (destination / "bootstrap-cwd").read_text(),
        str(destination),
    )


def test_bootstrap_arguments_arrive_without_shell_reparsing(
    workspace: WorkspaceRun,
) -> None:
    """Pass quoted arguments to before_script without expanding them as shell syntax."""
    program = workspace.write(
        "bootstrap.py",
        "import json, pathlib, sys\n"
        "pathlib.Path('bootstrap-args').write_text(json.dumps(sys.argv[1:]))\n",
    )
    arguments = ["literal > never", "two words", "", "--", "*", "$7"]
    _terminal(
        workspace,
        [None],
        before_script=shlex.join([sys.executable, str(program), *arguments]),
    )
    argv = json.loads((workspace.directory / "bootstrap-args").read_text())
    workspace.observe("bootstrap argv", argv, arguments)
    workspace.observe(
        "uncreated redirect target", (workspace.directory / "never").exists(), False
    )


def test_synchronize_panes_starts_after_individual_commands(
    workspace: WorkspaceRun,
) -> None:
    """After isolated setup, the requested synchronization fans a later command out."""
    left = workspace.directory / "left"
    right = workspace.directory / "right"
    left.mkdir()
    right.mkdir()
    _terminal(
        workspace,
        [
            {"start_directory": str(left), "shell_command": _append("left-setup")},
            {"start_directory": str(right), "shell_command": _append("right-setup")},
        ],
        window={"options_after": {"synchronize-panes": True}},
    )
    workspace.observe(
        "left setup", _trace(workspace, left / "trace", "left-setup"), ["left-setup"]
    )
    workspace.observe(
        "right setup",
        _trace(workspace, right / "trace", "right-setup"),
        ["right-setup"],
    )
    workspace.tmux(
        "send-keys",
        "-t",
        workspace.panes("fire:commands")[0],
        _append("broadcast"),
        "Enter",
    )
    workspace.observe(
        "left after synchronization",
        _trace(workspace, left / "trace", "broadcast"),
        ["left-setup", "broadcast"],
    )
    workspace.observe(
        "right after synchronization",
        _trace(workspace, right / "trace", "broadcast"),
        ["right-setup", "broadcast"],
    )
