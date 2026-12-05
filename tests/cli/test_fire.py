"""FIRE test for workspace placement, pane input, output, and command exit."""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import subprocess
import sys
import typing as t

import pytest
from libtmux.test.retry import retry_until

if t.TYPE_CHECKING:
    from libtmux import Server

WORKER = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "fire_worker.py"
COMMAND_TIMEOUT = 10


def _assert_command_exit(job: str, status: int | None, expected: int) -> None:
    """Check the receipt emitted by the pane's shell."""
    assert status is not None, f"command_exit[{job}] indeterminate (no shell receipt)"
    assert status == expected, f"command_exit[{job}] expected {expected}, got {status}"


@pytest.mark.usefixtures("tmuxp_configdir_default")
def test_fire_detached_workspace(
    server: Server, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Load a live workspace whose panes can look alike while commands differ."""
    socket_name = server.socket_name
    assert socket_name is not None
    tmux = shutil.which("tmux")
    assert tmux is not None
    for variable in (
        "TMUX",
        "TMUX_PANE",
        "TMUX_TMPDIR",
        "LIBTMUX_SOCKET",
        "LIBTMUX_SOCKET_NAME",
        "LIBTMUX_SOCKET_PATH",
        "ENV",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("TMUXP_DETECT_TERMINAL_SIZE", "0")
    monkeypatch.chdir(tmp_path)

    def native(*args: str) -> bytes:
        return subprocess.run(
            [tmux, "-L", socket_name, *args],
            check=True,
            capture_output=True,
            timeout=COMMAND_TIMEOUT,
        ).stdout

    tmux_config = tmp_path / "tmux.conf"
    tmux_config.write_text(
        "set -g default-shell /bin/sh\nset -g default-size 80x23\nset -g status off\n",
        encoding="utf-8",
    )
    jobs = {"A": 0, "B": 7}
    directories = {job: tmp_path / f"job {job}" for job in jobs}
    workspace_panes = []
    for job, cwd in directories.items():
        cwd.mkdir()
        command = shlex.join([sys.executable, str(WORKER), job, str(jobs[job])])
        # Publish the shell status atomically so the observer never reads an empty file.
        workspace_panes.append(
            {
                "start_directory": str(cwd),
                "shell_command": [
                    command
                    + """; printf '%s\\n' "$?" > exit.pending && mv exit.pending exit"""
                ],
            }
        )
    workspace = tmp_path / "workspace.json"
    workspace.write_text(
        json.dumps(
            {
                "session_name": "fire",
                "windows": [
                    {
                        "window_name": "jobs",
                        "layout": "even-vertical",
                        "panes": workspace_panes,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Relative UNIX socket paths also work when pytest's temporary path is long.
    with socket.socket(socket.AF_UNIX) as listener, contextlib.ExitStack() as stack:
        listener.bind("worker.sock")
        listener.listen(len(jobs))
        listener.settimeout(COMMAND_TIMEOUT)
        loaded = subprocess.run(
            [
                sys.executable,
                "-c",
                "from tmuxp.cli import cli; cli()",
                "load",
                "-d",
                "-y",
                "--no-progress",
                "-L",
                socket_name,
                "-f",
                str(tmux_config),
                str(workspace),
            ],
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT,
            check=False,
        )
        assert loaded.returncode == 0, (loaded.stdout, loaded.stderr)
        assert native(
            "list-windows", "-a", "-F", "#{session_name}:#{window_name}"
        ).splitlines() == [b"fire:jobs"]
        topology = os.fsdecode(
            native(
                "list-panes",
                "-t",
                "fire:jobs",
                "-F",
                "#{pane_id}\t#{pane_top}\t#{pane_width}x#{pane_height}\t#{pane_current_path}",
            )
        ).splitlines()
        assert len(topology) == len(jobs), f"workspace_panes got {topology!r}"
        pane_ids: dict[str, str] = {}
        for (job, cwd), row, top in zip(
            directories.items(), topology, ("0", "12"), strict=True
        ):
            pane_id, actual_top, size, actual_cwd = row.split("\t")
            assert (actual_top, size, actual_cwd) == (
                top,
                "80x11",
                str(cwd.resolve()),
            ), f"pane_layout[{job}] got {row!r}"
            pane_ids[job] = pane_id
        shells = {
            job: native("display-message", "-p", "-t", target, "#{pane_pid}").strip()
            for job, target in pane_ids.items()
        }

        connections: dict[str, tuple[socket.socket, t.BinaryIO]] = {}
        for _ in jobs:
            worker = stack.enter_context(listener.accept()[0])
            worker.settimeout(COMMAND_TIMEOUT)
            receipt = stack.enter_context(worker.makefile("rb"))
            job, pane_id, actual_cwd = (
                os.fsdecode(receipt.readline()).rstrip("\n").split("\t")
            )
            assert job in jobs and job not in connections, f"workspace_job got {job!r}"
            assert pane_id == pane_ids[job], f"target_pane[{job}] got {pane_id!r}"
            assert pathlib.Path(actual_cwd) == directories[job].resolve(), (
                f"job_cwd[{job}] got {actual_cwd!r}"
            )
            connections[job] = (worker, receipt)

        captures: dict[str, bytes] = {}

        def capture_done(job: str, target: str) -> bool:
            captures[job] = native("capture-pane", "-p", "-t", target)
            return captures[job].splitlines()[:1] == [b"done"]

        for job, target in pane_ids.items():
            worker, receipt = connections[job]
            status = directories[job] / "exit"
            assert not status.exists(), f"command_exit[{job}] published before release"
            token = f"{job} literal $5"
            native("send-keys", "-t", target, "-l", token)
            native("send-keys", "-t", target, "Enter")
            actual_input = receipt.readline()
            assert actual_input == token.encode() + b"\n", (
                f"delivered_stdin[{job}] got {actual_input!r}"
            )

            transcript = tmp_path / f"{job}.bytes"
            path_for_pipe = (
                shlex.quote(str(transcript)).replace("%", "%%").replace("#", "##")
            )
            native("pipe-pane", "-O", "-t", target, f"exec cat > {path_for_pipe}")
            worker.sendall(b"w")
            expected_output = b"\x1b[H\x1b[2Jprogress " + job.encode() + b"\r\x1b[Kdone"
            assert retry_until(
                lambda path, size: path.is_file() and path.stat().st_size >= size,
                args=(transcript, len(expected_output)),
                seconds=COMMAND_TIMEOUT,
                raises=False,
            ), f"pane_output[{job}] incomplete"
            actual_output = transcript.read_bytes()
            assert actual_output == expected_output, (
                f"pane_output[{job}] got {actual_output!r}"
            )

            assert retry_until(
                capture_done, args=(job, target), seconds=COMMAND_TIMEOUT, raises=False
            ), f"visible_row[{job}] got {captures[job]!r}"

            assert not status.exists(), f"command_exit[{job}] published before release"
            worker.sendall(b"x")
            arrived = retry_until(status.is_file, seconds=COMMAND_TIMEOUT, raises=False)
            actual_status = int(status.read_text(encoding="ascii")) if arrived else None
            _assert_command_exit(job, actual_status, jobs[job])
            live_shell = native(
                "display-message",
                "-p",
                "-t",
                target,
                "#{pane_dead}\t#{pane_pid}",
            )
            assert live_shell.strip() == b"0\t" + shells[job], (
                f"persistent_shell[{job}] got {live_shell!r}"
            )

    assert captures["A"] == captures["B"]
    with pytest.raises(
        AssertionError, match=re.escape("command_exit[B] expected 7, got 0")
    ):
        _assert_command_exit("B", jobs["A"], jobs["B"])
    with pytest.raises(
        AssertionError,
        match=re.escape("command_exit[B] indeterminate (no shell receipt)"),
    ):
        _assert_command_exit("B", None, jobs["B"])
