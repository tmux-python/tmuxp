"""Public load discovery, multi-workspace dispatch, and session targeting."""

from __future__ import annotations

import pathlib
import shlex
import typing as t

import pytest

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


def _config(session: str, window: str = "work") -> dict[str, object]:
    return {"session_name": session, "windows": [{"window_name": window}]}


def _yaml(name: str) -> str:
    return f"session_name: '{name}'\nwindows:\n  - window_name: work\n"


@pytest.mark.parametrize(
    ("filename", "argument", "session", "kind"),
    [
        pytest.param(
            "x.json", "./x.json", "explicit-json", "json", id="explicit-json-file"
        ),
        pytest.param(
            "project with spaces/.tmuxp.yaml",
            "./project with spaces",
            "directory",
            "yaml",
            id="project-directory-with-spaces",
        ),
        pytest.param(
            ".tmuxp.yml", ".", "here", "yaml", id="current-directory-short-extension"
        ),
        pytest.param(
            "nested/.tmuxp.json",
            "./nested",
            "directory-json",
            "json",
            id="project-discovery-falls-through-to-json",
        ),
        pytest.param(
            "configs/demo.yml",
            "demo",
            "saved-workspace",
            "yaml",
            id="bare-name-in-config-directory",
        ),
        pytest.param(
            "other/w.yaml",
            "./other/../other/w.yaml",
            "normalized",
            "yaml",
            id="normalized-relative-path",
        ),
    ],
)
def test_load_workspace_input(
    workspace: WorkspaceRun, filename: str, argument: str, session: str, kind: str
) -> None:
    """Load from the selected source and check the native session and window."""
    workspace.write(filename, _config(session) if kind == "json" else _yaml(session))
    workspace.load(argument)
    workspace.observe("discovered session", workspace.sessions(), [session])
    workspace.observe("discovered window", workspace.windows(session), ["work"])


def test_absolute_config_from_another_directory(workspace: WorkspaceRun) -> None:
    """Resolve an absolute workspace path independently of CLI cwd."""
    source = workspace.write("project/config.json", _config("absolute", "chosen"))
    elsewhere = workspace.directory / "elsewhere"
    elsewhere.mkdir()
    workspace.write("elsewhere/.tmuxp.yaml", _yaml("wrong-project"))
    workspace.load(source, cwd=elsewhere)
    workspace.observe(
        "absolute source beats unrelated cwd", workspace.sessions(), ["absolute"]
    )
    workspace.observe(
        "window from selected source", workspace.windows("absolute"), ["chosen"]
    )


def test_explicit_file_disambiguates_project_directory(workspace: WorkspaceRun) -> None:
    """Respect an explicit file when a directory contains multiple workspaces."""
    workspace.write("project/.tmuxp.yaml", _yaml("yaml-workspace"))
    selected = workspace.write("project/.tmuxp.json", _config("json-workspace"))
    workspace.load(selected)
    workspace.observe(
        "explicit file selected alone", workspace.sessions(), ["json-workspace"]
    )


def test_workspace_symlink_loads_its_target(workspace: WorkspaceRun) -> None:
    """Load the workspace reached through a symlink."""
    target = workspace.write(
        "source/workspace.json", _config("symlinked", "target-window")
    )
    alias = workspace.directory / "shortcut.json"
    alias.symlink_to(target)
    workspace.load(alias)
    workspace.observe(
        "symlink target window", workspace.windows("symlinked"), ["target-window"]
    )


def test_home_path_expands_without_ambient_workspace(workspace: WorkspaceRun) -> None:
    """Resolve a tilde path in the test's isolated user directory."""
    path = pathlib.Path(workspace.env["HOME"]) / "saved.json"
    workspace.write(str(path), _config("home-source"))
    workspace.load("~/saved.json")
    workspace.observe("tilde source selected", workspace.sessions(), ["home-source"])


def test_expand_session_and_window_names(workspace: WorkspaceRun) -> None:
    """Resolve environment references used in native identifiers."""
    workspace.env["FIRE_NAME"] = "known"
    source = workspace.write(
        "named.json", _config("${FIRE_NAME}-session", "${FIRE_NAME}-window")
    )
    workspace.load(source)
    workspace.observe(
        "resolved identifiers", workspace.windows("known-session"), ["known-window"]
    )


def test_session_name_override(workspace: WorkspaceRun) -> None:
    """Create only the CLI-selected name with the configured windows."""
    source = workspace.write("override.json", _config("configured", "build"))
    workspace.load(source, flags=("-s", "override"))
    workspace.observe("only override session", workspace.sessions(), ["override"])
    workspace.observe(
        "config survives name override", workspace.windows("override"), ["build"]
    )


def test_multi_file_session_override_applies_to_last(workspace: WorkspaceRun) -> None:
    """Load both files and apply the name override to the final workspace."""
    first = workspace.write("one.json", _config("first", "one"))
    second = workspace.write("two.json", _config("second", "two"))
    workspace.load(first, second, flags=("-s", "last"))
    workspace.observe(
        "multi-file session names", workspace.sessions(), ["first", "last"]
    )
    workspace.observe("last file after override", workspace.windows("last"), ["two"])


