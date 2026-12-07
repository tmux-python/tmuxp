"""Build a tmux workspace through libtmux's experimental chain API.

``ChainWorkspaceBuilder`` is an alternative to
:class:`~tmuxp.workspace.builder.WorkspaceBuilder` that constructs the whole
window/pane tree with one
:class:`~libtmux._experimental.chain.ForwardPlan`, resolved over the minimum
number of tmux invocations instead of one subprocess per ``new-window`` /
``split-window``. Shell commands are delivered either readiness-aware (the
default, matching the classic builder) or batched into the plan.

This is experimental and depends on the pinned ``libtmux._experimental.chain``
worktree; do not ship to a release.
"""

from __future__ import annotations

import typing as t

from libtmux.pane import Pane
from libtmux.session import Session
from libtmux.window import Window

from tmuxp import exc
from tmuxp.util import run_before_script
from tmuxp.workspace.builder import (
    WorkspaceBuilder,
    get_default_columns,
    get_default_rows,
)
from tmuxp.workspace.builder.classic import _wait_for_pane_ready

_H_contra = t.TypeVar("_H_contra", contravariant=True)
_R_co = t.TypeVar("_R_co", covariant=True)
_T = t.TypeVar("_T")


class _WindowFacet(t.Protocol[_R_co]):
    def rename(self, name: str) -> _R_co: ...

    def set_option(self, key: str, value: str) -> _R_co: ...

    def select_layout(self, layout: str) -> _R_co: ...


class _HasWindowFacet(t.Protocol[_R_co]):
    @property
    def window(self) -> _WindowFacet[_R_co]: ...


class _PaneCmdFacet(t.Protocol[_R_co]):
    def send_keys(self, command: str, *, enter: bool) -> _R_co: ...


class _HasCmdFacet(t.Protocol[_R_co]):
    @property
    def cmd(self) -> _PaneCmdFacet[_R_co]: ...


class _WindowHandle(_HasWindowFacet[_R_co], t.Protocol[_R_co]):
    def do(self, fn: t.Callable[[_HasWindowFacet[_R_co]], _T], /) -> None: ...


class _PaneHandle(_HasCmdFacet[_R_co], t.Protocol[_R_co]):
    def split(
        self,
        *,
        start_directory: str | None = ...,
        shell: str | None = ...,
        environment: dict[str, str] | None = ...,
    ) -> _PaneHandle[_R_co]: ...

    def do(self, fn: t.Callable[[_HasCmdFacet[_R_co]], _T], /) -> None: ...


class _NewWindowHandle(_HasWindowFacet[_R_co], _HasCmdFacet[_R_co], t.Protocol[_R_co]):
    def split(
        self,
        *,
        start_directory: str | None = ...,
        shell: str | None = ...,
        environment: dict[str, str] | None = ...,
    ) -> _PaneHandle[_R_co]: ...

    @t.overload
    def do(self, fn: t.Callable[[_HasWindowFacet[_R_co]], _T], /) -> None: ...

    @t.overload
    def do(self, fn: t.Callable[[_HasCmdFacet[_R_co]], _T], /) -> None: ...


class _SessionSeed(t.Protocol[_R_co]):
    @property
    def initial_window(self) -> _WindowHandle[_R_co]: ...

    @property
    def initial_pane(self) -> _PaneHandle[_R_co]: ...

    def new_window(
        self,
        *,
        name: str | None = ...,
        start_directory: str | None = ...,
        environment: dict[str, str] | None = ...,
        window_shell: str | None = ...,
    ) -> _NewWindowHandle[_R_co]: ...


class _ServerPlanRunner(t.Protocol):
    def __init__(self, server: Server) -> None: ...


class _ForwardPlan(t.Protocol[_R_co]):
    @property
    def seed(self) -> _SessionSeed[_R_co]: ...

    def run_resolving(self, runner: _ServerPlanRunner) -> None: ...


class _ForwardPlanFactory(t.Protocol):
    def from_session(self, session: Session) -> _ForwardPlan[None]: ...


if t.TYPE_CHECKING:
    from libtmux.server import Server

    ForwardPlan: _ForwardPlanFactory | None
    ServerPlanRunner: type[_ServerPlanRunner] | None
    _HAVE_CHAIN: bool
else:
    try:
        from libtmux._experimental.chain import ForwardPlan, ServerPlanRunner

        _HAVE_CHAIN = True
    except ImportError:
        ForwardPlan = None
        ServerPlanRunner = None
        _HAVE_CHAIN = False


Decorate: t.TypeAlias = t.Callable[[_H_contra], _R_co]
SendKeysMode: t.TypeAlias = t.Literal["readiness", "batched"]

_CHAIN_UNAVAILABLE = (
    "ChainWorkspaceBuilder requires the libtmux experimental chain API "
    "(libtmux#685), not available in this libtmux build"
)


