"""Utility and helper methods for tmuxp."""

from __future__ import annotations

import importlib
import logging
import os
import pathlib
import typing as t

logger = logging.getLogger(__name__)

if t.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from types import ModuleType
    from typing import NotRequired, TypeAlias

    from libtmux.pane import Pane
    from libtmux.server import Server
    from libtmux.session import Session
    from libtmux.window import Window
    from ptpython.python_input import PythonInput
    from ptpython.repl import PythonRepl
    from typing_extensions import TypedDict, Unpack

    CLIShellLiteral: TypeAlias = t.Literal[
        "best",
        "pdb",
        "code",
        "ptipython",
        "ptpython",
        "ipython",
        "bpython",
    ]

    class LaunchOptionalImports(TypedDict):
        """tmuxp shell optional imports.

        The live tmux objects a caller can hand to the shell launchers. A key
        left out is bound to ``None`` in the shell namespace by
        :func:`get_launch_args`.

        Attributes
        ----------
        server : NotRequired[Server]
            Server the shell is attached to.
        session : NotRequired[Session]
            Session the shell is attached to.
        window : NotRequired[Window]
            Window the shell is attached to.
        pane : NotRequired[Pane]
            Pane the shell is attached to.
        """

        server: NotRequired[Server]
        session: NotRequired[Session]
        window: NotRequired[Window]
        pane: NotRequired[Pane]

    class LaunchImports(t.TypedDict):
        """tmuxp shell launch import mapping.

        The namespace pre-populated in the interactive shell: the libtmux
        classes plus whichever live tmux objects the caller supplied.

        Attributes
        ----------
        libtmux : ModuleType
            The :mod:`libtmux` module itself.
        Server : type[Server]
            The :class:`libtmux.Server` class, for constructing new servers.
        Session : type[Session]
            The :class:`libtmux.Session` class, for constructing new sessions.
        Window : type[Window]
            The :class:`libtmux.Window` class, for constructing new windows.
        Pane : type[Pane]
            The :class:`libtmux.Pane` class, for constructing new panes.
        server : Server | None
            Server the shell is attached to, ``None`` when not supplied.
        session : Session | None
            Session the shell is attached to, ``None`` when not supplied.
        window : Window | None
            Window the shell is attached to, ``None`` when not supplied.
        pane : Pane | None
            Pane the shell is attached to, ``None`` when not supplied.
        """

        libtmux: ModuleType
        Server: type[Server]
        Session: type[Session]
        Window: type[Window]
        Pane: type[Pane]
        server: Server | None
        session: Session | None
        window: Window | None
        pane: Pane | None


_Value = t.TypeVar("_Value")


class _IPShell(t.Protocol):
    def mainloop(self) -> None: ...


@t.runtime_checkable
class _LegacyIPython(t.Protocol):
    def IPShell(self, *, argv: list[str], user_ns: LaunchImports) -> _IPShell: ...


@t.runtime_checkable
class _ShellConfig(t.Protocol):
    def run_config(self, repl: PythonInput, /) -> None: ...


@t.runtime_checkable
class _LegacyRepl(_ShellConfig, t.Protocol):
    def embed(
        self,
        namespace: dict[str, _Value],
        /,
        *,
        history_filename: str,
        vi_mode: bool,
        configure: Callable[[PythonRepl], None],
    ) -> None: ...


@t.runtime_checkable
class _LegacyPtIPython(t.Protocol):
    def embed(
        self,
        *,
        user_ns: LaunchImports,
        history_filename: str,
        vi_mode: bool,
        configure: Callable[[PythonRepl], None],
    ) -> None: ...


_ModuleAPI = t.TypeVar("_ModuleAPI")


def _shell_module(name: str, api: type[_ModuleAPI]) -> _ModuleAPI:
    """Load an optional shell module and check its required entry points."""
    module = importlib.import_module(name)
    if isinstance(module, api):
        return module
    msg = f"{name} does not provide the expected shell interface"
    raise ImportError(msg)


def has_ipython() -> bool:
    """Return True if ipython is installed."""
    try:
        from IPython import start_ipython  # NOQA: F401
    except ImportError:
        try:
            _shell_module("IPython.Shell", _LegacyIPython)
        except ImportError:
            return False

    return True


