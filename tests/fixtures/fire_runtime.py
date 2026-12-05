"""Bind FIRE's public CLI and native observer to a private tmux runtime."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import os
import pathlib
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import typing as t

from libtmux.test.retry import retry_until

TIMEOUT = 10


@dataclasses.dataclass(frozen=True)
class DaemonPeer:
    """Kernel identity of the daemon that accepted our socket connection."""

    pid: int
    executable: pathlib.Path
    pidfd: int | None

    def exited(self, timeout: float) -> bool:
        """Wait for the retained process identity to become readable on exit."""
        assert self.pidfd is not None
        ready, _, _ = select.select([self.pidfd], [], [], timeout)
        return bool(ready)

    def terminate(self) -> None:
        """Terminate only this process, including after loss of its socket path."""
        assert self.pidfd is not None
        with contextlib.suppress(ProcessLookupError):
            signal.pidfd_send_signal(self.pidfd, signal.SIGTERM)

    def close(self) -> None:
        """Release the process descriptor."""
        if self.pidfd is not None:
            os.close(self.pidfd)


def daemon_peer(endpoint: pathlib.Path) -> DaemonPeer | None:
    """Read the Linux Unix-socket peer independently of the tmux selector."""
    if sys.platform != "linux":
        return None
    credentials = struct.Struct("3i")
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(TIMEOUT)
        connection.connect(str(endpoint))
        pid, uid, _ = credentials.unpack(
            connection.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, credentials.size
            )
        )
        if pid <= 0 or uid != os.getuid():
            msg = f"unexpected peer for {endpoint}: pid {pid}, uid {uid}"
            raise OSError(msg)
        try:
            # Linux UAPI asm-generic/socket.h. CPython 3.11 lacks this name.
            pidfd = connection.getsockopt(socket.SOL_SOCKET, 77)
        except OSError as error:
            if error.errno not in (errno.ENOPROTOOPT, errno.EINVAL):
                raise
            pidfd = None
        try:
            executable = pathlib.Path(f"/proc/{pid}/exe").resolve(strict=True)
        except OSError:
            if pidfd is not None:
                os.close(pidfd)
            raise
    return DaemonPeer(pid, executable, pidfd)


def bind_tmux(
    runtime: pathlib.Path, requested: str
) -> tuple[pathlib.Path, pathlib.Path, dict[str, str]]:
    """Resolve tmux and build the environment shared by the two clients."""
    executable = shutil.which(requested or "tmux")
    if executable is None:
        msg = f"cannot execute {requested or 'tmux on PATH'}"
        raise FileNotFoundError(msg)

    # Preserve the executable's name when PATH provides a shim.
    tmux = pathlib.Path(executable).absolute()
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("FIRE_")
    }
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
        # Both clients invoke tmux by the same name, even for a renamed binary.
        commands = runtime / "bin"
        commands.mkdir()
        invocation = commands / "tmux"
        invocation.symlink_to(tmux)
        search_path.insert(0, str(commands))
    env["PATH"] = os.pathsep.join(search_path)
    return tmux, invocation, env


def stop_tmux(
    endpoint: pathlib.Path,
    kill: t.Callable[[], object],
    *,
    seen: bool = False,
    peer: DaemonPeer | None = None,
) -> bool:
    """Stop the owned daemon and check that its socket is unreachable and removed."""

    def disconnected() -> bool:
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(TIMEOUT)
            try:
                probe.connect(str(endpoint))
            except (ConnectionRefusedError, FileNotFoundError):
                return True
            return False

    has_pidfd = peer is not None and peer.pidfd is not None
    if not disconnected():
        try:
            kill()
        except (OSError, subprocess.SubprocessError):
            if not has_pidfd:
                raise
    elif seen and not has_pidfd:
        return False
    if peer is not None and has_pidfd and not peer.exited(0):
        peer.terminate()
        if not peer.exited(TIMEOUT):
            return False
    if not retry_until(disconnected, seconds=TIMEOUT, raises=False):
        return False
    endpoint.unlink(missing_ok=True)
    return not endpoint.exists()
