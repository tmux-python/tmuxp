"""CLI tests for tmuxp shell."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import typing as t

import libtmux.exc
import pytest
from libtmux.server import Server

from tmuxp import cli, exc, util
from tmuxp.cli import shell as cli_shell

if t.TYPE_CHECKING:
    import pathlib

    from libtmux.pane import Pane
    from libtmux.pytest_plugin import ServerFactory
    from libtmux.session import Session
    from libtmux.window import Window

    from tmuxp._internal.colors import ColorMode
    from tmuxp.shell import LaunchImports


def test_ipython_explicit_flags_reach_argument_parser(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Direct shell options reach IPython as an ordered argument list."""
    from IPython.terminal.ipapp import TerminalIPythonApp

    from tmuxp.shell import get_ipython

    app = TerminalIPythonApp.instance()
    request.addfinalizer(TerminalIPythonApp.clear_instance)

    def parse_options(*, argv: list[str], user_ns: LaunchImports) -> None:
        assert user_ns["server"] is None
        app.parse_command_line(argv)

    monkeypatch.setattr("IPython.start_ipython", parse_options)
    get_ipython({}, **{"--no-banner": {}, "--no-confirm-exit": {}})()

    assert app.argv == ["--no-banner", "--no-confirm-exit"]
    assert app.display_banner is False
    assert app.config["TerminalInteractiveShell"]["confirm_exit"] is False


class CLIShellFixture(t.NamedTuple):
    """Test fixture for tmuxp shell tests."""

    # pytest (internal): Test fixture name
    test_id: str

    # test params
    cli_cmd: list[str]
    cli_args: list[str]
    inputs: list[t.Any]
    env: dict[str, str]
    expected_output: str


TEST_SHELL_FIXTURES: list[CLIShellFixture] = [
    # Regular shell command
    CLIShellFixture(
        test_id="print-socket-name",
        cli_cmd=["shell"],
        cli_args=["-L{SOCKET_NAME}", "-c", "print(str(server.socket_name))"],
        inputs=[],
        env={},
        expected_output="{SERVER_SOCKET_NAME}",
    ),
    CLIShellFixture(
        test_id="print-session-name",
        cli_cmd=["shell"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "-c",
            "print(session.name)",
        ],
        inputs=[],
        env={},
        expected_output="{SESSION_NAME}",
    ),
    CLIShellFixture(
        test_id="print-has-session",
        cli_cmd=["shell"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "{WINDOW_NAME}",
            "-c",
            "print(server.has_session(session.name))",
        ],
        inputs=[],
        env={},
        expected_output="True",
    ),
    CLIShellFixture(
        test_id="print-window-name",
        cli_cmd=["shell"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "{WINDOW_NAME}",
            "-c",
            "print(window.name)",
        ],
        inputs=[],
        env={},
        expected_output="{WINDOW_NAME}",
    ),
    CLIShellFixture(
        test_id="print-pane-id",
        cli_cmd=["shell"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "{WINDOW_NAME}",
            "-c",
            "print(pane.id)",
        ],
        inputs=[],
        env={},
        expected_output="{PANE_ID}",
    ),
    CLIShellFixture(
        test_id="print-pane-id-obeys-tmux-pane-env-var",
        cli_cmd=["shell"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "-c",
            "print(pane.id)",
        ],
        inputs=[],
        env={"TMUX_PANE": "{PANE_ID}"},
        expected_output="{PANE_ID}",
    ),
    # Shell with --pdb
    CLIShellFixture(
        test_id="print-socket-name-pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=["-L{SOCKET_NAME}", "-c", "print(str(server.socket_name))"],
        inputs=[],
        env={},
        expected_output="{SERVER_SOCKET_NAME}",
    ),
    CLIShellFixture(
        test_id="print-session-name-pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "-c",
            "print(session.name)",
        ],
        inputs=[],
        env={},
        expected_output="{SESSION_NAME}",
    ),
    CLIShellFixture(
        test_id="print-has-session-pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "{WINDOW_NAME}",
            "-c",
            "print(server.has_session(session.name))",
        ],
        inputs=[],
        env={},
        expected_output="True",
    ),
    CLIShellFixture(
        test_id="print-window-name-pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "{WINDOW_NAME}",
            "-c",
            "print(window.name)",
        ],
        inputs=[],
        env={},
        expected_output="{WINDOW_NAME}",
    ),
    CLIShellFixture(
        test_id="print-pane-id-pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "{WINDOW_NAME}",
            "-c",
            "print(pane.id)",
        ],
        inputs=[],
        env={},
        expected_output="{PANE_ID}",
    ),
    CLIShellFixture(
        test_id="print-pane-id-obeys-tmux-pane-env-var-pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "-c",
            "print(pane.id)",
        ],
        inputs=[],
        env={"TMUX_PANE": "{PANE_ID}"},
        expected_output="{PANE_ID}",
    ),
]