def test_multiple_configs_keep_windows_separate(workspace: WorkspaceRun) -> None:
    """Create separate sessions from one invocation with multiple paths."""
    first = workspace.write("one.json", _config("first", "one"))
    second = workspace.write("two.json", _config("second", "two"))
    workspace.load(first, second)
    workspace.observe("first file windows", workspace.windows("first"), ["one"])
    workspace.observe("second file windows", workspace.windows("second"), ["two"])


def test_load_reuses_exact_session_without_dispatching_commands(
    workspace: WorkspaceRun,
) -> None:
    """Preserve a live matching workspace and leave its configured command unsent."""
    workspace.tmux("new-session", "-d", "-s", "existing", "-n", "preserved")
    (initial,) = workspace.panes("existing:preserved")
    source = workspace.write(
        "repeat.json",
        {
            "session_name": "existing",
            "windows": [
                {"window_name": "replace", "panes": ["printf redirected > unexpected"]}
            ],
        },
    )
    workspace.load(source)
    workspace.observe("window retained", workspace.windows("existing"), ["preserved"])
    workspace.observe(
        "original pane identity", workspace.panes("existing:preserved"), [initial]
    )
    barrier = workspace.directory / "original-shell-receipt"
    command = f"printf '%s\\n' still-live > {shlex.quote(str(barrier))}"
    workspace.tmux("send-keys", "-l", "-t", initial, command)
    workspace.tmux("send-keys", "-t", initial, "Enter")
    workspace.observe(
        "original shell accepted subsequent input",
        workspace.read_result(barrier, ending="\n"),
        "still-live\n",
    )
    workspace.observe(
        "unreplayed command receipt",
        (workspace.directory / "unexpected").exists(),
        False,
    )


def test_session_prefix_does_not_claim_another_workspace(
    workspace: WorkspaceRun,
) -> None:
    """Create the short name beside an existing longer name."""
    workspace.tmux("new-session", "-d", "-s", "build-longer", "-n", "untouched")
    source = workspace.write("target.json", _config("build", "requested"))
    workspace.load(source)
    workspace.observe(
        "both session names", workspace.sessions(), ["build", "build-longer"]
    )
    workspace.observe(
        "longer target preserved", workspace.windows("build-longer"), ["untouched"]
    )
    workspace.observe(
        "exact requested target", workspace.windows("build"), ["requested"]
    )


def test_append_uses_the_current_pane_session(workspace: WorkspaceRun) -> None:
    """Append to the session selected by TMUX_PANE beside a competing session."""
    workspace.tmux("new-session", "-d", "-s", "current", "-n", "existing")
    workspace.tmux("new-session", "-d", "-s", "peer", "-n", "keep")
    (current,) = workspace.panes("current:existing")
    source = workspace.write("append.json", _config("unused", "extra"))
    result = workspace.cli(
        "load",
        "-a",
        "-y",
        "--no-progress",
        str(source),
        variables={"TMUX": f"{workspace.endpoint},0,0", "TMUX_PANE": current},
    )
    workspace.observe("append CLI exit", result.returncode, 0)
    workspace.observe(
        "append kept both sessions", workspace.sessions(), ["current", "peer"]
    )
    workspace.observe(
        "append destination", workspace.windows("current"), ["existing", "extra"]
    )
    workspace.observe("other session", workspace.windows("peer"), ["keep"])


def test_detached_load_ignores_current_pane_for_destination(
    workspace: WorkspaceRun,
) -> None:
    """Start a separate session even with an inside-tmux context."""
    workspace.tmux("new-session", "-d", "-s", "current", "-n", "existing")
    (current,) = workspace.panes("current:existing")
    source = workspace.write("detach.json", _config("new-workspace", "extra"))
    result = workspace.cli(
        "load",
        "-d",
        "-y",
        "--no-progress",
        str(source),
        variables={"TMUX": f"{workspace.endpoint},0,0", "TMUX_PANE": current},
    )
    workspace.observe("inside detached exit", result.returncode, 0)
    workspace.observe(
        "separate detached session", workspace.sessions(), ["current", "new-workspace"]
    )
    workspace.observe(
        "ambient pane remains", workspace.panes("current:existing"), [current]
    )


def test_filename_and_session_name_are_independent(workspace: WorkspaceRun) -> None:
    """Use the configured session name even when a filename stem already exists."""
    workspace.tmux("new-session", "-d", "-s", "deploy", "-n", "old")
    source = workspace.write("deploy.json", _config("release", "check"))
    workspace.load(source)
    workspace.observe(
        "file stem stays separate", workspace.sessions(), ["deploy", "release"]
    )
    workspace.observe(
        "workspace-defined session", workspace.windows("release"), ["check"]
    )


def test_load_reports_no_attached_client(workspace: WorkspaceRun) -> None:
    """Leave the new session detached with a native attachment count of zero."""
    source = workspace.write("detached.json", _config("detached"))
    workspace.load(source)
    workspace.observe(
        "native detached state",
        workspace.tmux(
            "display-message", "-p", "-t", "detached", "#{session_attached}"
        ),
        "0",
    )
