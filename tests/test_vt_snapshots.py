"""VT and ``syrupy`` PTY acceptance tests for ``tmuxp load`` and ``Spinner``."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
import pathlib
import shlex
import shutil
import sys
import typing as t

import pytest
from libtmux.test.retry import retry_until

from tmuxp.cli._colors import ColorMode
from tmuxp.cli._progress import SYNC_END, Spinner

if t.TYPE_CHECKING:
    from libtmux.server import Server
    from libvt.contrib.pytest import PtyFactory, TerminalFactory
    from syrupy.assertion import SnapshotAssertion

_HAS_VT_SYRUPY = (
    importlib.util.find_spec("libvt") is not None
    and importlib.util.find_spec("syrupy") is not None
)

pytestmark = pytest.mark.skipif(
    not _HAS_VT_SYRUPY,
    reason="requires libvt[pytest,syrupy] on Python >= 3.12",
)

_SPINNER_SCRUB = [(r"[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]", "⠋")]


class _TtyStringIO(io.StringIO):
    """In-memory text stream reporting ``isatty() == True`` for ``Spinner``."""

    def isatty(self) -> bool:
        return True


def _pty_cli_env(
    home_dir: pathlib.Path,
    *,
    extra_pythonpath: pathlib.Path | None = None,
) -> dict[str, str]:
    """Build a clean environment so ``tmuxp load`` uses the PTY's size and TTY."""
    env = dict(os.environ)
    for key in (
        "COLUMNS",
        "FORCE_COLOR",
        "LINES",
        "NO_COLOR",
        "ROWS",
        "TMUX",
        "TMUX_PANE",
        "TMUXP_DEFAULT_COLUMNS",
        "TMUXP_DEFAULT_ROWS",
        "TMUXP_DETECT_TERMINAL_SIZE",
        "TMUXP_PROGRESS",
        "TMUXP_PROGRESS_FORMAT",
        "TMUXP_PROGRESS_LINES",
    ):
        env.pop(key, None)
    env["HOME"] = str(home_dir)
    env["TERM"] = "xterm-256color"
    if extra_pythonpath is not None:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{extra_pythonpath}{os.pathsep}{existing}"
            if existing
            else str(extra_pythonpath)
        )
    return env


def _write_python_hook_command(path: pathlib.Path, body: str) -> str:
    """Write a Python hook script and return a shell-quoted ``before_script`` cmd."""
    path.write_text(body, encoding="utf-8")
    return f"{shlex.quote(sys.executable)} -u {shlex.quote(str(path))}"


def test_cli_spinner_panel_and_success_vt_snapshots(
    monkeypatch: pytest.MonkeyPatch,
    vt_factory: TerminalFactory,
    vt_snapshot: SnapshotAssertion,
) -> None:
    """``Spinner`` ``?2026`` frames and ``CURSOR_UP_1`` cleanup render cleanly."""
    from libvt.testing import vt_screen

    monkeypatch.setattr(
        shutil,
        "get_terminal_size",
        lambda fallback=(80, 24): os.terminal_size((64, 6)),
    )

    stream = _TtyStringIO()

    spinner = Spinner(
        message="Loading workspace...",
        color_mode=ColorMode.ALWAYS,
        stream=stream,
        interval=0.25,
        output_lines=3,
        workspace_path="~/.tmuxp/demo.yaml",
        progress_format="default",
    )
    spinner.add_output_line("hook: checking dependencies")
    spinner.add_output_line("hook: migrations up to date")
    spinner.on_build_event(
        {
            "event": "session_created",
            "name": "demo",
            "window_total": 2,
            "session_pane_total": 3,
        }
    )
    spinner.on_build_event({"event": "window_started", "name": "api", "pane_total": 2})
    spinner.on_build_event({"event": "window_done"})
    spinner.on_build_event(
        {"event": "window_started", "name": "worker", "pane_total": 1}
    )

    with spinner:
        retry_until(lambda: SYNC_END in stream.getvalue(), seconds=3.0)
        mid_bytes = stream.getvalue().encode("utf-8")

    term_mid = vt_factory(rows=6, cols=64)
    term_mid.feed(b"\x1b[20h" + mid_bytes)
    assert vt_screen(term_mid, scrubbers=_SPINNER_SCRUB) == vt_snapshot(
        name="spinner_mid_build"
    )

    spinner.on_build_event({"event": "window_done"})
    spinner.success()

    term_done = vt_factory(rows=6, cols=64)
    term_done.feed(b"\x1b[20h" + stream.getvalue().encode("utf-8"))
    assert vt_screen(term_done, scrubbers=_SPINNER_SCRUB) == vt_snapshot(
        name="spinner_after_success"
    )
    assert vt_screen(
        term_done,
        diff=term_mid,
        scrubbers=_SPINNER_SCRUB,
    ) == vt_snapshot(name="spinner_cleanup_delta")


