"""Reject broken workspace inputs while keeping unrelated sessions usable."""

from __future__ import annotations

import pathlib
import shlex
import typing as t

import pytest

if t.TYPE_CHECKING:
    import subprocess

    from tests.fire.conftest import WorkspaceRun


_PANES = "#{session_id}:#{pane_id}:#{pane_pid}:#{pane_dead}"


def _guard(workspace: WorkspaceRun) -> list[str]:
    workspace.tmux("new-session", "-d", "-s", "guard", "-n", "preserved")
    return workspace.panes("guard:preserved", _PANES)


def _run_load(
    workspace: WorkspaceRun, *inputs: pathlib.Path | str
) -> subprocess.CompletedProcess[bytes]:
    return workspace.cli(
        "load",
        "-d",
        "-y",
        "--no-progress",
        "-f",
        str(workspace.config),
        *(str(arg) for arg in inputs),
    )


@pytest.mark.parametrize(
    ("filename", "contents", "diagnostic", "status"),
    [
        pytest.param(
            "missing.json", None, b"file not found", 1, id="missing-explicit-file"
        ),
        pytest.param(
            "project", None, b"No tmuxp files found in directory", 1, id="empty-project"
        ),
        pytest.param(
            "malformed.json",
            '{"session_name":',
            b"JSONDecodeError",
            1,
            id="invalid-json",
        ),
        pytest.param(
            "malformed.yaml",
            "session_name: fire\nwindows: [",
            b"expected the node content",
            1,
            id="invalid-yaml",
        ),
        pytest.param(
            "workspace.toml",
            'session_name = "fire"',
            b".toml not supported",
            1,
            id="unsupported-config-extension",
        ),
        pytest.param(
            "empty.yml",
            "# intentionally empty\n",
            b"empty.yml",
            1,
            id="comment-only-workspace",
        ),
        pytest.param(
            "builder.yml",
            "session_name: fire\nworkspace_builder: absent-fire-builder\nwindows: []\n",
            b"could not be found",
            1,
            id="unknown-workspace-builder",
        ),
        pytest.param(
            "invalid-readiness.yml",
            "session_name: fire\n"
            "workspace_builder_options: {pane_readiness: never-ever}\n"
            "windows: []\n",
            b"Invalid workspace_builder_options",
            1,
            id="invalid-builder-readiness",
        ),
    ],
)
def test_rejected_source_preserves_owned_session(
    workspace: WorkspaceRun,
    filename: str,
    contents: str | None,
    diagnostic: bytes,
    status: int,
) -> None:
    """Observe the rejection or warning and the existing session's identity."""
    guard = _guard(workspace)
    source = workspace.directory / filename
    if contents is not None:
        workspace.write(filename, contents)
    elif filename == "project":
        source.mkdir()
    result = _run_load(workspace, source)
    workspace.observe("existing session set", workspace.sessions(), ["guard"])
    workspace.observe("original live pane", workspace.panes("guard", _PANES), guard)
    workspace.observe("load status", result.returncode, status)
    workspace.observe(
        f"reported {diagnostic.decode('ascii')}",
        diagnostic in result.stdout + result.stderr,
        True,
    )


def test_missing_config_name_uses_owned_config_directory(
    workspace: WorkspaceRun,
) -> None:
    """Resolve a bare selector in the configured workspace directory only."""
    guard = _guard(workspace)
    workspace.write("unknown.json", {"session_name": "outside-config-directory"})
    result = _run_load(workspace, "unknown")
    workspace.observe("missing selector status", result.returncode, 1)
    workspace.observe(
        "configured search location",
        str(workspace.config_dir).encode() in result.stderr,
        True,
    )
    workspace.observe("original session", workspace.sessions(), ["guard"])
    workspace.observe("original live pane", workspace.panes("guard", _PANES), guard)


def _job(receipt: pathlib.Path) -> dict[str, object]:
    return {
        "session_name": "job",
        "windows": [
            {
                "window_name": "run",
                "panes": [f"printf '%s\\n' ran > {shlex.quote(str(receipt))}"],
            },
        ],
    }


