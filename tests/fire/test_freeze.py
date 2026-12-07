"""Freeze and restore live session evidence across tmuxp's file boundary."""

from __future__ import annotations

import json
import pathlib
import shlex
import typing as t

import pytest
import yaml

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


def _session(
    workspace: WorkspaceRun,
    name: str = "source",
    window: str = "build",
    *,
    directory: pathlib.Path | None = None,
) -> None:
    workspace.tmux(
        "new-session",
        "-d",
        "-s",
        name,
        "-n",
        window,
        "-c",
        str(directory or workspace.directory),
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


def _source_paths(workspace: WorkspaceRun, paths: list[pathlib.Path]) -> None:
    for path in paths:
        path.mkdir(exist_ok=True)
    _session(workspace, directory=paths[0])
    for path in paths[1:]:
        workspace.tmux("split-window", "-t", "source:build", "-d", "-c", str(path))
    expected = [str(path) for path in paths]
    workspace.observe(
        "source shells report their launch directories",
        _probe_shell_directories(workspace, "source:build"),
        expected,
    )
    workspace.observe(
        "live source pane directories",
        workspace.panes("source:build", "#{pane_current_path}"),
        expected,
    )


def _probe_shell_directories(workspace: WorkspaceRun, target: str) -> list[str]:
    receipts = []
    for pane in workspace.panes(target):
        receipt = workspace.directory / f"cwd-{pane.removeprefix('%')}.txt"
        workspace.send_line(pane, f"pwd -P > {shlex.quote(str(receipt))}")
        receipts.append(receipt)
    return [
        workspace.read_result(receipt, ending="\n").removesuffix("\n")
        for receipt in receipts
    ]


def test_freeze_restores_distinct_pane_directories(workspace: WorkspaceRun) -> None:
    """Run each restored shell in the original pane's physical directory."""
    paths = [
        workspace.endpoint.parent.resolve() / name for name in ("checkout", "scratch")
    ]
    _source_paths(workspace, paths)
    workspace.load(_freeze(workspace), flags=("-s", "restored"))
    workspace.observe(
        "restored shell directories",
        _probe_shell_directories(workspace, "restored:build"),
        [str(path) for path in paths],
    )


class UnquotedFreezeDirectory(AssertionError):
    """Unquoted replayed cd left both restored shells in their launch directory."""


@pytest.mark.xfail(
    strict=True,
    raises=UnquotedFreezeDirectory,
    reason="freeze emits unquoted pane cd commands",
)
def test_freeze_restores_distinct_directories_with_spaces(
    workspace: WorkspaceRun,
) -> None:
    """Exercise and retain the actual cwd failure for a shell-sensitive pane path."""
    paths = [
        workspace.endpoint.parent.resolve() / name
        for name in ("code checkout", "build queue")
    ]
    _source_paths(workspace, paths)
    frozen = _freeze(workspace)
    launch = workspace.endpoint.parent.resolve() / "restore"
    launch.mkdir()
    workspace.load(frozen, flags=("-s", "restored"), cwd=launch)
    actual = _probe_shell_directories(workspace, "restored:build")
    try:
        workspace.observe(
            "restored shell directories", actual, [str(path) for path in paths]
        )
    except AssertionError as error:
        panes = workspace.panes("restored:build")
        transcripts = [
            workspace.tmux("capture-pane", "-p", "-J", "-t", pane) for pane in panes
        ]
        unquoted_commands = all(
            f"cd {path}" in transcript
            for path, transcript in zip(paths, transcripts, strict=True)
        )
        if unquoted_commands and actual == [str(launch)] * len(paths):
            raise UnquotedFreezeDirectory(str(error)) from error
        raise


def test_freeze_restores_shared_shell_sensitive_directory(
    workspace: WorkspaceRun,
) -> None:
    """The window cwd field restores a shared path containing shell punctuation."""
    path = workspace.directory / "owner's work; queue"
    _source_paths(workspace, [path, path])
    workspace.load(_freeze(workspace), flags=("-s", "restored"))
    workspace.observe(
        "restored shared shell directory",
        _probe_shell_directories(workspace, "restored:build"),
        [str(path), str(path)],
    )


def test_freeze_follows_changed_shell_directory(workspace: WorkspaceRun) -> None:
    """Freeze the current working directory after an actual shell cd."""
    _session(workspace)
    location = workspace.directory / "branch-switch"
    location.mkdir()
    (pane,) = workspace.panes("source:build")
    workspace.send_line(pane, f"cd {shlex.quote(str(location))}")
    workspace.observe(
        "directory before freeze",
        _probe_shell_directories(workspace, "source:build"),
        [str(location)],
    )
    workspace.load(_freeze(workspace), flags=("-s", "restored"))
    workspace.observe(
        "restored changed directory",
        _probe_shell_directories(workspace, "restored:build"),
        [str(location)],
    )


def test_freeze_saves_physical_directory_after_symlink_removal(
    workspace: WorkspaceRun,
) -> None:
    """Load the saved cwd after the alias used to start the source shell is gone."""
    physical = workspace.directory / "physical-checkout"
    physical.mkdir()
    alias = workspace.directory / "checkout"
    alias.symlink_to(physical)
    _session(workspace, directory=alias)
    frozen = _freeze(workspace)
    alias.unlink()
    workspace.load(frozen, flags=("-s", "restored"))
    workspace.observe(
        "restored physical cwd",
        _probe_shell_directories(workspace, "restored:build"),
        [str(physical)],
    )


def test_freeze_recovers_after_original_session_is_gone(
    workspace: WorkspaceRun,
) -> None:
    """Restore under the original name after losing the source session."""
    _session(workspace)
    _session(workspace, "peer", "watch")
    original = workspace.panes("source:build")
    peer = workspace.panes("peer:watch")
    frozen = _freeze(workspace)
    workspace.tmux("kill-session", "-t", "source")
    workspace.observe(
        "only peer survives source removal", workspace.sessions(), ["peer"]
    )
    workspace.load(frozen)
    workspace.observe("source name reused", workspace.sessions(), ["peer", "source"])
    workspace.observe(
        "new source pane identity",
        set(original).isdisjoint(workspace.panes("source:build")),
        True,
    )
    workspace.observe("peer pane untouched", workspace.panes("peer:watch"), peer)


def test_freeze_uses_current_pane_session_when_target_omitted(
    workspace: WorkspaceRun,
) -> None:
    """Find the live session owning TMUX_PANE with a competing session present."""
    _session(workspace, "first", "unrelated")
    _session(workspace, "workspace", "chosen")
    (pane,) = workspace.panes("workspace:chosen")
    destination = workspace.directory / "frozen.json"
    result = workspace.cli(
        "freeze", "-y", "-o", str(destination), variables={"TMUX_PANE": pane}
    )
    workspace.observe("implicit freeze succeeded", result.returncode, 0)
    saved = json.loads(destination.read_text())
    workspace.observe("implicit source name", saved["session_name"], "workspace")
    workspace.observe(
        "implicit source window", saved["windows"][0]["window_name"], "chosen"
    )


def test_freeze_declined_snapshot_writes_nothing(workspace: WorkspaceRun) -> None:
    """Leave the requested output untouched when the initial save prompt is declined."""
    _session(workspace)
    path = workspace.directory / "declined.json"
    result = workspace.cli("freeze", "source", "-o", str(path), stdin=b"n\n")
    workspace.observe("declined snapshot status", result.returncode, 0)
    workspace.observe("output absent after declining", path.exists(), False)
    workspace.observe("live source remains", workspace.sessions(), ["source"])


def test_freeze_declined_destination_preserves_existing_file(
    workspace: WorkspaceRun,
) -> None:
    """Decline the final save confirmation after accepting the snapshot."""
    _session(workspace)
    path = workspace.write("saved.json", '{"previous":true}')
    result = workspace.cli("freeze", "source", "-o", str(path), stdin=b"y\nn\n")
    workspace.observe("declined destination status", result.returncode, 0)
    workspace.observe(
        "earlier destination retained", path.read_text(), '{"previous":true}'
    )


def test_freeze_default_path_is_loadable_by_workspace_name(
    workspace: WorkspaceRun,
) -> None:
    """Accept the generated path and load the artifact by its configured name."""
    _session(workspace)
    result = workspace.cli("freeze", "source", "-y", stdin=b"\n")
    workspace.observe("default location status", result.returncode, 0)
    workspace.observe(
        "default YAML name", (workspace.config_dir / "source.yaml").is_file(), True
    )
    workspace.load("source", flags=("-s", "from-default"))
    workspace.observe(
        "loaded via bare workspace name", workspace.windows("from-default"), ["build"]
    )


def test_freeze_prompt_rejects_existing_destination_and_accepts_next(
    workspace: WorkspaceRun,
) -> None:
    """Keep the previous artifact when the prompted destination already exists."""
    _session(workspace)
    first = workspace.write("first.json", "prior artifact")
    second = workspace.directory / "second.json"
    result = workspace.cli(
        "freeze", "source", "-y", stdin=f"{first}\n{second}\n".encode()
    )
    workspace.observe("replacement destination status", result.returncode, 0)
    workspace.observe("first artifact untouched", first.read_text(), "prior artifact")
    workspace.observe(
        "new destination names source",
        json.loads(second.read_text())["session_name"],
        "source",
    )


def test_freeze_restores_window_local_options_independently(
    workspace: WorkspaceRun,
) -> None:
    """Restore independently scoped values on two windows of the same session."""
    _session(workspace)
    workspace.tmux("new-window", "-d", "-t", "source", "-n", "watch")
    workspace.tmux("set-option", "-w", "-t", "source:build", "@queue", "compile")
    workspace.tmux("set-option", "-w", "-t", "source:watch", "@queue", "observe")
    workspace.load(_freeze(workspace), flags=("-s", "restored"))
    workspace.observe(
        "restored independent window options",
        [
            workspace.tmux("show-options", "-wv", "-t", f"restored:{name}", "@queue")
            for name in ("build", "watch")
        ],
        ["compile", "observe"],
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
