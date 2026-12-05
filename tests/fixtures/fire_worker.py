"""Worker and observers for the detached workspace FIRE test."""

from __future__ import annotations

import os
import pathlib
import socket
import sys
import termios
import tty


def run_job(endpoint: str, job: str, exit_status: int) -> int:
    """Report the pane and directory, then wait for input and release."""
    original_mode = termios.tcgetattr(0)
    try:
        tty.setraw(0)
        with socket.socket(socket.AF_UNIX) as observer:
            observer.settimeout(30)
            observer.connect(endpoint)
            observer.sendall(
                os.fsencode(f"{job}\t{os.environ['TMUX_PANE']}\t{pathlib.Path.cwd()}\n")
            )
            receipt = bytearray()
            while key := os.read(0, 1):
                receipt.extend(key)
                if key == b"\r":
                    break
            observer.sendall(receipt.hex().encode("ascii") + b"\n")
            if observer.recv(1) != b"w":
                msg = "pane observer closed before the output gate"
                raise RuntimeError(msg)
            os.write(1, b"\x1b[H\x1b[2Jprogress " + job.encode() + b"\r\x1b[Kdone")
            if observer.recv(1) != b"x":
                msg = "pane observer closed before the exit gate"
                raise RuntimeError(msg)
    finally:
        termios.tcsetattr(0, termios.TCSANOW, original_mode)
    return exit_status


def _publish(path: pathlib.Path, data: bytes) -> None:
    pending = path.with_suffix(".pending")
    pending.write_bytes(data)
    pending.replace(path)


def record_exit(variant: str, status: str) -> None:
    """Publish the command receipt and record the shell's original status."""
    original = status.encode("ascii") + b"\n"
    if variant != "missing-exit":
        data = {
            "wrong-exit": b"0\n",
            "empty-exit": b"\n",
            "malformed-exit": b"unknown\n",
        }.get(variant, original)
        _publish(pathlib.Path("exit"), data)
    _publish(pathlib.Path("shell-status"), original)


def record_tap(path: pathlib.Path) -> None:
    """Record tmux pipe-pane bytes and publish the closed stream."""
    pending = path.with_suffix(".pending")
    with pending.open("wb", buffering=0) as sink:
        while data := os.read(0, 4096):
            sink.write(data)
    pending.replace(path)


if __name__ == "__main__":
    match sys.argv[1]:
        case "job":
            raise SystemExit(run_job(sys.argv[2], sys.argv[3], int(sys.argv[4])))
        case "record-exit":
            record_exit(sys.argv[2], sys.argv[3])
        case "tap":
            record_tap(pathlib.Path(sys.argv[2]))