def _str_or_none(value: object) -> str | None:
    """Narrow a config value to a string or None."""
    return value if isinstance(value, str) else None


def _window_start_directory(window_config: dict[str, t.Any]) -> str | None:
    """Resolve a window's start_directory (window, or its first pane)."""
    panes = window_config.get("panes") or [{}]
    return _str_or_none(
        panes[0].get("start_directory", window_config.get("start_directory")),
    )


def _window_shell(window_config: dict[str, t.Any]) -> str | None:
    """Resolve a window's launch command (window_shell, or its first pane shell)."""
    panes = window_config.get("panes") or [{}]
    return _str_or_none(panes[0].get("shell") or window_config.get("window_shell"))


def _pane_start_directory(
    pane_config: dict[str, t.Any], window_config: dict[str, t.Any]
) -> str | None:
    """Resolve a pane's start_directory (pane, then window)."""
    return _str_or_none(
        pane_config.get("start_directory", window_config.get("start_directory")),
    )


def _pane_shell(
    pane_config: dict[str, t.Any], window_config: dict[str, t.Any]
) -> str | None:
    """Resolve a pane's launch command (pane shell, then window_shell)."""
    return _str_or_none(pane_config.get("shell", window_config.get("window_shell")))


def _environment(
    config: dict[str, t.Any], window_config: dict[str, t.Any]
) -> dict[str, str] | None:
    """Resolve environment for a pane/window (own, then window default)."""
    value = config.get("environment", window_config.get("environment"))
    if not isinstance(value, dict):
        return None
    return {str(key): str(val) for key, val in value.items()}


def _rename(name: str) -> Decorate[_HasWindowFacet[_R_co], _R_co]:
    """Return a decorate that renames a window."""

    def _apply(handle: _HasWindowFacet[_R_co]) -> _R_co:
        return handle.window.rename(name)

    return _apply


def _set_window_option(
    key: str,
    value: int | str | bool,
) -> Decorate[_HasWindowFacet[_R_co], _R_co]:
    """Return a decorate that sets one window option."""

    def _apply(handle: _HasWindowFacet[_R_co]) -> _R_co:
        return handle.window.set_option(key, str(value))

    return _apply


def _select_layout(layout: str) -> Decorate[_HasWindowFacet[_R_co], _R_co]:
    """Return a decorate that applies a window layout."""

    def _apply(handle: _HasWindowFacet[_R_co]) -> _R_co:
        return handle.window.select_layout(layout)

    return _apply


def _send_keys(
    command: str,
    *,
    enter: bool,
) -> Decorate[_HasCmdFacet[_R_co], _R_co]:
    """Return a decorate that sends keys into a pane (batched mode)."""

    def _apply(handle: _HasCmdFacet[_R_co]) -> _R_co:
        return handle.cmd.send_keys(command, enter=enter)

    return _apply


