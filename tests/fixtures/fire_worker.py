"""Controlled pane command for the detached workspace test."""

from __future__ import annotations

import os
import pathlib
import socket
import sys
import termios
import tty


def main(job: str, exit_status: int) -> int:
    """Report the actual pane and directory, then wait for input and release."""
    original_mode = termios.tcgetattr(0)
    try:
        tty.setraw(0)
        with socket.socket(socket.AF_UNIX) as observer:
            observer.settimeout(30)
            observer.connect("../worker.sock")
            observer.sendall(
                os.fsencode(f"{job}\t{os.environ['TMUX_PANE']}\t{pathlib.Path.cwd()}\n")
            )
            receipt = bytearray()
            while (key := os.read(0, 1)) not in (b"\r", b""):
                receipt.extend(key)
            observer.sendall(receipt + b"\n")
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


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], int(sys.argv[2])))