def test_missing_bootstrap_rolls_back_new_session(workspace: WorkspaceRun) -> None:
    """Leave an existing session intact when a new workspace cannot start bootstrap."""
    original = _guard(workspace)
    receipt = workspace.directory / "should-not-run"
    missing = shlex.quote(str(workspace.directory / "absent"))
    source = workspace.write(
        "missing-bootstrap.json", _job(receipt) | {"before_script": missing}
    )
    result = _run_load(workspace, source)
    workspace.observe("failed bootstrap returncode", result.returncode, 1)
    workspace.observe(
        "missing bootstrap diagnostic", b"before_script file" in result.stderr, True
    )
    workspace.observe("failed session removed", workspace.sessions(), ["guard"])
    workspace.observe("original live pane", workspace.panes("guard", _PANES), original)
    workspace.observe("workspace command file absent", receipt.exists(), False)


def test_failing_bootstrap_rolls_back_and_same_target_loads_again(
    workspace: WorkspaceRun,
) -> None:
    """Follow a real bootstrap exit through rollback, retry, and peer input delivery."""
    original = _guard(workspace)
    started = workspace.directory / "bootstrap-started"
    body = workspace.directory / "job-ran"
    peer = workspace.directory / "guard-ran"
    script = workspace.write(
        "bootstrap",
        "#!/bin/sh\n"
        f"printf '%s\\n' entered > {shlex.quote(str(started))}\n"
        "printf '%s\\n' dependency-unavailable >&2\n"
        "exit 7\n",
    )
    script.chmod(0o700)
    broken = workspace.write(
        "broken.json", _job(body) | {"before_script": shlex.quote(str(script))}
    )
    failed = _run_load(workspace, broken)
    workspace.observe(
        "actual bootstrap startup receipt", started.read_text(), "entered\n"
    )
    workspace.observe("load failed", failed.returncode, 1)
    workspace.observe(
        "bootstrap failure names its own exit status",
        b"before_script failed with returncode 7" in failed.stderr,
        True,
    )
    workspace.observe(
        "bootstrap retained stderr", b"dependency-unavailable" in failed.stderr, True
    )
    workspace.observe(
        "rollback removed only the job session", workspace.sessions(), ["guard"]
    )
    workspace.observe("no failed workspace command receipt", body.exists(), False)
    workspace.load(workspace.write("working.json", _job(body)))
    workspace.observe(
        "retry started a new job session", workspace.sessions(), ["guard", "job"]
    )
    workspace.observe(
        "successful retry command evidence",
        workspace.read_result(body, ending="\n"),
        "ran\n",
    )
    workspace.observe("original live pane", workspace.panes("guard", _PANES), original)
    (guard_pane,) = workspace.panes("guard:preserved")
    workspace.tmux(
        "send-keys",
        "-l",
        "-t",
        guard_pane,
        f"printf '%s\\n' peer > {shlex.quote(str(peer))}",
    )
    workspace.tmux("send-keys", "-t", guard_pane, "Enter")
    workspace.observe(
        "original peer accepted new input",
        workspace.read_result(peer, ending="\n"),
        "peer\n",
    )


def test_multi_load_preserves_first_success_when_later_input_missing(
    workspace: WorkspaceRun,
) -> None:
    """Keep the already-loaded earlier workspace when a later selector fails."""
    original = _guard(workspace)
    receipt = workspace.directory / "first-ran"
    valid = workspace.write("first.json", _job(receipt))
    result = _run_load(workspace, valid, workspace.directory / "no-second.json")
    workspace.observe("second input failed", result.returncode, 1)
    workspace.observe(
        "earlier and peer sessions", workspace.sessions(), ["guard", "job"]
    )
    workspace.observe(
        "earlier pane ran", workspace.read_result(receipt, ending="\n"), "ran\n"
    )
    workspace.observe("original live pane", workspace.panes("guard", _PANES), original)


def test_freeze_missing_target_cannot_replace_prior_artifact(
    workspace: WorkspaceRun,
) -> None:
    """Keep the existing artifact and live pane when a requested target is missing."""
    guard = _guard(workspace)
    output = workspace.write("saved.json", "earlier valid artifact")
    result = workspace.cli("freeze", "absent", "-y", "--force", "-o", str(output))
    workspace.observe(
        "freeze target diagnostic", b"Session not found" in result.stdout, True
    )
    workspace.observe(
        "earlier artifact kept", output.read_text(), "earlier valid artifact"
    )
    workspace.observe("original live pane", workspace.panes("guard", _PANES), guard)