@pytest.mark.parametrize(
    list(CLIShellFixture._fields),
    TEST_SHELL_FIXTURES,
    ids=[test.test_id for test in TEST_SHELL_FIXTURES],
)
def test_shell(
    test_id: str,
    cli_cmd: list[str],
    cli_args: list[str],
    inputs: list[t.Any],
    env: dict[str, str],
    expected_output: str,
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI tests for tmuxp shell."""
    monkeypatch.setenv("HOME", str(tmp_path))
    # Clear outer tmux environment to prevent pane ID conflicts
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    window_name = "my_window"
    window = session.new_window(window_name=window_name)
    window.split()

    assert window.active_pane is not None

    template_ctx = {
        "SOCKET_NAME": server.socket_name,
        "SESSION_NAME": session.name,
        "WINDOW_NAME": window_name,
        "PANE_ID": window.active_pane.id,
        "SERVER_SOCKET_NAME": server.socket_name,
    }

    cli_args = cli_cmd + [cli_arg.format(**template_ctx) for cli_arg in cli_args]

    for k, v in env.items():
        monkeypatch.setenv(k, v.format(**template_ctx))

    monkeypatch.chdir(tmp_path)

    cli.cli(cli_args)
    result = capsys.readouterr()
    assert expected_output.format(**template_ctx) in result.out


class CLIShellTargetMissingFixture(t.NamedTuple):
    """Test fixture for tmuxp shell target missing tests."""

    test_id: str
    cli_cmd: list[str]
    cli_args: list[str]
    inputs: list[t.Any]
    env: dict[t.Any, t.Any]
    template_ctx: dict[str, str]
    exception: type[exc.TmuxpException | subprocess.CalledProcessError]
    message: str


TEST_SHELL_TARGET_MISSING_FIXTURES: list[CLIShellTargetMissingFixture] = [
    # Regular shell command
    CLIShellTargetMissingFixture(
        test_id="nonexistent_socket",
        cli_cmd=["shell"],
        cli_args=["-LDoesNotExist", "-c", "print(str(server.socket_name))"],
        inputs=[],
        env={},
        template_ctx={},
        exception=subprocess.CalledProcessError,
        message=r".*DoesNotExist.*",
    ),
    CLIShellTargetMissingFixture(
        test_id="nonexistent_session",
        cli_cmd=["shell"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "nonexistent_session",
            "-c",
            "print(str(server.socket_name))",
        ],
        inputs=[],
        env={},
        template_ctx={"session_name": "nonexistent_session"},
        exception=exc.TmuxpException,
        message="Session not found: nonexistent_session",
    ),
    CLIShellTargetMissingFixture(
        test_id="nonexistent_window",
        cli_cmd=["shell"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "nonexistent_window",
            "-c",
            "print(str(server.socket_name))",
        ],
        inputs=[],
        env={},
        template_ctx={"window_name": "nonexistent_window"},
        exception=exc.TmuxpException,
        message="Window not found: {WINDOW_NAME}",
    ),
    # Shell with --pdb
    CLIShellTargetMissingFixture(
        test_id="nonexistent_socket_pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=["-LDoesNotExist", "-c", "print(str(server.socket_name))"],
        inputs=[],
        env={},
        template_ctx={},
        exception=subprocess.CalledProcessError,
        message=r".*DoesNotExist.*",
    ),
    CLIShellTargetMissingFixture(
        test_id="nonexistent_session_pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "nonexistent_session",
            "-c",
            "print(str(server.socket_name))",
        ],
        inputs=[],
        env={},
        template_ctx={"session_name": "nonexistent_session"},
        exception=exc.TmuxpException,
        message="Session not found: nonexistent_session",
    ),
    CLIShellTargetMissingFixture(
        test_id="nonexistent_window_pdb",
        cli_cmd=["shell", "--pdb"],
        cli_args=[
            "-L{SOCKET_NAME}",
            "{SESSION_NAME}",
            "nonexistent_window",
            "-c",
            "print(str(server.socket_name))",
        ],
        inputs=[],
        env={},
        template_ctx={"window_name": "nonexistent_window"},
        exception=exc.TmuxpException,
        message="Window not found: {WINDOW_NAME}",
    ),
]


@pytest.mark.parametrize(
    list(CLIShellTargetMissingFixture._fields),
    TEST_SHELL_TARGET_MISSING_FIXTURES,
    ids=[test.test_id for test in TEST_SHELL_TARGET_MISSING_FIXTURES],
)
def test_shell_target_missing(
    test_id: str,
    cli_cmd: list[str],
    cli_args: list[str],
    inputs: list[t.Any],
    env: dict[t.Any, t.Any],
    template_ctx: dict[str, str],
    exception: type[exc.TmuxpException | subprocess.CalledProcessError],
    message: str,
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI tests for tmuxp shell when target is not specified."""
    monkeypatch.setenv("HOME", str(tmp_path))
    window_name = "my_window"
    window = session.new_window(window_name=window_name)
    window.split()

    assert server.socket_name is not None
    assert session.name is not None

    template_ctx.update(
        {
            "SOCKET_NAME": server.socket_name,
            "SESSION_NAME": session.name,
            "WINDOW_NAME": template_ctx.get("window_name", window_name),
        },
    )
    cli_args = cli_cmd + [cli_arg.format(**template_ctx) for cli_arg in cli_args]

    for k, v in env.items():
        monkeypatch.setenv(k, v.format(**template_ctx))

    monkeypatch.chdir(tmp_path)

    if exception is not None:
        with pytest.raises(exception, match=message.format(**template_ctx)):
            cli.cli(cli_args)
    else:
        cli.cli(cli_args)
        result = capsys.readouterr()
        assert message.format(**template_ctx) in result.out


class CLIShellInteractiveFixture(t.NamedTuple):
    """Test fixture for tmuxp shell interactive tests."""

    test_id: str
    cli_cmd: list[str]
    cli_args: list[str]
    inputs: list[t.Any]
    env: dict[str, str]
    message: str


TEST_SHELL_INTERACTIVE_FIXTURES: list[CLIShellInteractiveFixture] = [
    CLIShellInteractiveFixture(
        test_id="basic_interactive",
        cli_cmd=["shell", "--code"],
        cli_args=[
            "-L{SOCKET_NAME}",
        ],
        inputs=[],
        env={},
        message="(InteractiveConsole)",
    ),
    CLIShellInteractiveFixture(
        test_id="interactive_with_pane_id",
        cli_cmd=["shell", "--code"],
        cli_args=[
            "-L{SOCKET_NAME}",
        ],
        inputs=[],
        env={"PANE_ID": "{PANE_ID}"},
        message="(InteractiveConsole)",
    ),
]


@pytest.mark.parametrize(
    list(CLIShellInteractiveFixture._fields),
    TEST_SHELL_INTERACTIVE_FIXTURES,
    ids=[test.test_id for test in TEST_SHELL_INTERACTIVE_FIXTURES],
)
def test_shell_interactive(
    test_id: str,
    cli_cmd: list[str],
    cli_args: list[str],
    inputs: list[t.Any],
    env: dict[str, str],
    message: str,
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI tests for tmuxp shell when shell is specified."""
    monkeypatch.setenv("HOME", str(tmp_path))
    window_name = "my_window"
    window = session.new_window(window_name=window_name)
    window.split()

    assert window.active_pane is not None

    template_ctx = {
        "SOCKET_NAME": server.socket_name,
        "SESSION_NAME": session.name,
        "WINDOW_NAME": window_name,
        "PANE_ID": window.active_pane.id,
        "SERVER_SOCKET_NAME": server.socket_name,
    }

    cli_args = cli_cmd + [cli_arg.format(**template_ctx) for cli_arg in cli_args]

    for k, v in env.items():
        monkeypatch.setenv(k, v.format(**template_ctx))

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("exit()\r"))
    with contextlib.suppress(SystemExit):
        cli.cli(cli_args)

    result = capsys.readouterr()
    assert message.format(**template_ctx) in result.err


def test_shell_command_does_not_leak_list_sessions_output(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Verify ``tmuxp shell -c`` writes only the command's output."""
    assert server.socket_name is not None
    assert session.name is not None
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    capfd.readouterr()

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            session.name,
            "-c",
            "print('only-this')",
        ]
    )

    captured = capfd.readouterr()
    assert captured.out == "only-this\n"
    assert captured.err == ""


