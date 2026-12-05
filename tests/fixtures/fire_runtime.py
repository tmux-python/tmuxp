"""Bind FIRE's public CLI and native observer to a private tmux runtime."""

from __future__ import annotations

import os
import pathlib
import shutil
import socket
import typing as t

from libtmux.test.retry import retry_until

TIMEOUT = 10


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
        # Both clients invoke tmux by the same name, even for a renamed binary.
        commands = runtime / "bin"
        commands.mkdir()
        invocation = commands / "tmux"
        invocation.symlink_to(tmux)
        search_path.insert(0, str(commands))
    env["PATH"] = os.pathsep.join(search_path)
    return tmux, invocation, env


def stop_tmux(endpoint: pathlib.Path, kill: t.Callable[[], object]) -> bool:
    """Stop the owned daemon and check that its socket is unreachable and removed."""

    def disconnected() -> bool:
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(TIMEOUT)
            try:
                probe.connect(str(endpoint))
            except (ConnectionRefusedError, FileNotFoundError):
                return True
            return False

    if not disconnected():
        kill()
    if not retry_until(disconnected, seconds=TIMEOUT, raises=False):
        return False
    endpoint.unlink(missing_ok=True)
    return not endpoint.exists()
