"""Freeze and restore live session evidence across tmuxp's file boundary."""

from __future__ import annotations

import json
import pathlib
import typing as t

import yaml

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


def _session(
    workspace: WorkspaceRun, name: str = "source", window: str = "build"
) -> None:
    workspace.tmux(
        "new-session", "-d", "-s", name, "-n", window, "-c", str(workspace.directory)
    )


def _freeze(
    workspace: WorkspaceRun,
    destination: str = "frozen.json",
    *flags: str,
    target: str = "source",
) -> pathlib.Path:
    path = workspace.directory / destination
    result = workspace.cli("freeze", target, "-y", "-o", str(path), *flags)
    workspace.observe("freeze exit", result.returncode, 0)
    workspace.observe("requested output was written", path.is_file(), True)
    return path


def test_freeze_serializes_native_session_name_as_json(workspace: WorkspaceRun) -> None:
    """Choose JSON by suffix and recover the native name through its parser."""
    _session(workspace, "release-blue")
    data = json.loads(_freeze(workspace, target="release-blue").read_text())
    workspace.observe("saved native name", data["session_name"], "release-blue")


def test_freeze_serializes_yaml_when_requested_by_suffix(
    workspace: WorkspaceRun,
) -> None:
    """Choose YAML by suffix and preserve a named window."""
    _session(workspace, window="watch queue")
    artifact = _freeze(workspace, "frozen.yaml")
    text = artifact.read_text(encoding="utf-8")
    workspace.observe("YAML mapping emitted", text.startswith("session_name:"), True)
    data = yaml.safe_load(text)
    workspace.observe(
        "frozen YAML window", data["windows"][0]["window_name"], "watch queue"
    )


def test_freeze_explicit_format_wins_over_suffix(workspace: WorkspaceRun) -> None:
    """Serialize the requested format even when the destination suffix differs."""
    _session(workspace)
    artifact = _freeze(workspace, "report.yaml", "--workspace-format", "json")
    workspace.observe(
        "explicit JSON syntax",
        json.loads(artifact.read_text())["session_name"],
        "source",
    )


def test_freeze_creates_requested_parent_directories(workspace: WorkspaceRun) -> None:
    """Write the workspace at the nested path requested by the caller."""
    _session(workspace)
    path = _freeze(workspace, "snapshots/2026/workspace.json")
    workspace.observe(
        "nested artifact",
        path.relative_to(workspace.directory).as_posix(),
        "snapshots/2026/workspace.json",
    )
    workspace.observe(
        "valid nested artifact", json.loads(path.read_text())["session_name"], "source"
    )


def test_freeze_force_replaces_the_named_artifact(workspace: WorkspaceRun) -> None:
    """Replace a selected existing file and preserve its neighboring file."""
    _session(workspace)
    workspace.write("frozen.json", "previous artifact")
    peer = workspace.write("keep.json", "unchanged neighbor")
    artifact = _freeze(workspace, "frozen.json", "--force")
    workspace.observe(
        "new contents after force",
        json.loads(artifact.read_text())["session_name"],
        "source",
    )
    workspace.observe("neighboring file", peer.read_text(), "unchanged neighbor")


def test_freeze_quiet_leaves_stdout_empty(workspace: WorkspaceRun) -> None:
    """Save an artifact without a success banner in quiet mode."""
    _session(workspace)
    result = workspace.cli(
        "freeze", "source", "-y", "-q", "-o", str(workspace.directory / "quiet.json")
    )
    workspace.observe("quiet freeze status", result.returncode, 0)
    workspace.observe("quiet stdout bytes", result.stdout.hex(), "")
    workspace.observe(
        "saved quiet artifact", (workspace.directory / "quiet.json").is_file(), True
    )


def test_freeze_picks_exact_session_among_prefix_peers(workspace: WorkspaceRun) -> None:
    """Select the requested live session and leave its prefix peer alone."""
    _session(workspace, "run-preview", "preview")
    _session(workspace, "run", "release")
    data = json.loads(_freeze(workspace, target="run").read_text())
    workspace.observe(
        "selected frozen window",
        [row["window_name"] for row in data["windows"]],
        ["release"],
    )
    workspace.observe("peer window", workspace.windows("run-preview"), ["preview"])