class ChainWorkspaceBuilder(WorkspaceBuilder):
    """A :class:`WorkspaceBuilder` that builds the tree via the chain API.

    The session, then every window and pane, is described in one
    :class:`~libtmux._experimental.chain.ForwardPlan` seeded from the live
    session (reusing the session's default window as window 1, so nothing is
    orphaned) and resolved in the fewest tmux invocations. Shell commands are
    delivered per ``send_keys_mode``.
    """

    def __init__(
        self,
        session_config: dict[str, t.Any],
        server: Server,
        plugins: list[t.Any] | None = None,
        on_progress: t.Callable[[str], None] | None = None,
        on_before_script: t.Callable[[], None] | None = None,
        on_script_output: t.Callable[[str], None] | None = None,
        on_build_event: t.Callable[[dict[str, t.Any]], None] | None = None,
        *,
        send_keys_mode: SendKeysMode = "readiness",
    ) -> None:
        super().__init__(
            session_config=session_config,
            server=server,
            plugins=plugins,
            on_progress=on_progress,
            on_before_script=on_before_script,
            on_script_output=on_script_output,
            on_build_event=on_build_event,
        )
        self.send_keys_mode: SendKeysMode = send_keys_mode

    def build(self, session: Session | None = None, append: bool = False) -> None:
        """Build the workspace, constructing the window/pane tree via the chain."""
        if not _HAVE_CHAIN or ForwardPlan is None or ServerPlanRunner is None:
            target = "chain"
            raise exc.WorkspaceBuilderImportError(target, reason=_CHAIN_UNAVAILABLE)

        session = self._chain_create_session(session)
        self._chain_setup_session(session)

        windows = self.session_config["windows"]
        plan = ForwardPlan.from_session(session)
        seed = plan.seed
        for index, window_config in enumerate(windows):
            first_window = index == 0 and not append
            self._plan_window(plan, seed, window_config, first_window=first_window)

        plan.run_resolving(ServerPlanRunner(self.server))
        self._finalize(session, windows, append=append)

    # -- session creation + setup ------------------------------------------
    def _chain_create_session(self, session: Session | None) -> Session:
        if session is not None:
            self._session = session
            return session
        if not self.server:
            msg = "ChainWorkspaceBuilder.build requires a server or a session"
            raise exc.TmuxpException(msg)

        start_directory = _str_or_none(self.session_config.get("start_directory"))
        session = self.server.new_session(
            session_name=self.session_config["session_name"],
            start_directory=start_directory,
            x=get_default_columns(),
            y=get_default_rows(),
        )
        assert session is not None
        self._session = session
        self.server = session.server
        return session

    def _chain_setup_session(self, session: Session) -> None:
        for plugin in self.plugins:
            plugin.before_workspace_builder(session)

        if "before_script" in self.session_config:
            cwd = self.session_config.get("start_directory")
            try:
                run_before_script(
                    self.session_config["before_script"],
                    cwd=cwd,
                    on_line=self.on_script_output,
                )
            except Exception:
                session.kill()
                raise

        for option, value in self.session_config.get("options", {}).items():
            session.set_option(option, value)
        for option, value in self.session_config.get("global_options", {}).items():
            session.set_option(option, value, global_=True)
        for key, value in self.session_config.get("environment", {}).items():
            session.set_environment(key, value)

    # -- plan the window/pane tree -----------------------------------------
    def _plan_window(
        self,
        plan: _ForwardPlan[_R_co],
        seed: _SessionSeed[_R_co],
        window_config: dict[str, t.Any],
        *,
        first_window: bool,
    ) -> None:
        _ = plan
        name = _str_or_none(window_config.get("window_name"))
        window: _WindowHandle[_R_co]
        first_pane: _PaneHandle[_R_co]
        if first_window:
            window = seed.initial_window
            first_pane = seed.initial_pane
            if name:
                window.do(_rename(name))
        else:
            created = seed.new_window(
                name=name,
                start_directory=_window_start_directory(window_config),
                environment=_environment(window_config, window_config),
                window_shell=_window_shell(window_config),
            )
            window = created
            first_pane = created

        for key, value in window_config.get("options", {}).items():
            window.do(_set_window_option(key, value))

        panes = window_config["panes"]
        pane_handles: list[_PaneHandle[_R_co]] = [first_pane]
        previous = first_pane
        for pane_config in panes[1:]:
            handle = previous.split(
                start_directory=_pane_start_directory(pane_config, window_config),
                shell=_pane_shell(pane_config, window_config),
                environment=_environment(pane_config, window_config),
            )
            pane_handles.append(handle)
            previous = handle

        if "layout" in window_config:
            window.do(_select_layout(window_config["layout"]))

        if self.send_keys_mode == "batched":
            for handle, pane_config in zip(pane_handles, panes, strict=False):
                self._plan_pane_keys(handle, pane_config)

    def _plan_pane_keys(
        self,
        handle: _PaneHandle[_R_co],
        pane_config: dict[str, t.Any],
    ) -> None:
        enter = pane_config.get("enter", True)
        for command in pane_config.get("shell_command", []):
            handle.do(_send_keys(command["cmd"], enter=command.get("enter", enter)))

    # -- recover objects + deliver commands + focus ------------------------
    def _finalize(
        self, session: Session, windows: list[dict[str, t.Any]], *, append: bool
    ) -> None:
        session.refresh()
        # Windows in index order == config creation order (default window first,
        # new windows appended); same for a window's panes.
        built = (
            list(session.windows)[-len(windows) :] if append else list(session.windows)
        )

        focus_window: Window | None = None
        for window, window_config in zip(built, windows, strict=False):
            window.refresh()
            for plugin in self.plugins:
                plugin.on_window_create(window)

            focus_pane: Pane | None = None
            for pane, pane_config in zip(
                window.panes, window_config["panes"], strict=False
            ):
                if self.send_keys_mode == "readiness":
                    self._send_pane_commands(pane, pane_config, window_config)
                if pane_config.get("focus"):
                    focus_pane = pane

            self.config_after_window(window, window_config)
            for plugin in self.plugins:
                plugin.after_window_finished(window)
            if focus_pane is not None:
                focus_pane.select()
            if window_config.get("focus"):
                focus_window = window

        if focus_window is not None:
            focus_window.select()

    def _send_pane_commands(
        self,
        pane: Pane,
        pane_config: dict[str, t.Any],
        window_config: dict[str, t.Any],
    ) -> None:
        """Deliver a pane's shell commands readiness-aware (classic semantics)."""
        if _pane_shell(pane_config, window_config) is None:
            _wait_for_pane_ready(pane)

        if "suppress_history" in pane_config:
            suppress = pane_config["suppress_history"]
        else:
            suppress = window_config.get("suppress_history", True)

        enter = pane_config.get("enter", True)
        for command in pane_config.get("shell_command", []):
            pane.send_keys(
                command["cmd"],
                suppress_history=command.get("suppress_history", suppress),
                enter=command.get("enter", enter),
            )