def test_shell_dead_server_yes_creates_server_session_and_window(
    TestServer: ServerFactory,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``tmuxp shell --yes`` starts a stopped server and creates session and window."""
    dead_server = TestServer()
    assert dead_server.socket_name is not None
    assert not dead_server.is_alive()

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMUX_PANE", "%99")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)

    cli.cli(
        [
            "shell",
            f"-L{dead_server.socket_name}",
            "boot_sess",
            "boot_win",
            "--yes",
            "-c",
            "print(session.name, window.name)",
        ],
    )

    assert dead_server.is_alive()
    assert dead_server.has_session("boot_sess")
    created_session = dead_server.sessions.get(session_name="boot_sess")
    assert created_session is not None
    assert [w.window_name for w in created_session.windows] == ["boot_win"]
    assert capsys.readouterr().out == "boot_sess boot_win\n"


def test_shell_dead_server_yes_uses_tmux_default_session_name(
    TestServer: ServerFactory,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``tmuxp shell --yes`` without a session name lets tmux name the session."""
    dead_server = TestServer()
    assert dead_server.socket_name is not None
    assert not dead_server.is_alive()

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)

    cli.cli(
        [
            "shell",
            f"-L{dead_server.socket_name}",
            "--yes",
            "-c",
            "print(session.name)",
        ],
    )

    out = capsys.readouterr().out.strip()
    assert dead_server.is_alive()
    assert out != ""
    assert out != "tmuxp shell"


