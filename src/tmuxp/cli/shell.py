"""CLI for ``tmuxp shell`` subcommand."""

from __future__ import annotations

import argparse
import logging
import os
import pathlib
import subprocess
import sys
import typing as t

from libtmux.server import Server

from tmuxp import exc, util
from tmuxp._compat import PY3, PYMINOR

from ._colors import Colors, build_description, get_color_mode
from .utils import prompt_yes_no, tmuxp_echo

logger = logging.getLogger(__name__)

SHELL_DESCRIPTION = build_description(
    """
    Launch interactive Python shell with tmux server, session, window and pane.
    """,
    (
        (
            None,
            [
                "tmuxp shell",
                "tmuxp shell -L mysocket",
                "tmuxp shell -y mysession mywindow",
                "tmuxp shell -c 'print(server.sessions)'",
                "tmuxp shell --best",
            ],
        ),
    ),
)

if t.TYPE_CHECKING:
    from typing import TypeAlias

    CLIColorModeLiteral: TypeAlias = t.Literal["auto", "always", "never"]
    CLIColorsLiteral: TypeAlias = t.Literal[56, 88]
    CLIShellLiteral: TypeAlias = t.Literal[
        "best",
        "pdb",
        "code",
        "ptipython",
        "ptpython",
        "ipython",
        "bpython",
    ]


class CLIShellNamespace(argparse.Namespace):
    """Typed :class:`argparse.Namespace` for tmuxp shell command."""

    color: CLIColorModeLiteral
    session_name: str | None
    socket_name: str | None
    socket_path: str | None
    colors: CLIColorsLiteral | None
    log_file: str | None
    window_name: str | None
    command: str | None
    shell: CLIShellLiteral | None
    use_pythonrc: bool
    use_vi_mode: bool
    answer_yes: bool


