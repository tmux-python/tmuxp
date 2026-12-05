"""The native tmux workspace fixture and its retained observations."""

from __future__ import annotations

import json
import os
import pathlib
import platform
import subprocess
import sys
import tempfile
import typing as t

import libtmux
import pytest
from libtmux.test.retry import retry_until

import tmuxp
from tests.fixtures.fire_runtime import TIMEOUT, bind_tmux, stop_tmux


class WorkspaceRun:
    """Drive tmuxp through its CLI and keep the native observations."""

    def __init__(
        self,
        directory: pathlib.Path,
        runtime: pathlib.Path,
        request: pytest.FixtureRequest,
    ) -> None:
        """Bind each attempt to fresh fixture resources."""
        self.directory = directory.resolve()
        self.endpoint = runtime / "tmux.sock"
        self.invocations: list[dict[str, object]] = []
        self.checks: list[dict[str, object]] = []
        self.report_path = self.directory / "fire.json"
        self.version: str | None = None
        self.config_dir = self.directory / "configs"
        self.config_dir.mkdir()
        self.config = self.directory / "tmux.conf"
        self.config.write_text(
            "set -g default-shell /bin/sh\n"
            "set -g default-size 80x23\n"
            "set -g status off\n",
            encoding="utf-8",
        )
        self.requested = os.environ.get("LIBTMUX_TEST_TMUX", "").strip()
        self.selection, self.binary, self.env = bind_tmux(runtime, self.requested)
        home = self.directory / "home"
        home.mkdir()
        self.env["HOME"] = str(home)
        self.env["TMUXP_CONFIGDIR"] = str(self.config_dir)
        self.env.pop("TMUXP_PROGRESS", None)
        self.case = request.node.nodeid
        request.node.add_report_section("call", "FIRE evidence", str(self.report_path))

    def write(self, filename: str, content: str | dict[str, object]) -> pathlib.Path:
        """Write an original case input and retain it beside the report."""
        path = self.directory / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            content if isinstance(content, str) else json.dumps(content, indent=2),
            encoding="utf-8",
        )
        return path

    def read_result(self, path: pathlib.Path, *, ending: str | None = None) -> str:
        """Read an atomically written artifact or wait for an explicit final marker."""
        received: bytes | None = None

        def complete() -> bool:
            nonlocal received
            try:
                received = path.read_bytes()
            except FileNotFoundError:
                return False
            return ending is None or received.endswith(ending.encode())

        ready = retry_until(complete, seconds=TIMEOUT, raises=False)
        if not ready:
            self.checks.append(
                {
                    "name": f"child receipt {path}",
                    "expected_ending": ending,
                    "received_hex": received.hex() if received is not None else None,
                    "outcome": "unobservable",
                }
            )
        assert ready and received is not None, f"incomplete child receipt: {path}"
        return received.decode("utf-8")

    def observe(self, name: str, actual: object, expected: object) -> None:
        """Keep the observed comparison before reporting failure."""
        self.checks.append(
            {
                "name": name,
                "expected": expected,
                "observed": actual,
                "outcome": "pass" if actual == expected else "fail",
            }
        )
        assert actual == expected, name

    def _run(
        self,
        boundary: str,
        args: list[str],
        *,
        stdin: bytes | None = None,
        cwd: pathlib.Path | None = None,
        variables: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        env = self.env | (variables or {})
        event: dict[str, object] = {"boundary": boundary, "argv": args}
        self.invocations.append(event)
        try:
            result = subprocess.run(
                args,
                check=False,
                capture_output=True,
                input=stdin if stdin is not None else b"",
                timeout=TIMEOUT,
                cwd=cwd or self.directory,
                env=env,
            )
        except (OSError, subprocess.SubprocessError) as error:
            event["error"] = f"{type(error).__name__}: {error}"
            raise
        event.update(
            status=result.returncode,
            stdout_hex=result.stdout.hex(),
            stderr_hex=result.stderr.hex(),
        )
        return result

    def tmux(self, *args: str) -> str:
        """Read an independent native response at the owned endpoint."""
        result = self._run(
            "native tmux",
            [str(self.binary), "-S", str(self.endpoint), "-f", str(self.config), *args],
        )
        result.check_returncode()
        return os.fsdecode(result.stdout).rstrip("\n")

    def cli(
        self,
        command: str,
        *args: str,
        stdin: bytes | None = None,
        cwd: pathlib.Path | None = None,
        variables: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """Run the shipped tmuxp entry point with the test's explicit socket."""
        return self._run(
            "tmuxp CLI",
            [
                sys.executable,
                "-c",
                "from tmuxp.cli import cli; cli()",
                command,
                "-S",
                str(self.endpoint),
                *args,
            ],
            stdin=stdin,
            cwd=cwd,
            variables=variables,
        )

    def load(
        self,
        *paths: str | pathlib.Path,
        flags: tuple[str, ...] = (),
        cwd: pathlib.Path | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """Load a detached workspace and check the CLI exit code."""
        loaded = self.cli(
            "load",
            "-d",
            "-y",
            "--no-progress",
            "-f",
            str(self.config),
            *flags,
            *(str(path) for path in paths),
            cwd=cwd,
        )
        self.observe("detached load exit", loaded.returncode, 0)
        return loaded

    def sessions(self) -> list[str]:
        """Read the exact set of session names through native tmux."""
        return sorted(self.tmux("list-sessions", "-F", "#{session_name}").splitlines())

    def windows(self, target: str, fields: str = "#{window_name}") -> list[str]:
        """Read the window projection in native index order."""
        return self.tmux("list-windows", "-t", target, "-F", fields).splitlines()

    def panes(self, target: str, fields: str = "#{pane_id}") -> list[str]:
        """Read the pane projection in native index order."""
        return self.tmux("list-panes", "-t", target, "-F", fields).splitlines()

    def save(self, teardown: bool | str) -> None:
        """Retain commands, byte streams and case observations even on errors."""
        self.report_path.write_text(
            json.dumps(
                {
                    "case": self.case,
                    "tmux_executable": str(self.selection),
                    "tmux_version": self.version,
                    "explicit_selector": self.requested,
                    "endpoint": str(self.endpoint),
                    "python": platform.python_version(),
                    "tmuxp": tmuxp.__version__,
                    "libtmux": libtmux.__version__,
                    "invocations": self.invocations,
                    "checks": self.checks,
                    "socket_removed": teardown,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


@pytest.fixture
def workspace(
    tmp_path: pathlib.Path, request: pytest.FixtureRequest
) -> t.Iterator[WorkspaceRun]:
    """Start no daemon until the case makes its first owned call."""
    with tempfile.TemporaryDirectory(prefix="tmuxp-fire-", dir="/tmp") as runtime:
        run = WorkspaceRun(tmp_path, pathlib.Path(runtime), request)
        try:
            version = run.tmux("-V")
            assert version.startswith("tmux "), version
            run.version = version.removeprefix("tmux ")
            yield run
        finally:
            teardown: bool | str = "cleanup did not finish"
            try:
                teardown = stop_tmux(run.endpoint, lambda: run.tmux("kill-server"))
            except (OSError, subprocess.SubprocessError) as error:
                teardown = f"{type(error).__name__}: {error}"
            finally:
                run.save(teardown)
            assert teardown is True, teardown