@pytest.mark.parametrize("confirmed", [True, False], ids=["confirm", "decline"])
def test_shell_dead_server_interactive_prompt(
    confirmed: bool,
    TestServer: ServerFactory,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Interactive ``tmuxp shell`` prompts to start a stopped server."""
    dead_server = TestServer()
    assert dead_server.socket_name is not None
    assert not dead_server.is_alive()

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    prompts: list[tuple[str, bool]] = []

    def fake_prompt_yes_no(
        name: str,
        default: bool = True,
        *,
        color_mode: ColorMode | None = None,
    ) -> bool:
        del color_mode
        prompts.append((name, default))
        return confirmed

    monkeypatch.setattr(cli_shell, "prompt_yes_no", fake_prompt_yes_no)

    cli.cli(
        [
            "shell",
            f"-L{dead_server.socket_name}",
            "prompt_sess",
            "prompt_win",
            "-c",
            "print(session.name, window.name)",
        ],
    )

    assert prompts == [("No tmux server running. Start one?", True)]
    if confirmed:
        assert dead_server.is_alive()
        assert dead_server.has_session("prompt_sess")
        assert capsys.readouterr().out == "prompt_sess prompt_win\n"
    else:
        assert not dead_server.is_alive()
        assert capsys.readouterr().out == ""


def test_shell_dead_server_non_interactive_without_yes_raises(
    TestServer: ServerFactory,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-interactive ``tmuxp shell`` without ``--yes`` raises for a stopped server."""
    dead_server = TestServer()
    assert dead_server.socket_name is not None
    assert not dead_server.is_alive()

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    with pytest.raises(subprocess.CalledProcessError):
        cli.cli(
            [
                "shell",
                f"-L{dead_server.socket_name}",
                "-c",
                "print(session.name)",
            ],
        )

    assert not dead_server.is_alive()


@pytest.mark.parametrize(
    "extra_args",
    [["--yes"], []],
    ids=["with_yes", "interactive_tty"],
)
def test_shell_missing_tmux_binary_propagates_without_prompt_or_create(
    extra_args: list[str],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``TmuxCommandNotFound`` from ``raise_if_dead`` propagates even with ``--yes``."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "has_minimum_version", lambda: True)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    def forbid_prompt(
        name: str,
        default: bool = True,
        *,
        color_mode: ColorMode | None = None,
    ) -> bool:
        del default, color_mode
        pytest.fail(f"prompt_yes_no called unexpectedly: {name!r}")

    def forbid_new_session(
        self: Server,
        session_name: str | None = None,
        window_name: str | None = None,
    ) -> Session:
        del self, session_name, window_name
        pytest.fail("Server.new_session called unexpectedly")

    monkeypatch.setattr(cli_shell, "prompt_yes_no", forbid_prompt)
    monkeypatch.setattr(Server, "new_session", forbid_new_session)

    with pytest.raises(libtmux.exc.TmuxCommandNotFound):
        cli.cli(
            [
                "shell",
                "-Lmissing_tmux_check",
                *extra_args,
                "-c",
                "print(session.name)",
            ],
        )


def test_shell_yes_creates_missing_session(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``tmuxp shell --yes`` creates a missing session and names its initial window."""
    del session
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)

    assert server.socket_name is not None
    new_session_name = "shell_prompt_yes_creates"
    new_window_name = "shell_prompt_yes_win"
    assert not server.has_session(new_session_name)

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            new_session_name,
            new_window_name,
            "--yes",
            "-c",
            "print(session.name, window.name)",
        ],
    )

    assert server.has_session(new_session_name)
    created_session = server.sessions.get(session_name=new_session_name)
    assert created_session is not None
    assert [w.window_name for w in created_session.windows] == [new_window_name]
    assert capsys.readouterr().out == f"{new_session_name} {new_window_name}\n"


@pytest.mark.parametrize("confirmed", [True, False], ids=["confirm", "decline"])
def test_shell_missing_session_interactive_prompt(
    confirmed: bool,
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Interactive ``tmuxp shell`` prompts before creating a missing session."""
    del session
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    assert server.socket_name is not None
    target_session = "interactive_missing_sess"
    assert not server.has_session(target_session)

    prompts: list[tuple[str, bool]] = []

    def fake_prompt_yes_no(
        name: str,
        default: bool = True,
        *,
        color_mode: ColorMode | None = None,
    ) -> bool:
        del color_mode
        prompts.append((name, default))
        return confirmed

    monkeypatch.setattr(cli_shell, "prompt_yes_no", fake_prompt_yes_no)

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            target_session,
            "-c",
            "print(session.name)",
        ],
    )

    assert prompts == [(f"Session {target_session!r} does not exist. Create?", True)]
    if confirmed:
        assert server.has_session(target_session)
        assert capsys.readouterr().out == f"{target_session}\n"
    else:
        assert not server.has_session(target_session)
        assert capsys.readouterr().out == ""