@pytest.mark.parametrize(
    ("cols", "width_label"),
    [
        (76, "normal"),
        (48, "narrow"),
    ],
)
def test_cli_load_success_with_hook_output_pty(
    server: Server,
    tmp_path: pathlib.Path,
    vt_pty: PtyFactory,
    vt_snapshot: SnapshotAssertion,
    cols: int,
    width_label: str,
) -> None:
    """``tmuxp load`` streams hook progress, erases panel rows, and builds panes."""
    from libvt.testing import vt_screen

    assert server.socket_name is not None
    session_name = f"ok-{cols}"
    fake_home = tmp_path / f"home_{width_label}"
    proj_dir = fake_home / "project"
    cfg_dir = fake_home / ".tmuxp"
    plugin_dir = tmp_path / f"plugins_ok_{width_label}"
    proj_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)
    plugin_dir.mkdir(parents=True)

    gate_file = tmp_path / f"release_{width_label}.gate"
    (plugin_dir / "hold_worker.py").write_text(
        "import pathlib, time\n"
        "from tmuxp.plugin import TmuxpPlugin\n\n"
        "class HoldWorkerPlugin(TmuxpPlugin):\n"
        "    def __init__(self) -> None:\n"
        "        super().__init__(plugin_name='hold-worker')\n\n"
        "    def on_window_create(self, window: object) -> None:\n"
        "        if getattr(window, 'window_name', None) != 'worker':\n"
        "            return\n"
        f"        gate = pathlib.Path({str(gate_file)!r})\n"
        "        deadline = time.monotonic() + 8.0\n"
        "        while not gate.exists() and time.monotonic() < deadline:\n"
        "            time.sleep(0.02)\n",
        encoding="utf-8",
    )

    hook_cmd = _write_python_hook_command(
        tmp_path / f"before_hook_{width_label}.py",
        (
            "import os, sys\n"
            "os.close(2)\n"
            "sys.stdout.write('hook: checking dependencies\\n')\n"
            "sys.stdout.write('hook: migrations ready\\n')\n"
            "sys.stdout.flush()\n"
        ),
    )

    ws_file = cfg_dir / "app.yaml"
    ws_file.write_text(
        f"session_name: {json.dumps(session_name)}\n"
        f"start_directory: {json.dumps(str(proj_dir))}\n"
        f"before_script: {json.dumps(hook_cmd)}\n"
        "plugins:\n"
        "  - hold_worker.HoldWorkerPlugin\n"
        "environment:\n"
        "  APP_ENV: staging\n"
        "windows:\n"
        "  - window_name: api\n"
        "    layout: even-horizontal\n"
        "    panes:\n"
        "      - shell_command: []\n"
        "      - shell_command: []\n"
        "  - window_name: worker\n"
        "    panes:\n"
        "      - shell_command: []\n",
        encoding="utf-8",
    )

    argv = [
        sys.executable,
        "-u",
        "-c",
        "from tmuxp.cli import cli; cli()",
        "--color",
        "always",
        "load",
        "-d",
        "-L",
        server.socket_name,
        str(ws_file),
    ]
    env = _pty_cli_env(fake_home, extra_pythonpath=plugin_dir)

    async def _exercise() -> None:
        async with vt_pty(argv, rows=10, cols=cols, env=env, tty_mode="cooked") as pty:
            mid_snap = await pty.wait_for(
                lambda snap: "migrations ready" in snap.text and "2/2 wi" in snap.text,
                timeout=8.0,
            )
            assert mid_snap.cursor is not None
            assert mid_snap.cursor.visible is False
            assert vt_screen(mid_snap, scrubbers=_SPINNER_SCRUB) == vt_snapshot(
                name=f"load_mid_{width_label}"
            )

            gate_file.write_text("go", encoding="utf-8")
            done_snap = await pty.wait_for(lambda _: pty.eof, timeout=10.0)
            rc = await pty.process.wait()
            assert rc == 0
            assert "migrations ready" not in done_snap.text
            assert "checking dependencies" not in done_snap.text
            assert "Loaded" in done_snap.text
            assert "Session created in detached state." in done_snap.text
            assert done_snap.cursor is not None
            assert done_snap.cursor.visible is True
            assert pty.terminal.synchronized is False
            assert vt_screen(done_snap, scrubbers=_SPINNER_SCRUB) == vt_snapshot(
                name=f"load_done_{width_label}"
            )

    asyncio.run(_exercise())

    built = server.sessions.get(session_name=session_name)
    assert built is not None
    assert len(built.windows) == 2
    assert sum(len(w.panes) for w in built.windows) == 3
    assert built.show_environment().get("APP_ENV") == "staging"
    first_pane = built.windows[0].panes[0]
    retry_until(lambda: first_pane.pane_current_path == str(proj_dir))


