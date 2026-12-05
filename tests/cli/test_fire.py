"""FIRE evidence for a detached workspace with two controlled jobs."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import pathlib
import platform
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import typing as t

import libtmux
import pytest
from libtmux.test.retry import retry_until

import tmuxp

WORKER = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "fire_worker.py"
JOBS = {"A": (0, 0), "B": (12, 7)}
TIMEOUT = 10

Value = str | int | bool | dict[str, str | int]
Outcome = t.Literal["pass", "fail", "unobservable", "error"]


@dataclasses.dataclass
class Check:
    """One required observation at a named boundary."""

    boundary: str
    expected: Value
    observed: Value | None = None
    detail: str | None = None
    error: bool = False

    @property
    def outcome(self) -> Outcome:
        """Grade the observation independently of the fixture's progress."""
        if self.error:
            return "error"
        if self.observed is None:
            return "unobservable"
        return "pass" if self.observed == self.expected else "fail"


def _expected_output(job: str) -> bytes:
    return b"\x1b[H\x1b[2Jprogress " + job.encode() + b"\r\x1b[Kdone"


def _token(job: str) -> str:
    return f"{job} literal $5"


def _required_checks(directory: pathlib.Path) -> dict[str, Check]:
    checks = {
        "workspace.executable": Check("tmux -V", True),
        "workspace.load_exit": Check("tmuxp load -d", 0),
        "workspace.daemon_version": Check(
            "tmux display-message", "selected tmux version"
        ),
        "workspace.daemon_socket": Check("tmux display-message", "owned server socket"),
        "workspace.window": Check("tmux list-windows", "fire:jobs"),
        "workspace.pane_count": Check("tmux list-panes", 2),
        "workspace.equal_captures": Check("tmux capture-pane before exit", True),
        "workspace.socket_removed": Check("filesystem after tmux kill-server", True),
    }
    for job, (top, status) in JOBS.items():
        cwd = str(directory / f"job {job}")
        checks.update(
            {
                f"{job}.layout": Check(
                    "tmux list-panes", {"top": top, "size": "80x11", "cwd": cwd}
                ),
                f"{job}.pane_id": Check(
                    "worker readiness receipt", "pane from native topology"
                ),
                f"{job}.cwd": Check("worker readiness receipt", cwd),
                f"{job}.input": Check(
                    "worker raw stdin through Enter",
                    (_token(job) + "\r").encode().hex(),
                ),
                f"{job}.output": Check(
                    "tmux pipe-pane closed before exit", _expected_output(job).hex()
                ),
                f"{job}.row": Check("tmux capture-pane before exit", "done"),
                f"{job}.held": Check("shell receipt before exit release", False),
                f"{job}.shell_status": Check('pane shell witness for "$?"', status),
                f"{job}.command_exit": Check("published command receipt", status),
                f"{job}.shell_alive": Check(
                    "tmux display-message after command exit", "original pane shell"
                ),
            }
        )
    return checks


def _read_exit(check: Check, receipt: pathlib.Path) -> None:
    try:
        raw = receipt.read_bytes()
    except FileNotFoundError:
        check.detail = "no shell receipt"
        return

    try:
        status = int(raw) if raw.removesuffix(b"\n").isdigit() else None
    except ValueError:
        status = None
    if status is None or not 0 <= status <= 255:
        check.error = True
        check.detail = f"invalid shell receipt (hex {raw.hex()})"
    else:
        check.observed = status


def _write_evidence(
    path: pathlib.Path, case: str, facts: dict[str, Value], checks: dict[str, Check]
) -> str:
    outcomes = {name: check.outcome for name, check in checks.items()}
    if "fail" in outcomes.values():
        verdict = "nonconformant"
    elif set(outcomes.values()) == {"pass"}:
        verdict = "conformant"
    else:
        verdict = "indeterminate"
    report = {
        "case": "tmuxp.workspace.detached_jobs",
        "revision": 1,
        "variant": case,
        "verdict": verdict,
        "observations": facts,
        "checks": {
            name: dataclasses.asdict(check) | {"outcome": outcomes[name]}
            for name, check in checks.items()
        },
    }
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return verdict