def has_ptpython() -> bool:
    """Return True if ptpython is installed."""
    try:
        _shell_module("ptpython.repl", _LegacyRepl)
    except ImportError:
        try:
            _shell_module("prompt_toolkit.contrib.repl", _LegacyRepl)
        except ImportError:
            return False

    return True


def has_ptipython() -> bool:
    """Return True if ptpython + ipython are both installed."""
    try:
        _shell_module("ptpython.ipython", _LegacyPtIPython)
        _shell_module("ptpython.repl", _ShellConfig)
    except ImportError:
        try:
            _shell_module("prompt_toolkit.contrib.ipython", _LegacyPtIPython)
            _shell_module("prompt_toolkit.contrib.repl", _ShellConfig)
        except ImportError:
            return False

    return True


def has_bpython() -> bool:
    """Return True if bpython is installed."""
    try:
        from bpython import embed  # NOQA: F401
    except ImportError:
        return False
    return True


def detect_best_shell() -> CLIShellLiteral:
    """Return the best, most feature-rich shell available."""
    if has_ptipython():
        shell: CLIShellLiteral = "ptipython"
    elif has_ptpython():
        shell = "ptpython"
    elif has_ipython():
        shell = "ipython"
    elif has_bpython():
        shell = "bpython"
    else:
        shell = "code"
    logger.debug("detected shell: %s", shell)
    return shell


def get_bpython(
    options: LaunchOptionalImports,
    extra_args: dict[str, t.Any] | None = None,
) -> Callable[[], None]:
    """Return bpython shell."""
    if extra_args is None:
        extra_args = {}

    from bpython import embed

    def launch_bpython() -> None:
        imported_objects = get_launch_args(**options)
        kwargs = {}
        if extra_args:
            kwargs["args"] = extra_args
        embed(imported_objects, **kwargs)

    return launch_bpython


def get_ipython_arguments() -> list[str]:
    """Return ipython shell args via ``IPYTHON_ARGUMENTS`` environment variables."""
    ipython_args = "IPYTHON_ARGUMENTS"
    return os.environ.get(ipython_args, "").split()


def get_ipython(
    options: LaunchOptionalImports,
    **extra_args: dict[str, t.Any],
) -> Callable[[], None]:
    """Return ipython shell."""
    try:
        from IPython import start_ipython

        def launch_ipython() -> None:
            imported_objects = get_launch_args(**options)
            ipython_arguments = extra_args or get_ipython_arguments()
            start_ipython(argv=ipython_arguments, user_ns=imported_objects)

        return launch_ipython  # NOQA: TRY300
    except ImportError:
        # IPython < 0.11
        # Explicitly pass an empty list as arguments, because otherwise
        # IPython would use sys.argv from this script.
        # Notebook not supported for IPython < 0.11.
        legacy = _shell_module("IPython.Shell", _LegacyIPython)

        def launch_ipython() -> None:
            imported_objects = get_launch_args(**options)
            shell = legacy.IPShell(argv=[], user_ns=imported_objects)
            shell.mainloop()

        return launch_ipython


def get_ptpython(
    options: LaunchOptionalImports, vi_mode: bool = False
) -> Callable[[], None]:
    """Return ptpython shell."""
    try:
        from ptpython.repl import embed, run_config
    except ImportError:
        legacy = _shell_module("prompt_toolkit.contrib.repl", _LegacyRepl)
        embed = legacy.embed
        run_config = legacy.run_config

    def launch_ptpython() -> None:
        imported_objects = get_launch_args(**options)
        history_filename = str(pathlib.Path("~/.ptpython_history").expanduser())
        embed(
            dict(imported_objects),
            history_filename=history_filename,
            vi_mode=vi_mode,
            configure=run_config,
        )

    return launch_ptpython