def test_shell_no_yes_non_interactive_raises_for_missing_session(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without ``--yes`` and no TTY, a missing session still raises."""
    del session
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    assert server.socket_name is not None
    with pytest.raises(exc.SessionNotFound, match="Session not found"):
        cli.cli(
            [
                "shell",
                f"-L{server.socket_name}",
                "definitely_not_a_session",
                "-c",
                "print(session.name)",
            ],
        )


def test_shell_yes_creates_missing_window_on_existing_session(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``tmuxp shell <session> <missing_win> --yes`` creates the window on session."""
    assert server.socket_name is not None
    assert session.name is not None
    assert session.active_pane is not None
    assert session.active_pane.pane_id is not None

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMUX_PANE", session.active_pane.pane_id)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)

    missing_win = "missing_win"
    assert session.windows.get(window_name=missing_win, default=None) is None

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            session.name,
            missing_win,
            "--yes",
            "-c",
            "print(window.name, pane.window.name)",
        ],
    )

    assert session.windows.get(window_name=missing_win, default=None) is not None
    assert capsys.readouterr().out == f"{missing_win} {missing_win}\n"


@pytest.mark.parametrize("confirmed", [True, False], ids=["confirm", "decline"])
def test_shell_missing_window_interactive_prompt(
    confirmed: bool,
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Interactive ``tmuxp shell`` prompts before creating a missing window."""
    assert server.socket_name is not None
    assert session.name is not None

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    target_window = "interactive_missing_win"
    assert session.windows.get(window_name=target_window, default=None) is None

    prompts: list[tuple[str, bool]] = []

    def fake_prompt_yes_no(
        name: str,
        default: bool = True,
        *,
        color_mode: ColorMode | None = None,
    ) -> bool:
        del color_mode
        prompts.append((name, default))
        return confirmed

    monkeypatch.setattr(cli_shell, "prompt_yes_no", fake_prompt_yes_no)

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            session.name,
            target_window,
            "-c",
            "print(window.name)",
        ],
    )

    assert prompts == [(f"Window {target_window!r} does not exist. Create?", True)]
    if confirmed:
        assert session.windows.get(window_name=target_window, default=None) is not None
        assert capsys.readouterr().out == f"{target_window}\n"
    else:
        assert session.windows.get(window_name=target_window, default=None) is None
        assert capsys.readouterr().out == ""


def test_shell_missing_window_non_interactive_without_yes_raises(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-interactive ``tmuxp shell`` without ``--yes`` raises ``WindowNotFound``."""
    assert server.socket_name is not None
    assert session.name is not None

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    with pytest.raises(exc.WindowNotFound, match="Window not found: missing_win"):
        cli.cli(
            [
                "shell",
                f"-L{server.socket_name}",
                session.name,
                "missing_win",
                "-c",
                "print(window.name)",
            ],
        )


def test_shell_unnamed_missing_session_and_window_prompts(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unnamed session and window misses use generic creation prompts."""
    del session
    assert server.socket_name is not None

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    prompts: list[tuple[str, bool]] = []

    def fake_prompt_yes_no(
        name: str,
        default: bool = True,
        *,
        color_mode: ColorMode | None = None,
    ) -> bool:
        del color_mode
        prompts.append((name, default))
        return True

    def missing_session(
        server: Server,
        session_name: str | None = None,
        current_pane: Pane | None = None,
    ) -> Session:
        del server, session_name, current_pane
        raise exc.SessionNotFound

    def missing_window(
        session: Session,
        window_name: str | None = None,
        current_pane: Pane | None = None,
    ) -> Window:
        del session, window_name, current_pane
        raise exc.WindowNotFound

    monkeypatch.setattr(cli_shell, "prompt_yes_no", fake_prompt_yes_no)
    monkeypatch.setattr(util, "get_session", missing_session)
    monkeypatch.setattr(util, "get_window", missing_window)

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            "-c",
            "print(bool(session.id), bool(window.id))",
        ],
    )

    assert prompts == [
        ("No tmux session exists. Create?", True),
        ("No tmux window exists. Create?", True),
    ]
    assert capsys.readouterr().out == "True True\n"


def test_shell_existing_other_session_ignores_mismatched_tmux_pane_env(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Targeting another existing session ignores outer ``$TMUX_PANE``."""
    assert server.socket_name is not None
    assert session.active_pane is not None
    assert session.active_pane.pane_id is not None

    other_session = server.new_session(
        session_name="other_existing_sess",
        window_name="other_existing_win",
    )
    assert other_session.session_name == "other_existing_sess"

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMUX_PANE", session.active_pane.pane_id)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            "other_existing_sess",
            "-c",
            "print(session.name, window.name, pane.session.name)",
        ],
    )

    assert (
        capsys.readouterr().out
        == "other_existing_sess other_existing_win other_existing_sess\n"
    )