def _run_workspace(
    directory: pathlib.Path,
    runtime: pathlib.Path,
    variant: str,
    facts: dict[str, Value],
    checks: dict[str, Check],
) -> None:
    requested = os.environ.get("LIBTMUX_TEST_TMUX", "").strip()
    facts["tmux_selector"] = requested or "PATH"
    executable = shutil.which(requested or "tmux")
    if executable is None:
        checks["workspace.executable"].error = True
        checks[
            "workspace.executable"
        ].detail = f"cannot execute {requested or 'tmux on PATH'}"
        return

    # Keep the command name for executables provided through a PATH shim.
    tmux = pathlib.Path(executable).absolute()
    facts["tmux_executable"] = str(tmux)
    endpoint = runtime / "tmux.sock"
    control = runtime / "worker.sock"
    facts["socket_path"] = str(endpoint)
    checks["workspace.daemon_socket"].expected = str(endpoint.resolve())
    env = os.environ.copy()
    for name in (
        "TMUX",
        "TMUX_PANE",
        "TMUX_TMPDIR",
        "LIBTMUX_SOCKET",
        "LIBTMUX_SOCKET_NAME",
        "LIBTMUX_SOCKET_PATH",
        "ENV",
    ):
        env.pop(name, None)
    env.update(
        TERM="xterm-256color",
        SHELL="/bin/sh",
        TMUXP_DETECT_TERMINAL_SIZE="0",
    )
    search_path = [str(pathlib.Path(path).absolute()) for path in os.get_exec_path()]
    invocation = tmux
    if requested:
        # Both clients use the same name, including when the selected file is renamed.
        commands = runtime / "bin"
        commands.mkdir()
        invocation = commands / "tmux"
        invocation.symlink_to(tmux)
        search_path.insert(0, str(commands))
    env["PATH"] = os.pathsep.join(search_path)
    facts["tmux_invocation"] = str(invocation)
    facts["terminal_environment"] = {
        key: env[key]
        for key in ("TERM", "LC_ALL", "LC_CTYPE", "LANG", "SHELL")
        if key in env
    }

    def native(*args: str) -> bytes:
        completed = subprocess.run(
            [str(invocation), "-S", str(endpoint), *args],
            capture_output=True,
            check=False,
            timeout=TIMEOUT,
            env=env,
            cwd=directory,
        )
        if completed.returncode:
            facts["tmux_command_error"] = {
                "arguments": shlex.join(args),
                "status": completed.returncode,
                "stderr_hex": completed.stderr.hex(),
            }
            completed.check_returncode()
        return completed.stdout

    executable_check = checks["workspace.executable"]
    try:
        version_response = os.fsdecode(native("-V")).strip()
    except (OSError, subprocess.SubprocessError) as error:
        executable_check.error = True
        executable_check.detail = f"{type(error).__name__}: {error}"
        return
    if not version_response.startswith("tmux "):
        executable_check.error = True
        executable_check.detail = f"expected a tmux version, got {version_response!r}"
        return
    tmux_version = version_response.removeprefix("tmux ")
    executable_check.observed = True
    checks["workspace.daemon_version"].expected = tmux_version
    facts["tmux_client_version"] = tmux_version
    config = directory / "tmux.conf"
    config.write_text(
        "set -g default-shell /bin/sh\nset -g default-size 80x23\nset -g status off\n",
        encoding="utf-8",
    )
    workspace = directory / "workspace.json"
    panes = []
    for job, (_, status) in JOBS.items():
        job_directory = directory / f"job {job}"
        job_directory.mkdir()
        command = shlex.join(
            [sys.executable, "-I", str(WORKER), "job", str(control), job, str(status)]
        )
        recorder = shlex.join(
            [
                sys.executable,
                "-I",
                str(WORKER),
                "record-exit",
                variant if job == "B" else "plain",
            ]
        )
        panes.append(
            {
                "start_directory": str(job_directory),
                "shell_command": [f'{command}; {recorder} "$?"'],
            }
        )
    workspace.write_text(
        json.dumps(
            {
                "session_name": "fire",
                "windows": [
                    {"window_name": "jobs", "layout": "even-vertical", "panes": panes}
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    try:
        with socket.socket(socket.AF_UNIX) as listener, contextlib.ExitStack() as stack:
            listener.bind(str(control))
            listener.listen(len(JOBS))
            listener.settimeout(TIMEOUT)
            loaded = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from tmuxp.cli import cli; cli()",
                    "load",
                    "-d",
                    "-y",
                    "--no-progress",
                    "-S",
                    str(endpoint),
                    "-f",
                    str(config),
                    str(workspace),
                ],
                capture_output=True,
                check=False,
                timeout=TIMEOUT,
                env=env,
                cwd=directory,
            )
            checks["workspace.load_exit"].observed = loaded.returncode
            facts["tmuxp_stdout_hex"] = loaded.stdout.hex()
            facts["tmuxp_stderr_hex"] = loaded.stderr.hex()
            if loaded.returncode:
                return

            daemon = native(
                "display-message", "-p", "#{version}\t#{pid}\t#{socket_path}"
            )
            daemon_version, daemon_pid, actual_socket = (
                os.fsdecode(daemon).strip().split("\t")
            )
            checks["workspace.daemon_version"].observed = daemon_version
            checks["workspace.daemon_socket"].observed = str(
                pathlib.Path(actual_socket).resolve()
            )
            facts["tmux_daemon"] = {
                "version": daemon_version,
                "pid": int(daemon_pid),
                "socket": actual_socket,
            }
            checks["workspace.window"].observed = os.fsdecode(
                native("list-windows", "-a", "-F", "#{session_name}:#{window_name}")
            ).rstrip("\n")
            layout = os.fsdecode(
                native(
                    "list-panes",
                    "-t",
                    "fire:jobs",
                    "-F",
                    "#{pane_id}\t#{pane_pid}\t#{pane_top}\t#{pane_width}x#{pane_height}\t#{pane_current_path}",
                )
            ).splitlines()
            checks["workspace.pane_count"].observed = len(layout)
            if len(layout) != len(JOBS):
                return

            targets: dict[str, str] = {}
            for job, row in zip(JOBS, layout, strict=True):
                target, pid, top, size, cwd = row.split("\t")
                targets[job] = target
                checks[f"{job}.layout"].observed = {
                    "top": int(top),
                    "size": size,
                    "cwd": cwd,
                }
                checks[f"{job}.pane_id"].expected = target
                checks[f"{job}.shell_alive"].expected = f"0\t{pid}"
                facts[f"{job}.native_pane"] = {"id": target, "shell_pid": int(pid)}

            connected: dict[str, tuple[socket.socket, t.BinaryIO]] = {}
            for _ in JOBS:
                worker = stack.enter_context(listener.accept()[0])
                worker.settimeout(TIMEOUT)
                receipt = stack.enter_context(worker.makefile("rb"))
                ready = os.fsdecode(receipt.readline()).rstrip("\n")
                job, pane, actual_cwd = ready.split("\t")
                assert job in JOBS and job not in connected, (
                    f"unexpected worker: {ready!r}"
                )
                checks[f"{job}.pane_id"].observed = pane
                checks[f"{job}.cwd"].observed = actual_cwd
                connected[job] = (worker, receipt)

            _observe_panes(directory, native, targets, connected, facts, checks)
    finally:
        _teardown_server(endpoint, native, checks["workspace.socket_removed"])


def _teardown_server(
    endpoint: pathlib.Path, native: t.Callable[..., bytes], check: Check
) -> None:
    def stopped() -> bool:
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(TIMEOUT)
            try:
                probe.connect(str(endpoint))
            except (ConnectionRefusedError, FileNotFoundError):
                return True
            return False

    try:
        if not stopped():
            native("kill-server")
        disconnected = retry_until(stopped, seconds=TIMEOUT, raises=False)
        if disconnected:
            endpoint.unlink(missing_ok=True)
        check.observed = disconnected and not endpoint.exists()
        if not check.observed:
            check.error = True
            check.detail = "owned tmux socket did not close"
    except (OSError, subprocess.SubprocessError) as error:
        check.error = True
        check.detail = f"{type(error).__name__}: {error}"


def _observe_panes(
    directory: pathlib.Path,
    native: t.Callable[..., bytes],
    targets: dict[str, str],
    connected: dict[str, tuple[socket.socket, t.BinaryIO]],
    facts: dict[str, Value],
    checks: dict[str, Check],
) -> None:
    for job, target in targets.items():
        native("send-keys", "-t", target, "-l", _token(job))
        native("send-keys", "-t", target, "Enter")
    for job, (_, receipt) in connected.items():
        received = receipt.readline().removesuffix(b"\n")
        checks[f"{job}.input"].observed = received.decode("ascii") if received else None

    def capture_done(job: str, target: str) -> bool:
        captured = native("capture-pane", "-p", "-t", target)
        facts[f"{job}.capture_hex"] = captured.hex()
        first_row = os.fsdecode(captured.partition(b"\n")[0])
        checks[f"{job}.row"].observed = first_row
        return first_row == "done"

    for job, target in targets.items():
        worker, _ = connected[job]
        captured_bytes = directory / f"{job}.pre-exit"
        pending = captured_bytes.with_suffix(".pending")
        pipe = shlex.join(
            [sys.executable, "-I", str(WORKER), "tap", str(captured_bytes)]
        )
        native(
            "pipe-pane", "-O", "-t", target, pipe.replace("%", "%%").replace("#", "##")
        )
        worker.sendall(b"w")
        retry_until(
            lambda path, size: path.is_file() and path.stat().st_size >= size,
            args=(pending, len(_expected_output(job))),
            seconds=TIMEOUT,
            raises=False,
        )
        retry_until(capture_done, args=(job, target), seconds=TIMEOUT, raises=False)
        native("pipe-pane", "-t", target)
        closed = retry_until(captured_bytes.exists, seconds=TIMEOUT, raises=False)
        if closed:
            checks[f"{job}.output"].observed = captured_bytes.read_bytes().hex()
            facts[f"{job}.pane_bytes"] = captured_bytes.name
        elif pending.exists():
            facts[f"{job}.partial_output_hex"] = pending.read_bytes().hex()

    a_capture, b_capture = (facts.get(f"{job}.capture_hex") for job in JOBS)
    if a_capture is not None and b_capture is not None:
        checks["workspace.equal_captures"].observed = a_capture == b_capture

    for job in JOBS:
        witness = directory / f"job {job}" / "shell-status"
        checks[f"{job}.held"].observed = witness.exists()
    for worker, _ in connected.values():
        worker.sendall(b"x")

    for job, target in targets.items():
        job_directory = directory / f"job {job}"
        witness = job_directory / "shell-status"
        if retry_until(witness.exists, seconds=TIMEOUT, raises=False):
            _read_exit(checks[f"{job}.shell_status"], witness)
            receipt = job_directory / "exit"
            if receipt.is_file():
                facts[f"{job}.exit_receipt_hex"] = receipt.read_bytes().hex()
            _read_exit(checks[f"{job}.command_exit"], receipt)
        checks[f"{job}.shell_alive"].observed = os.fsdecode(
            native("display-message", "-p", "-t", target, "#{pane_dead}\t#{pane_pid}")
        ).strip()


@pytest.mark.usefixtures("tmuxp_configdir_default")
@pytest.mark.parametrize(
    ("variant", "expected_control", "expected_verdict"),
    [
        pytest.param("plain", {}, "conformant", id="plain"),
        pytest.param(
            "wrong-exit", {"B.command_exit": "fail"}, "nonconformant", id="wrong-exit"
        ),
        pytest.param(
            "missing-exit",
            {"B.command_exit": "unobservable"},
            "indeterminate",
            id="missing-exit",
        ),
        pytest.param(
            "empty-exit", {"B.command_exit": "error"}, "indeterminate", id="empty-exit"
        ),
        pytest.param(
            "malformed-exit",
            {"B.command_exit": "error"},
            "indeterminate",
            id="malformed-exit",
        ),
    ],
)
def test_fire_detached_workspace(
    variant: str,
    expected_control: dict[str, Outcome],
    expected_verdict: str,
    tmp_path: pathlib.Path,
    request: pytest.FixtureRequest,
) -> None:
    """Check workspace, pane and shell observations against one fixed case."""
    directory = tmp_path.resolve()
    checks = _required_checks(directory)
    facts: dict[str, Value] = {
        "kernel": platform.release(),
        "platform": f"{platform.system()} {platform.machine()}",
        "python": platform.python_version(),
        "tmuxp": tmuxp.__version__,
        "libtmux": libtmux.__version__,
        "workspace": "workspace.json",
        "tmux_config": "tmux.conf",
    }
    path = directory / "fire.json"
    request.node.add_report_section("call", "FIRE evidence", str(path))
    try:
        # Keep socket paths short even if pytest's base and TMPDIR are long.
        with tempfile.TemporaryDirectory(prefix="tmuxp-fire-", dir="/tmp") as runtime:
            _run_workspace(directory, pathlib.Path(runtime), variant, facts, checks)
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as error:
        facts["observer_error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        for job in JOBS:
            if checks[f"{job}.output"].observed is None:
                for suffix in ("pre-exit", "pending"):
                    artifact = directory / f"{job}.{suffix}"
                    with contextlib.suppress(FileNotFoundError):
                        facts[f"{job}.partial_output"] = {
                            "file": artifact.name,
                            "hex": artifact.read_bytes().hex(),
                        }
                        break
        verdict = _write_evidence(path, variant, facts, checks)

    outcomes = {
        name: check.outcome for name, check in checks.items() if check.outcome != "pass"
    }
    assert outcomes == expected_control, {
        name: (
            checks[name].expected,
            checks[name].observed,
            outcome,
            checks[name].detail,
        )
        for name, outcome in outcomes.items()
    }
    assert verdict == expected_verdict