@pytest.mark.parametrize(
    ("cols", "width_label"),
    [
        (76, "normal"),
        (48, "narrow"),
    ],
)
def test_cli_load_failure_recovery_prompt_pty(
    server: Server,
    tmp_path: pathlib.Path,
    vt_pty: PtyFactory,
    vt_snapshot: SnapshotAssertion,
    cols: int,
    width_label: str,
) -> None:
    """Failed ``tmuxp load`` stops spinner, prompts cleanly, and kills on ``k``."""
    from libvt.testing import vt_screen

    assert server.socket_name is not None
    session_name = f"load-err-{width_label}"
    fake_home = tmp_path / f"home_err_{width_label}"
    cfg_dir = fake_home / ".tmuxp"
    plugin_dir = tmp_path / f"plugins_{width_label}"
    cfg_dir.mkdir(parents=True)
    plugin_dir.mkdir(parents=True)

    err_gate_file = tmp_path / f"trigger_err_{width_label}.gate"
    (plugin_dir / "fail_guard.py").write_text(
        "import pathlib, time\n"
        "from tmuxp.exc import TmuxpPluginException\n"
        "from tmuxp.plugin import TmuxpPlugin\n\n"
        "class FailGuardPlugin(TmuxpPlugin):\n"
        "    def __init__(self) -> None:\n"
        "        super().__init__(plugin_name='fail-guard')\n\n"
        "    def after_window_finished(self, window: object) -> None:\n"
        f"        gate = pathlib.Path({str(err_gate_file)!r})\n"
        "        deadline = time.monotonic() + 8.0\n"
        "        while not gate.exists() and time.monotonic() < deadline:\n"
        "            time.sleep(0.02)\n"
        "        raise TmuxpPluginException('Database port 5432 unreachable')\n",
        encoding="utf-8",
    )

    hook_cmd = _write_python_hook_command(
        tmp_path / f"pre_err_hook_{width_label}.py",
        (
            "import os, sys\n"
            "os.close(2)\n"
            "sys.stdout.write('hook: probing database :5432\\n')\n"
            "sys.stdout.flush()\n"
        ),
    )

    ws_file = cfg_dir / "broken.yaml"
    ws_file.write_text(
        f"session_name: {json.dumps(session_name)}\n"
        f"before_script: {json.dumps(hook_cmd)}\n"
        "plugins:\n"
        "  - fail_guard.FailGuardPlugin\n"
        "windows:\n"
        "  - window_name: api\n"
        "    panes:\n"
        "      - shell_command: []\n",
        encoding="utf-8",
    )

    argv = [
        sys.executable,
        "-u",
        "-c",
        "from tmuxp.cli import cli; cli()",
        "--color",
        "always",
        "load",
        "-d",
        "-L",
        server.socket_name,
        str(ws_file),
    ]
    env = _pty_cli_env(fake_home, extra_pythonpath=plugin_dir)

    async def _exercise() -> None:
        async with vt_pty(argv, rows=10, cols=cols, env=env, tty_mode="cooked") as pty:
            await pty.wait_for(
                lambda snap: "probing database" in snap.text,
                timeout=8.0,
            )
            err_gate_file.write_text("fail", encoding="utf-8")

            prompt_snap = await pty.wait_for(
                lambda snap: "[k]:" in snap.text,
                timeout=8.0,
            )
            assert server.has_session(session_name) is True
            assert "probing database" not in prompt_snap.text
            assert prompt_snap.cursor is not None
            assert prompt_snap.cursor.visible is True

            # Hold past two 0.1s spinner intervals to verify no background repaint.
            await asyncio.sleep(0.2)
            assert pty.terminal.frame.lines == prompt_snap.lines
            assert vt_screen(prompt_snap, scrubbers=_SPINNER_SCRUB) == vt_snapshot(
                name=f"load_error_prompt_{width_label}"
            )

            await pty.send(b"k\r")
            final_snap = await pty.wait_for(lambda _: pty.eof, timeout=8.0)
            rc = await pty.process.wait()
            assert rc == 0
            assert "Session killed." in final_snap.text
            assert "Loaded" not in final_snap.text
            assert "detached state" not in final_snap.text
            assert final_snap.cursor is not None
            assert final_snap.cursor.visible is True
            assert pty.terminal.synchronized is False
            assert vt_screen(final_snap, scrubbers=_SPINNER_SCRUB) == vt_snapshot(
                name=f"load_error_killed_{width_label}"
            )

    asyncio.run(_exercise())
    assert server.has_session(session_name) is False