def test_freeze_records_live_window_user_option(workspace: WorkspaceRun) -> None:
    """Distinguish custom options on the target from server defaults."""
    _session(workspace)
    workspace.tmux(
        "set-option", "-w", "-t", "source:build", "@fire_owner", "queue blue"
    )
    data = json.loads(_freeze(workspace).read_text())
    workspace.observe(
        "custom window option",
        data["windows"][0]["options"]["@fire_owner"],
        "queue blue",
    )


def test_freeze_represents_shared_cwd_once(workspace: WorkspaceRun) -> None:
    """Save the common directory on the window for multiple panes."""
    _session(workspace)
    workspace.tmux(
        "split-window", "-t", "source:build", "-d", "-c", str(workspace.directory)
    )
    data = json.loads(_freeze(workspace).read_text())
    work = data["windows"][0]
    workspace.observe(
        "shared window directory", work["start_directory"], str(workspace.directory)
    )
    workspace.observe("two panes saved", len(work["panes"]), 2)


def test_freeze_records_distinct_pane_directories(workspace: WorkspaceRun) -> None:
    """Record a directory change for panes with different live paths."""
    _session(workspace)
    branch = workspace.directory / "branch"
    branch.mkdir()
    workspace.tmux("split-window", "-t", "source:build", "-d", "-c", str(branch))
    data = json.loads(_freeze(workspace).read_text())
    work = data["windows"][0]
    workspace.observe("common start directory absent", "start_directory" in work, False)
    workspace.observe(
        "distinct directories",
        [pane["shell_command"][0] for pane in work["panes"]],
        [f"cd {workspace.directory}", f"cd {branch}"],
    )


def test_freeze_load_roundtrip_preserves_window_focus_and_names(
    workspace: WorkspaceRun,
) -> None:
    """Restore the chosen window from the saved configuration under a new name."""
    _session(workspace)
    workspace.tmux("new-window", "-d", "-t", "source", "-n", "observe")
    workspace.tmux("select-window", "-t", "source:observe")
    frozen = _freeze(workspace)
    workspace.load(frozen, flags=("-s", "restored"))
    workspace.observe(
        "restored windows", workspace.windows("restored"), ["build", "observe"]
    )
    workspace.observe(
        "restored active window",
        workspace.tmux("display-message", "-p", "-t", "restored", "#{window_name}"),
        "observe",
    )


def test_freeze_load_roundtrip_preserves_geometry_and_pane_focus(
    workspace: WorkspaceRun,
) -> None:
    """Restore a selected nonfirst pane in a horizontal tile without reusing IDs."""
    _session(workspace)
    workspace.tmux(
        "split-window", "-h", "-t", "source:build", "-c", str(workspace.directory)
    )
    fields = "#{pane_left}:#{pane_top}:#{pane_width}:#{pane_height}:#{pane_active}"
    original = workspace.panes("source:build", fields)
    frozen = _freeze(workspace)
    workspace.load(frozen, flags=("-s", "restored"))
    workspace.observe(
        "geometry and selection after restore",
        workspace.panes("restored:build", fields),
        original,
    )
    workspace.observe(
        "different pane identities",
        set(workspace.panes("source:build")).isdisjoint(
            workspace.panes("restored:build")
        ),
        True,
    )


def test_freeze_leaves_live_sessions_and_active_pane_unchanged(
    workspace: WorkspaceRun,
) -> None:
    """Check that freezing reads live state without selecting another pane."""
    _session(workspace)
    _session(workspace, "peer", "other")
    workspace.tmux("split-window", "-t", "source:build", "-c", str(workspace.directory))
    fields = "#{pane_id}:#{pane_pid}:#{pane_active}"
    before = workspace.panes("source:build", fields)
    _freeze(workspace)
    workspace.observe(
        "same live pane/selection state",
        workspace.panes("source:build", fields),
        before,
    )
    workspace.observe(
        "freeze left both sessions", workspace.sessions(), ["peer", "source"]
    )