def test_shell_existing_other_window_ignores_mismatched_tmux_pane_env(
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Targeting another existing window in the session ignores ``$TMUX_PANE``."""
    assert server.socket_name is not None
    assert session.name is not None
    assert session.active_pane is not None
    assert session.active_pane.pane_id is not None

    origin_pane_id = session.active_pane.pane_id
    other_window = session.new_window(
        window_name="other_existing_win",
        attach=False,
    )
    assert other_window.active_pane is not None
    assert other_window.active_pane.pane_id != origin_pane_id

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMUX_PANE", origin_pane_id)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)

    cli.cli(
        [
            "shell",
            f"-L{server.socket_name}",
            session.name,
            "other_existing_win",
            "-c",
            "print(session.name, window.name, pane.window.name, pane.id)",
        ],
    )

    assert capsys.readouterr().out == (
        f"{session.name} other_existing_win other_existing_win"
        f" {other_window.active_pane.pane_id}\n"
    )


def test_shell_different_server_ignores_outer_tmux_pane_collision(
    TestServer: ServerFactory,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Targeting another server via ``-L`` ignores outer ``$TMUX_PANE`` ``%0``."""
    outer_server = TestServer()
    outer_session = outer_server.new_session(
        session_name="outer_sess",
        window_name="outer_win",
    )
    outer_split_pane = outer_session.active_window.split(attach=True)
    assert outer_session.active_pane == outer_split_pane
    outer_pane_zero = next(p for p in outer_server.panes if p.pane_id == "%0")
    assert outer_split_pane.pane_id != "%0"
    outer_socket = outer_server.cmd("display-message", "-p", "#{socket_path}").stdout[0]

    target_server = TestServer()
    assert target_server.socket_name is not None
    first_session = target_server.new_session(
        session_name="target_first_sess",
        window_name="moved_pane_zero_win",
    )
    kept_window = first_session.new_window(
        window_name="target_first_win",
        attach=True,
    )
    kept_active_pane = kept_window.split(attach=True)
    assert kept_window.active_pane == kept_active_pane
    target_server.new_session(
        session_name="target_second_sess",
        window_name="target_second_win",
    )
    target_server.cmd(
        "move-window",
        "-s",
        "target_first_sess:moved_pane_zero_win",
        "-t",
        "target_second_sess:",
    )

    target_pane_zero = next(p for p in target_server.panes if p.pane_id == "%0")
    assert target_pane_zero.session_name == "target_second_sess"
    assert target_pane_zero.window_name == "moved_pane_zero_win"
    assert target_server.sessions[0].session_name == "target_first_sess"

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMUX", f"{outer_socket},123,0")
    assert outer_pane_zero.pane_id == "%0"
    monkeypatch.setenv("TMUX_PANE", "%0")
    monkeypatch.chdir(tmp_path)

    cli.cli(
        [
            "shell",
            f"-L{target_server.socket_name}",
            "-c",
            "print(session.name, window.name, pane.id)",
        ],
    )
    assert capsys.readouterr().out == (
        f"target_first_sess target_first_win {kept_active_pane.pane_id}\n"
    )

    cli.cli(
        [
            "shell",
            f"-L{target_server.socket_name}",
            "target_second_sess",
            "-c",
            "print(session.name, window.name)",
        ],
    )
    assert capsys.readouterr().out == "target_second_sess target_second_win\n"

    cli.cli(
        [
            "shell",
            "-c",
            "print(session.name, window.name, pane.id)",
        ],
    )
    assert capsys.readouterr().out == "outer_sess outer_win %0\n"


@pytest.mark.parametrize(
    ("target_kind", "expected_exc"),
    [
        ("dead_server", subprocess.CalledProcessError),
        ("missing_session", exc.SessionNotFound),
        ("missing_window", exc.WindowNotFound),
    ],
    ids=["dead_server", "missing_session", "missing_window"],
)
def test_shell_piped_stdout_with_tty_stdin_without_yes_raises(
    target_kind: str,
    expected_exc: type[subprocess.CalledProcessError | exc.TmuxpException],
    TestServer: ServerFactory,
    server: Server,
    session: Session,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Piped ``stdout`` with TTY ``stdin`` raises without prompting on ``stdout``."""
    assert server.socket_name is not None
    assert session.name is not None

    tty_stdin = io.StringIO("n\n")
    monkeypatch.setattr(tty_stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdin", tty_stdin)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(tmp_path)

    if target_kind == "dead_server":
        dead_server = TestServer()
        assert dead_server.socket_name is not None
        cli_args = [
            "shell",
            f"-L{dead_server.socket_name}",
            "-c",
            "print(session.name)",
        ]
    elif target_kind == "missing_session":
        cli_args = [
            "shell",
            f"-L{server.socket_name}",
            "piped_missing_sess",
            "-c",
            "print(session.name)",
        ]
    else:
        cli_args = [
            "shell",
            f"-L{server.socket_name}",
            session.name,
            "piped_missing_win",
            "-c",
            "print(window.name)",
        ]

    with pytest.raises(expected_exc):
        cli.cli(cli_args)

    captured = capsys.readouterr()
    assert captured.out == ""