def test_cli_load_multipane_workspace_window_vt_snapshots(
    server: Server,
    tmp_path: pathlib.Path,
    vt_pty: PtyFactory,
    vt_snapshot: SnapshotAssertion,
) -> None:
    """``tmuxp load`` builds a multi-pane window captured via ``Window.capture_vt``."""
    from libtmux.vt import assert_window_screen_box
    from libvt.testing import serialize_vt_snapshot, vt_screen

    assert server.socket_name is not None
    session_name = "dash-vt"
    fake_home = tmp_path / "home_dash"
    cfg_dir = fake_home / ".tmuxp"
    cfg_dir.mkdir(parents=True)

    render_gate = tmp_path / "render_panes.gate"

    def _pane_shell(script_name: str, title: str, body: str) -> str:
        script_path = tmp_path / script_name
        script_path.write_text(
            "import pathlib, sys, time\n"
            f"gate = pathlib.Path({str(render_gate)!r})\n"
            "deadline = time.monotonic() + 8.0\n"
            "while not gate.exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n"
            f"sys.stdout.write({title!r} + '\\x1b[2J\\x1b[H' + {body!r})\n"
            "sys.stdout.flush()\n"
            "sys.stdin.read(1)\n",
            encoding="utf-8",
        )
        return f"{shlex.quote(sys.executable)} -u {shlex.quote(str(script_path))}"

    api_shell = _pane_shell(
        "pane_api.py",
        "\x1b]2;api\x07",
        "\x1b[1;32m200 OK\x1b[0m /health\r\n\x1b[36m日本\x1b[0m rps=42\r\nuptime=99.9%",
    )
    db_shell = _pane_shell(
        "pane_db.py",
        "\x1b]2;db\x07",
        "\x1b[33mpg:primary\x1b[0m\r\nconns=12",
    )
    worker_shell = _pane_shell(
        "pane_worker.py",
        "\x1b]2;worker\x07",
        "\x1b[1;35mqueue:idle\x1b[0m\r\njobs=0",
    )

    ws_file = cfg_dir / "dashboard.yaml"
    ws_file.write_text(
        f"session_name: {json.dumps(session_name)}\n"
        "global_options:\n"
        "  pane-base-index: 0\n"
        "windows:\n"
        "  - window_name: dashboard\n"
        "    layout: main-vertical\n"
        "    options:\n"
        "      main-pane-width: '17'\n"
        "      pane-border-status: top\n"
        "      pane-border-format: ' #{pane_index}:#{pane_title} '\n"
        "      pane-border-style: fg=blue\n"
        "      pane-active-border-style: fg=green\n"
        "    panes:\n"
        f"      - shell: {json.dumps(api_shell)}\n"
        "        shell_command: []\n"
        f"      - shell: {json.dumps(db_shell)}\n"
        "        shell_command: []\n"
        f"      - shell: {json.dumps(worker_shell)}\n"
        "        shell_command: []\n"
        "        focus: true\n",
        encoding="utf-8",
    )

    argv = [
        sys.executable,
        "-u",
        "-c",
        "from tmuxp.cli import cli; cli()",
        "--color",
        "always",
        "load",
        "-d",
        "-L",
        server.socket_name,
        str(ws_file),
    ]
    env = _pty_cli_env(fake_home)

    async def _load_detached() -> None:
        async with vt_pty(argv, rows=8, cols=35, env=env, tty_mode="cooked") as pty:
            await pty.wait_for(lambda _: pty.eof, timeout=10.0)
            rc = await pty.process.wait()
            assert rc == 0

    asyncio.run(_load_detached())

    built = server.sessions.get(session_name=session_name)
    assert built is not None
    dashboard = built.windows.get(window_name="dashboard")
    assert dashboard is not None
    assert len(dashboard.panes) == 3

    render_gate.write_text("render", encoding="utf-8")

    def _all_panes_ready() -> bool:
        txt = dashboard.capture_vt().snapshot.text
        return (
            "0:api" in txt
            and "1:db" in txt
            and "2:worker" in txt
            and "uptime=99.9%" in txt
            and "conns=12" in txt
            and "jobs=0" in txt
        )

    retry_until(_all_panes_ready, seconds=5.0)

    win_res = dashboard.capture_vt()
    assert win_res.zoomed is False
    assert win_res.layout_stable is True
    assert len(win_res.panes) == 3
    assert vt_screen(win_res.snapshot) == vt_snapshot(name="workspace_dashboard_split")

    async def _verify_live_observer() -> None:
        async with built.observe_vt(history_lines=0) as obs:
            live_snap = await obs.snapshot_window(dashboard)
            assert serialize_vt_snapshot(live_snap) == serialize_vt_snapshot(
                win_res.snapshot
            )

    asyncio.run(_verify_live_observer())

    dashboard.cmd("resize-pane", "-Z")
    zoom_res = dashboard.capture_vt()
    assert zoom_res.zoomed is True
    assert vt_screen(zoom_res.snapshot) == vt_snapshot(
        name="workspace_dashboard_zoomed"
    )
    assert vt_screen(zoom_res.snapshot, diff=win_res.snapshot) == vt_snapshot(
        name="workspace_dashboard_zoom_delta"
    )
    dashboard.cmd("resize-pane", "-Z")

    assert_window_screen_box(
        dashboard,
        """
        ┌───────────────────────────────────┐
        │── 0:api ────────┬── 1:db ─────────│
        │200 OK /health   │pg:primary       │
        │日本 rps=42      │conns=12         │
        │uptime=99.9%     │                 │
        │                 ├── 2:worker ─────│
        │                 │queue:idle       │
        │                 │jobs=0           │
        │                 │                 │
        └───────────────────────────────────┘
        """,
        cursor=(6, 24),
    )

    for pane in dashboard.panes:
        pane.send_vt_input("enter")