def create_shell_subparser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Augment :class:`argparse.ArgumentParser` with ``shell`` subcommand."""
    parser.add_argument("session_name", metavar="session-name", nargs="?")
    parser.add_argument("window_name", metavar="window-name", nargs="?")
    parser.add_argument(
        "-S",
        dest="socket_path",
        metavar="socket-path",
        help="pass-through for tmux -S",
    )
    parser.add_argument(
        "-L",
        dest="socket_name",
        metavar="socket-name",
        help="pass-through for tmux -L",
    )
    parser.add_argument(
        "-c",
        dest="command",
        help="instead of opening shell, execute python code in libtmux and exit",
    )

    shells = parser.add_mutually_exclusive_group()
    shells.add_argument(
        "--best",
        dest="shell",
        const="best",
        action="store_const",
        help="use best shell available in site packages",
        default="best",
    )
    shells.add_argument(
        "--pdb",
        dest="shell",
        const="pdb",
        action="store_const",
        help="use plain pdb",
    )
    shells.add_argument(
        "--code",
        dest="shell",
        const="code",
        action="store_const",
        help="use stdlib's code.interact()",
    )
    shells.add_argument(
        "--ptipython",
        dest="shell",
        const="ptipython",
        action="store_const",
        help="use ptpython + ipython",
    )
    shells.add_argument(
        "--ptpython",
        dest="shell",
        const="ptpython",
        action="store_const",
        help="use ptpython",
    )
    shells.add_argument(
        "--ipython",
        dest="shell",
        const="ipython",
        action="store_const",
        help="use ipython",
    )
    shells.add_argument(
        "--bpython",
        dest="shell",
        const="bpython",
        action="store_const",
        help="use bpython",
    )

    parser.add_argument(
        "--use-pythonrc",
        dest="use_pythonrc",
        action="store_true",
        help="load PYTHONSTARTUP env var and ~/.pythonrc.py script in --code",
        default=False,
    )
    parser.add_argument(
        "--no-startup",
        dest="use_pythonrc",
        action="store_false",
        help="load PYTHONSTARTUP env var and ~/.pythonrc.py script in --code",
        default=False,
    )
    parser.add_argument(
        "--use-vi-mode",
        dest="use_vi_mode",
        action="store_true",
        help="use vi-mode in ptpython/ptipython",
        default=False,
    )
    parser.add_argument(
        "--no-vi-mode",
        dest="use_vi_mode",
        action="store_false",
        help="use vi-mode in ptpython/ptipython",
        default=False,
    )
    parser.add_argument(
        "-y",
        "--yes",
        dest="answer_yes",
        action="store_true",
        help="answer yes to server, session, and window creation prompts",
        default=False,
    )
    return parser


def command_shell(
    args: CLIShellNamespace,
    parser: argparse.ArgumentParser | None = None,
) -> None:
    """Entrypoint for ``tmuxp shell`` for tmux server, session, window and pane.

    Priority given to loaded session/window/pane objects:

    - session_name and window_name arguments
    - current shell: envvar ``TMUX_PANE`` for determining window and session
    - :attr:`libtmux.Server.attached_sessions`, :attr:`libtmux.Session.active_window`,
      :attr:`libtmux.Window.active_pane`
    """
    color_mode = get_color_mode(args.color)
    cli_colors = Colors(color_mode)

    # If inside a server, detect socket_path
    env_tmux = os.getenv("TMUX")
    if env_tmux is not None and isinstance(env_tmux, str):
        env_socket_path = pathlib.Path(env_tmux.split(",")[0])
        if (
            env_socket_path.exists()
            and args.socket_path is None
            and args.socket_name is None
        ):
            args.socket_path = str(env_socket_path)

    server = Server(socket_name=args.socket_name, socket_path=args.socket_path)

    interactive = sys.stdin.isatty() and sys.stdout.isatty()

    try:
        server.raise_if_dead()
    except subprocess.CalledProcessError:
        if not args.answer_yes and not interactive:
            raise
        if not (
            args.answer_yes
            or prompt_yes_no(
                "No tmux server running. Start one?",
                default=True,
                color_mode=color_mode,
            )
        ):
            return
        session = server.new_session(
            session_name=args.session_name,
            window_name=args.window_name,
        )
        # $TMUX_PANE in os.environ belongs to an outer server, not this new one.
        current_pane = None
    else:
        # Each tmux server numbers panes from %0; ignore $TMUX_PANE across servers.
        is_outer_server = bool(
            env_tmux
            and (
                pathlib.Path(env_tmux.split(",")[0]).resolve(strict=False)
                != pathlib.Path(
                    server.cmd("display-message", "-p", "#{socket_path}").stdout[0]
                ).resolve(strict=False)
            )
        )
        current_pane = None if is_outer_server else util.get_current_pane(server=server)

        try:
            if is_outer_server and args.session_name is None and server.sessions:
                session = server.sessions[0]
            else:
                session = util.get_session(
                    server=server,
                    session_name=args.session_name,
                    current_pane=current_pane,
                )
        except exc.SessionNotFound:
            if not args.answer_yes and not interactive:
                raise
            session_prompt = (
                f"Session {args.session_name!r} does not exist. Create?"
                if args.session_name
                else "No tmux session exists. Create?"
            )
            if not (
                args.answer_yes
                or prompt_yes_no(
                    session_prompt,
                    default=True,
                    color_mode=color_mode,
                )
            ):
                return
            session = server.new_session(
                session_name=args.session_name,
                window_name=args.window_name,
            )
            current_pane = None

        if current_pane is not None and current_pane.session_id != session.id:
            current_pane = None

    try:
        window = util.get_window(
            session=session,
            window_name=args.window_name,
            current_pane=current_pane,
        )
    except exc.WindowNotFound:
        if not args.answer_yes and not interactive:
            raise
        window_prompt = (
            f"Window {args.window_name!r} does not exist. Create?"
            if args.window_name
            else "No tmux window exists. Create?"
        )
        if not (
            args.answer_yes
            or prompt_yes_no(
                window_prompt,
                default=True,
                color_mode=color_mode,
            )
        ):
            return
        window = session.new_window(window_name=args.window_name, attach=False)
        current_pane = None

    if current_pane is not None and current_pane.window_id != window.id:
        current_pane = None

    pane = util.get_pane(window=window, current_pane=current_pane)

    if args.command is not None:
        exec(args.command)
    elif args.shell == "pdb" or (
        os.getenv("PYTHONBREAKPOINT") and PY3 and PYMINOR >= 7
    ):
        from tmuxp._compat import breakpoint as tmuxp_breakpoint

        tmuxp_echo(
            cli_colors.muted("Launching ")
            + cli_colors.highlight("pdb", bold=False)
            + cli_colors.muted(" shell..."),
        )
        tmuxp_breakpoint()
        return
    else:
        from tmuxp.shell import launch

        shell_name = args.shell or "best"
        tmuxp_echo(
            cli_colors.muted("Launching ")
            + cli_colors.highlight(shell_name, bold=False)
            + cli_colors.muted(" shell for session ")
            + cli_colors.info(session.name or "")
            + cli_colors.muted("..."),
        )

        launch(
            shell=args.shell,
            use_pythonrc=args.use_pythonrc,  # shell: code
            use_vi_mode=args.use_vi_mode,  # shell: ptpython, ptipython
            # tmux environment / libtmux variables
            server=server,
            session=session,
            window=window,
            pane=pane,
        )
