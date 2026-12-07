"""Follow workspace load across an existing session, live shell, and child receipts."""

from __future__ import annotations

import json
import pathlib
import shlex
import sys
import typing as t

if t.TYPE_CHECKING:
    import subprocess

    from tests.fire.conftest import WorkspaceRun


def _start(workspace: WorkspaceRun) -> str:
    workspace.tmux("new-session", "-d", "-s", "existing", "-n", "original")
    (pane,) = workspace.panes("existing:original")
    return pane


def _context(workspace: WorkspaceRun, pane: str) -> dict[str, str]:
    who = workspace.tmux("display-message", "-p", "-t", pane, "#{pid},#{session_id}")
    pid, session = who.split(",")
    return {
        "TMUX": f"{workspace.endpoint},{pid},{session.removeprefix('$')}",
        "TMUX_PANE": pane,
    }


def _load_inside(
    workspace: WorkspaceRun,
    pane: str,
    *sources: pathlib.Path,
    flags: tuple[str, ...] = ("-a", "-y"),
    stdin: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return workspace.cli(
        "load",
        "--no-progress",
        "-f",
        str(workspace.config),
        *flags,
        *(str(source) for source in sources),
        stdin=stdin,
        variables=_context(workspace, pane),
    )


def _config(
    session: str = "added", window: str = "new-job", **window_settings: object
) -> dict[str, object]:
    return {
        "session_name": session,
        "windows": [{"window_name": window, "panes": [None], **window_settings}],
    }


def _file_line(workspace: WorkspaceRun, path: pathlib.Path) -> str:
    return workspace.read_result(path, ending="\n").removesuffix("\n")


def test_native_shell_appends_two_jobs_with_distinct_cwds_and_values(
    workspace: WorkspaceRun,
) -> None:
    """Run tmuxp from a live pane and verify two independently initialized children."""
    original = _start(workspace)
    original_state = workspace.panes(
        "existing:original", "#{pane_id}:#{pane_pid}:#{pane_dead}"
    )
    workspace.tmux("new-session", "-d", "-s", "peer", "-n", "untouched")
    peer = workspace.panes("peer:untouched")
    jobs = []
    for role in ("worker", "watcher"):
        cwd = workspace.directory / f"{role} cwd"
        cwd.mkdir()
        receipt = cwd / "context.json"
        program = (
            "import json, os, pathlib, sys\n"
            "path = pathlib.Path(sys.argv[1])\n"
            "pending = path.with_suffix('.pending')\n"
            "pending.write_text(json.dumps([os.getcwd(), os.environ['FIRE_ROLE'], "
            "os.environ['TMUX_PANE']]))\n"
            "pending.replace(path)\n"
        )
        jobs.append(
            {
                "start_directory": str(cwd),
                "environment": {"FIRE_ROLE": role},
                "shell_command": shlex.join(
                    [sys.executable, "-I", "-c", program, str(receipt)]
                ),
            }
        )
    source = workspace.write(
        "append.json", _config(layout="even-horizontal", panes=jobs)
    )
    status = workspace.directory / "borrowed-status"
    launch = shlex.join(
        [
            sys.executable,
            "-c",
            "from tmuxp.cli import cli; cli()",
            "load",
            "-S",
            str(workspace.endpoint),
            "-a",
            "-y",
            "--no-progress",
            str(source),
        ]
    )
    workspace.send_line(
        original, f"{launch}; printf '%s\\n' \"$?\" > {shlex.quote(str(status))}"
    )
    workspace.observe(
        "tmuxp invoked from real borrowed shell", _file_line(workspace, status), "0"
    )
    (worker, watcher) = workspace.panes("existing:new-job")
    for role, pane in (("worker", worker), ("watcher", watcher)):
        cwd = workspace.directory / f"{role} cwd"
        workspace.observe(
            f"actual {role} cwd, env, and pane",
            json.loads(workspace.read_result(cwd / "context.json")),
            [str(cwd), role, pane],
        )
    workspace.observe(
        "borrowed shell stayed alive",
        workspace.panes("existing:original", "#{pane_id}:#{pane_pid}:#{pane_dead}"),
        original_state,
    )
    workspace.observe(
        "peer session kept its pane", workspace.panes("peer:untouched"), peer
    )


def test_append_same_name_still_builds_in_existing_session(
    workspace: WorkspaceRun,
) -> None:
    """Append when the declared workspace name equals the borrowed session's name."""
    original = _start(workspace)
    source = workspace.write("same.json", _config(session="existing"))
    result = _load_inside(workspace, original, source)
    workspace.observe("same-name append status", result.returncode, 0)
    workspace.observe(
        "window was added to original",
        workspace.windows("existing"),
        ["original", "new-job"],
    )
    workspace.observe(
        "original process pane still selected by ID",
        workspace.panes("existing:original"),
        [original],
    )


def test_append_multiple_sources_detaches_earlier_file_and_appends_last(
    workspace: WorkspaceRun,
) -> None:
    """Create the earlier workspace independently and append only the final file."""
    original = _start(workspace)
    first = workspace.write("first.json", _config("offline", "standalone"))
    last = workspace.write("last.json", _config("unused", "appended"))
    result = _load_inside(workspace, original, first, last)
    workspace.observe("multiple inside load status", result.returncode, 0)
    workspace.observe(
        "standalone and borrowed sessions",
        workspace.sessions(),
        ["existing", "offline"],
    )
    workspace.observe(
        "first file owns standalone window",
        workspace.windows("offline"),
        ["standalone"],
    )
    workspace.observe(
        "last file appends", workspace.windows("existing"), ["original", "appended"]
    )


def test_detached_flag_keeps_combined_append_request_separate(
    workspace: WorkspaceRun,
) -> None:
    """A request carrying both flags opens its own detached target."""
    original = _start(workspace)
    source = workspace.write("separate.json", _config())
    result = _load_inside(workspace, original, source, flags=("-d", "-a", "-y"))
    workspace.observe("combined option load status", result.returncode, 0)
    workspace.observe(
        "detached target exists independently",
        workspace.sessions(),
        ["added", "existing"],
    )
    workspace.observe(
        "borrowed workspace still has one window",
        workspace.windows("existing"),
        ["original"],
    )


def test_inside_prompt_can_append_without_append_flag(workspace: WorkspaceRun) -> None:
    """Choose the interactive append route and preserve the current pane."""
    original = _start(workspace)
    source = workspace.write("choice.json", _config())
    result = _load_inside(workspace, original, source, flags=(), stdin=b"a\n")
    workspace.observe("interactive append succeeded", result.returncode, 0)
    workspace.observe(
        "interactive path kept a single session", workspace.sessions(), ["existing"]
    )
    workspace.observe(
        "chosen append built expected window",
        workspace.windows("existing"),
        ["original", "new-job"],
    )


def test_inside_prompt_no_switch_loads_detached_workspace(
    workspace: WorkspaceRun,
) -> None:
    """Choose a separate detached load from the existing-session prompt."""
    original = _start(workspace)
    source = workspace.write("choice.json", _config())
    result = _load_inside(workspace, original, source, flags=(), stdin=b"n\n")
    workspace.observe("interactive detached succeeded", result.returncode, 0)
    workspace.observe(
        "separate session was created", workspace.sessions(), ["added", "existing"]
    )
    workspace.observe(
        "new workspace stays detached",
        workspace.tmux("display-message", "-p", "-t", "added", "#{session_attached}"),
        "0",
    )


def test_append_sets_session_environment_and_preserves_live_process_value(
    workspace: WorkspaceRun,
) -> None:
    """Change the native session table while the original shell keeps its value."""
    workspace.env["FIRE_QUEUE"] = "initial"
    original = _start(workspace)
    source = workspace.write(
        "env.json", _config() | {"environment": {"FIRE_QUEUE": "new"}}
    )
    result = _load_inside(workspace, original, source)
    workspace.observe("append environment status", result.returncode, 0)
    workspace.send_line(original, 'printf "%s\\n" "$FIRE_QUEUE" > native-original')
    workspace.observe(
        "updated native session environment",
        workspace.tmux("show-environment", "-t", "existing", "FIRE_QUEUE"),
        "FIRE_QUEUE=new",
    )
    workspace.observe(
        "live pane keeps its original value",
        _file_line(workspace, workspace.directory / "native-original"),
        "initial",
    )


def test_append_bootstrap_runs_from_new_workspace_directory(
    workspace: WorkspaceRun,
) -> None:
    """Prepare an artifact in the checkout before the appended job runs."""
    original = _start(workspace)
    script = workspace.write(
        "project/bootstrap", "#!/bin/sh\nprintf '%s\\n' gate-open > bootstrap.ready\n"
    )
    script.chmod(0o700)
    command = "test -s bootstrap.ready && pwd -P > built.cwd"
    source = workspace.write(
        "project/append.json",
        _config(panes=[command])
        | {"start_directory": "./", "before_script": "./bootstrap"},
    )
    result = _load_inside(workspace, original, workspace.short_source_path(source))
    workspace.observe("bootstrap append status", result.returncode, 0)
    workspace.observe(
        "new pane consumed bootstrap in checkout",
        _file_line(workspace, script.parent / "built.cwd"),
        str(script.parent),
    )
    workspace.observe(
        "borrowed original cwd preserved",
        workspace.panes("existing:original", "#{pane_current_path}"),
        [str(workspace.directory)],
    )


def test_append_focus_targets_explicit_new_window(workspace: WorkspaceRun) -> None:
    """Select a focused appended window and pane on the borrowed session."""
    original = _start(workspace)
    source = workspace.write(
        "focus.json", _config(focus=True, panes=[None, {"focus": True}])
    )
    result = _load_inside(workspace, original, source)
    workspace.observe("focus append status", result.returncode, 0)
    workspace.observe(
        "focused appended window",
        workspace.windows("existing", "#{window_active}:#{window_name}"),
        ["0:original", "1:new-job"],
    )
    workspace.observe(
        "focused appended pane",
        workspace.panes("existing:new-job", "#{pane_active}"),
        ["0", "1"],
    )


def test_append_idle_window_leaves_existing_window_active(
    workspace: WorkspaceRun,
) -> None:
    """Keep the user's active window when an appended job requests no focus."""
    original = _start(workspace)
    source = workspace.write("background.json", _config(focus=False))
    result = _load_inside(workspace, original, source)
    workspace.observe("background append status", result.returncode, 0)
    workspace.observe(
        "original window remains active",
        workspace.windows("existing", "#{window_active}:#{window_name}"),
        ["1:original", "0:new-job"],
    )


def test_append_window_index_collision_keeps_existing_process(
    workspace: WorkspaceRun,
) -> None:
    """Reject an occupied native window index while leaving the live pane usable."""
    original = _start(workspace)
    state = workspace.panes("existing:original", "#{pane_id}:#{pane_pid}:#{pane_dead}")
    source = workspace.write("collision.json", _config(window_index=0))
    result = _load_inside(workspace, original, source)
    workspace.observe("occupied index was rejected", result.returncode, 1)
    workspace.observe(
        "only the original window is present",
        workspace.windows("existing"),
        ["original"],
    )
    workspace.observe(
        "borrowed process survived",
        workspace.panes("existing:original", "#{pane_id}:#{pane_pid}:#{pane_dead}"),
        state,
    )
    workspace.send_line(original, "printf '%s\\n' continued > alive")
    workspace.observe(
        "borrowed shell accepted new command",
        _file_line(workspace, workspace.directory / "alive"),
        "continued",
    )