def get_ptipython(
    options: LaunchOptionalImports, vi_mode: bool = False
) -> Callable[[], None]:
    """Based on django-extensions.

    Run renamed to launch, get_imported_objects renamed to get_launch_args
    """
    try:
        from ptpython.ipython import embed
        from ptpython.repl import run_config
    except ImportError:
        # prompt_toolkit < v0.27
        embed = _shell_module("prompt_toolkit.contrib.ipython", _LegacyPtIPython).embed
        run_config = _shell_module(
            "prompt_toolkit.contrib.repl", _ShellConfig
        ).run_config

    def launch_ptipython() -> None:
        imported_objects = get_launch_args(**options)
        history_filename = str(pathlib.Path("~/.ptpython_history").expanduser())
        embed(
            user_ns=imported_objects,
            history_filename=history_filename,
            vi_mode=vi_mode,
            configure=run_config,
        )

    return launch_ptipython


def get_launch_args(**kwargs: Unpack[LaunchOptionalImports]) -> LaunchImports:
    """Return tmuxp shell launch arguments, counting for overrides."""
    import libtmux
    from libtmux.pane import Pane
    from libtmux.server import Server
    from libtmux.session import Session
    from libtmux.window import Window

    return {
        "libtmux": libtmux,
        "Server": Server,
        "Session": Session,
        "Window": Window,
        "Pane": Pane,
        "server": kwargs.get("server"),
        "session": kwargs.get("session"),
        "window": kwargs.get("window"),
        "pane": kwargs.get("pane"),
    }


def get_code(
    use_pythonrc: bool, imported_objects: Mapping[str, _Value]
) -> Callable[[], None]:
    """Launch basic python shell via :mod:`code`."""
    import code

    namespace = (
        imported_objects
        if isinstance(imported_objects, dict)
        else dict(imported_objects)
    )

    try:
        # Try activating rlcompleter, because it's handy.
        import readline
    except ImportError:
        pass
    else:
        # We don't have to wrap the following import in a 'try', because
        # we already know 'readline' was imported successfully.
        import rlcompleter

        readline.set_completer(
            rlcompleter.Completer(
                namespace,
            ).complete,
        )
        # Enable tab completion on systems using libedit (e.g. macOS).
        # These lines are copied from Lib/site.py on Python 3.4.
        readline_doc = getattr(readline, "__doc__", "")
        if readline_doc is not None and "libedit" in readline_doc:
            readline.parse_and_bind("bind ^I rl_complete")
        else:
            readline.parse_and_bind("tab:complete")

    # We want to honor both $PYTHONSTARTUP and .pythonrc.py, so follow system
    # conventions and get $PYTHONSTARTUP first then .pythonrc.py.
    if use_pythonrc:
        PYTHONSTARTUP = os.environ.get("PYTHONSTARTUP")
        for pythonrc in {
            *([pathlib.Path(PYTHONSTARTUP)] if PYTHONSTARTUP is not None else []),
            pathlib.Path("~/.pythonrc.py").expanduser(),
        }:
            if not pythonrc:
                continue
            if not pythonrc.is_file():
                continue
            with pythonrc.open() as handle:
                pythonrc_code = handle.read()
            # Match the behavior of the cpython shell where an error in
            # PYTHONSTARTUP prints an exception and continues.
            exec(
                compile(pythonrc_code, pythonrc, "exec"),
                namespace,
            )

    def launch_code() -> None:
        code.interact(local=namespace)

    return launch_code


def launch(
    shell: CLIShellLiteral | None = "best",
    use_pythonrc: bool = False,
    use_vi_mode: bool = False,
    **kwargs: Unpack[LaunchOptionalImports],
) -> None:
    """Launch interactive libtmux shell for tmuxp shell."""
    # Also allowing passing shell='code' to force using code.interact
    imported_objects = get_launch_args(**kwargs)

    if shell == "best":
        shell = detect_best_shell()

    if shell == "ptipython":
        launch = get_ptipython(options=kwargs, vi_mode=use_vi_mode)
    elif shell == "ptpython":
        launch = get_ptpython(options=kwargs, vi_mode=use_vi_mode)
    elif shell == "ipython":
        launch = get_ipython(options=kwargs)
    elif shell == "bpython":
        launch = get_bpython(options=kwargs)
    else:
        launch = get_code(use_pythonrc=use_pythonrc, imported_objects=imported_objects)

    launch()
