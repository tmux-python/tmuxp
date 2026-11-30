"""Create a tmux workspace from a workspace :class:`dict`."""

from __future__ import annotations

import logging
import os
import shutil
import time
import typing as t

from libtmux._internal.query_list import ObjectDoesNotExist
from libtmux.pane import Pane
from libtmux.server import Server
from libtmux.session import Session
from libtmux.window import Window

from tmuxp import exc
from tmuxp.log import TmuxpLoggerAdapter
from tmuxp.util import get_current_pane, run_before_script
from tmuxp.workspace.options import (
    PaneReadiness,
    WorkspaceBuilderOptions,
    resolve_session_shell,
    shell_is_zsh,
)

if t.TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from tmuxp.types import StrPath

    class _SessionOptions(t.TypedDict, total=False):
        start_directory: StrPath
        x: int
        y: int


logger = logging.getLogger(__name__)


def _wait_for_pane_ready(
    pane: Pane,
    timeout: float = 2.0,
    interval: float = 0.05,
) -> bool:
    """Wait for pane shell to draw its prompt.

    Polls the pane's cursor position until it moves from origin (0, 0),
    indicating the shell has finished initializing and drawn its prompt.

    Parameters
    ----------
    pane : :class:`libtmux.Pane`
        pane to wait for
    timeout : float
        maximum seconds to wait before giving up
    interval : float
        seconds between polling attempts

    Returns
    -------
    bool
        True if pane became ready, False on timeout or error

    Examples
    --------
    >>> pane = session.active_window.active_pane

    Wait for the shell to be ready:

    >>> _wait_for_pane_ready(pane, timeout=5.0)
    True
    """
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            pane.refresh()
        except Exception:
            logger.debug(
                "pane refresh failed during readiness check",
                exc_info=True,
                extra={"tmux_pane": str(pane.pane_id)},
            )
            return False
        if pane.cursor_x != "0" or pane.cursor_y != "0":
            logger.debug(
                "pane ready, cursor moved from origin",
                extra={"tmux_pane": str(pane.pane_id)},
            )
            return True
        time.sleep(interval)
    logger.debug(
        "pane readiness check timed out after %.1f seconds",
        timeout,
        extra={"tmux_pane": str(pane.pane_id)},
    )
    return False


COLUMNS_FALLBACK = 80


def get_default_columns() -> int:
    """Return default session column size use when building new tmux sessions."""
    return int(
        os.getenv(
            "TMUXP_DEFAULT_COLUMNS",
            os.getenv("COLUMNS", str(COLUMNS_FALLBACK)),
        ),
    )


ROWS_FALLBACK = int(os.getenv("TMUXP_DEFAULT_ROWS", os.getenv("ROWS", "24")))


def get_default_rows() -> int:
    """Return default session row size use when building new tmux sessions."""
    return int(
        os.getenv("TMUXP_DEFAULT_ROWS", os.getenv("ROWS", str(ROWS_FALLBACK))),
    )


class _RawShellCommandDict(t.TypedDict, total=False):
    cmd: str
    enter: bool
    sleep_before: float
    sleep_after: float


class _ShellCommandConfig(t.TypedDict, total=False):
    cmd: t.Required[str]
    enter: bool
    sleep_before: float
    sleep_after: float


_RawShellCommandEntry: t.TypeAlias = str | _RawShellCommandDict | None
_RawShellCommands: t.TypeAlias = (
    str | _RawShellCommandDict | list[_RawShellCommandEntry] | None
)


class _PaneOptionsConfig(t.TypedDict, total=False):
    start_directory: StrPath
    shell: str
    environment: dict[str, str]
    suppress_history: bool
    enter: bool
    sleep_before: float
    sleep_after: float
    focus: bool | str


class _RawPaneConfigDict(_PaneOptionsConfig, total=False):
    shell_command: _RawShellCommands


class _MixedPaneCommandDict(_PaneOptionsConfig):
    cmd: t.Required[str]


class _NormalizedPaneConfig(_PaneOptionsConfig):
    shell_command: list[_ShellCommandConfig]


_RawPaneConfig: t.TypeAlias = (
    str
    | list[_RawShellCommandEntry]
    | _RawShellCommandDict
    | _MixedPaneCommandDict
    | _RawPaneConfigDict
    | None
)

_COMMAND_KEYS = frozenset({"cmd", "enter", "sleep_before", "sleep_after"})


def _normalize_shell_command_dict(
    entry: Mapping[str, object],
) -> _ShellCommandConfig:
    """Validate and shallow-copy a single ``shell_command`` mapping."""
    if "cmd" not in entry:
        msg = "shell_command dict entries must include a 'cmd' key"
        raise ValueError(msg)
    raw_cmd = entry["cmd"]
    if not isinstance(raw_cmd, str):
        msg = f"shell_command 'cmd' must be str, got {type(raw_cmd).__name__}"
        raise TypeError(msg)
    command: _ShellCommandConfig = {"cmd": raw_cmd}
    if "enter" in entry and isinstance(entry["enter"], bool):
        command["enter"] = entry["enter"]
    if (
        "sleep_before" in entry
        and not isinstance(entry["sleep_before"], bool)
        and isinstance(entry["sleep_before"], (int, float))
    ):
        command["sleep_before"] = entry["sleep_before"]
    if (
        "sleep_after" in entry
        and not isinstance(entry["sleep_after"], bool)
        and isinstance(entry["sleep_after"], (int, float))
    ):
        command["sleep_after"] = entry["sleep_after"]
    return command


def _normalize_shell_commands(
    raw_cmds: object,
) -> list[_ShellCommandConfig]:
    """Normalize ``shell_command`` shorthand forms into command mappings.

    Returns a new list without mutating ``raw_cmds`` or expanding shell
    variables. Raises :exc:`ValueError` when a command mapping omits ``"cmd"``,
    and :exc:`TypeError` when ``raw_cmds``, a list entry, or ``"cmd"`` has an
    unsupported type.
    """
    if raw_cmds is None:
        return []
    if isinstance(raw_cmds, str):
        if raw_cmds in ("blank", "pane"):
            return []
        return [{"cmd": raw_cmds}]
    if isinstance(raw_cmds, dict):
        return [_normalize_shell_command_dict(raw_cmds)] if raw_cmds else []
    if isinstance(raw_cmds, list):
        if len(raw_cmds) == 1 and (
            raw_cmds[0] is None or raw_cmds[0] in ("blank", "pane")
        ):
            return []
        commands: list[_ShellCommandConfig] = []
        for item in raw_cmds:
            if isinstance(item, str):
                commands.append({"cmd": item})
            elif isinstance(item, dict):
                commands.append(_normalize_shell_command_dict(item))
            else:
                msg = (
                    "shell_command entries must be str or dict, "
                    f"got {type(item).__name__}"
                )
                raise TypeError(msg)
        return commands
    msg = (
        f"shell_command must be str, list, dict, or None, got {type(raw_cmds).__name__}"
    )
    raise TypeError(msg)


def _normalize_pane_config(raw_pane: _RawPaneConfig) -> _NormalizedPaneConfig:
    """Normalize a single pane entry into a pane configuration mapping.

    Returns a new mapping without mutating ``raw_pane`` or expanding shell
    variables. Raises :exc:`TypeError` or :exc:`ValueError` when ``raw_pane``
    or its ``shell_command`` entry is invalid.
    """
    if raw_pane is None:
        return {"shell_command": []}
    if isinstance(raw_pane, str):
        if raw_pane in ("blank", "pane"):
            return {"shell_command": []}
        return {"shell_command": [{"cmd": raw_pane}]}
    if isinstance(raw_pane, list):
        return {"shell_command": _normalize_shell_commands(raw_pane)}
    if isinstance(raw_pane, dict):
        if "cmd" in raw_pane and "shell_command" not in raw_pane:
            pane_part = {k: v for k, v in raw_pane.items() if k not in _COMMAND_KEYS}
            return {
                **pane_part,
                "shell_command": [_normalize_shell_command_dict(raw_pane)],
            }
        pane_part = {k: v for k, v in raw_pane.items() if k != "shell_command"}
        commands = _normalize_shell_commands(raw_pane.get("shell_command", []))
        return {**pane_part, "shell_command": commands}
    msg = (
        "pane configuration must be str, list, dict, or None, "
        f"got {type(raw_pane).__name__}"
    )
    raise TypeError(msg)


def _normalize_window_panes(
    raw_panes: list[_RawPaneConfig] | None,
) -> list[_NormalizedPaneConfig]:
    """Normalize a window's ``panes`` entry into pane configuration mappings.

    Treats an absent or empty ``panes`` list as a single blank pane without
    mutating ``raw_panes``. Raises :exc:`TypeError` or :exc:`ValueError` when
    ``raw_panes`` or any pane entry is invalid.
    """
    if raw_panes is None:
        return [{"shell_command": []}]
    if not isinstance(raw_panes, list):
        msg = f"panes must be list or None, got {type(raw_panes).__name__}"
        raise TypeError(msg)
    if not raw_panes:
        return [{"shell_command": []}]
    return [_normalize_pane_config(raw_pane) for raw_pane in raw_panes]


class _RawWindowConfigDict(t.TypedDict, total=False):
    window_name: str
    window_index: int | str | None
    start_directory: StrPath
    window_shell: str
    layout: str
    focus: bool | str
    options: dict[str, str | int | bool]
    options_after: dict[str, str | int | bool]
    environment: dict[str, str]
    suppress_history: bool
    panes: list[_RawPaneConfig] | None


def _normalize_session_windows(
    raw_windows: list[_RawWindowConfigDict | None] | None,
) -> list[_RawWindowConfigDict]:
    """Normalize ``session_config['windows']`` without mutating input.

    Treats an omitted or ``None`` ``windows`` entry as a single blank window,
    preserves an explicit empty list ``[]``, and replaces ``None`` list entries
    with single-blank-pane window mappings.
    """
    if raw_windows is None:
        return [{"panes": [{"shell_command": []}]}]
    if not isinstance(raw_windows, list):
        msg = f"windows must be list or None, got {type(raw_windows).__name__}"
        raise TypeError(msg)
    normalized: list[_RawWindowConfigDict] = []
    for raw_window in raw_windows:
        if raw_window is None:
            normalized.append({"panes": [{"shell_command": []}]})
        elif isinstance(raw_window, dict):
            normalized.append(raw_window)
        else:
            msg = (
                "window configuration must be dict or None, "
                f"got {type(raw_window).__name__}"
            )
            raise TypeError(msg)
    return normalized


class ClassicWorkspaceBuilder:
    """Load workspace from workspace :class:`dict` object.

    Build tmux workspace from a configuration. Creates and names windows, sets options,
    splits windows into panes.

    Examples
    --------
    >>> import yaml

    >>> session_config = yaml.load('''
    ...     session_name: sample workspace
    ...     start_directory: '~'
    ...     windows:
    ...     - window_name: editor
    ...       layout: main-vertical
    ...       panes:
    ...       - shell_command:
    ...         - cmd: vim
    ...       - shell_command:
    ...         - cmd: echo "hey"
    ...
    ...     - window_name: logging
    ...       panes:
    ...       - shell_command:
    ...         - cmd: tail | echo 'hi'
    ...
    ...     - window_name: test
    ...       panes:
    ...       - shell_command:
    ...         - cmd: htop
    ... ''', Loader=yaml.Loader)

    >>> builder = ClassicWorkspaceBuilder(session_config=session_config, server=server)

    **New session:**

    >>> builder.build()

    >>> new_session = builder.session

    >>> new_session.name == 'sample workspace'
    True

    >>> len(new_session.windows)
    3

    >>> sorted([window.name for window in new_session.windows])
    ['editor', 'logging', 'test']

    **Existing session:**

    >>> len(session.windows)
    1

    >>> builder.build(session=session)

    _Caveat:_ Preserves old session name:

    >>> session.name == 'sample workspace'
    False

    >>> len(session.windows)
    3

    >>> sorted([window.name for window in session.windows])
    ['editor', 'logging', 'test']

    **Progress callback:**

    >>> calls: list[str] = []
    >>> progress_cfg = {
    ...     "session_name": "progress-demo",
    ...     "windows": [{"window_name": "main", "panes": [{"shell_command": []}]}],
    ... }
    >>> builder = ClassicWorkspaceBuilder(
    ...     session_config=progress_cfg,
    ...     server=server,
    ...     on_progress=calls.append,
    ... )
    >>> builder.build()
    >>> "Workspace built" in calls
    True

    **Before-script hook:**

    >>> hook_calls: list[bool] = []
    >>> no_script_cfg = {
    ...     "session_name": "hook-demo",
    ...     "windows": [{"window_name": "main", "panes": [{"shell_command": []}]}],
    ... }
    >>> builder = ClassicWorkspaceBuilder(
    ...     session_config=no_script_cfg,
    ...     server=server,
    ...     on_before_script=lambda: hook_calls.append(True),
    ... )
    >>> builder.build()
    >>> hook_calls  # no before_script in config, callback not fired
    []

    **Script output hook:**

    >>> script_lines: list[str] = []
    >>> no_script_cfg2 = {
    ...     "session_name": "script-output-demo",
    ...     "windows": [{"window_name": "main", "panes": [{"shell_command": []}]}],
    ... }
    >>> builder = ClassicWorkspaceBuilder(
    ...     session_config=no_script_cfg2,
    ...     server=server,
    ...     on_script_output=script_lines.append,
    ... )
    >>> builder.build()
    >>> script_lines  # no before_script in config, callback not fired
    []

    **Build events hook:**

    >>> events: list[dict] = []
    >>> event_cfg = {
    ...     "session_name": "events-demo",
    ...     "windows": [{"window_name": "main", "panes": [{"shell_command": []}]}],
    ... }
    >>> builder = ClassicWorkspaceBuilder(
    ...     session_config=event_cfg,
    ...     server=server,
    ...     on_build_event=events.append,
    ... )
    >>> builder.build()
    >>> [e["event"] for e in events]
    ['session_created', 'window_started', 'pane_creating',
     'window_done', 'workspace_built']
    >>> next(e for e in events if e["event"] == "session_created")["session_pane_total"]
    1

    **Build events with before_script:**

    ``before_script_started`` fires before the script runs;
    ``before_script_done`` fires in ``finally`` (success or failure).

    >>> script_events: list[dict] = []
    >>> script_event_cfg = {
    ...     "session_name": "script-events-demo",
    ...     "before_script": "echo hello",
    ...     "windows": [{"window_name": "main", "panes": [{"shell_command": []}]}],
    ... }
    >>> builder = ClassicWorkspaceBuilder(
    ...     session_config=script_event_cfg,
    ...     server=server,
    ...     on_build_event=script_events.append,
    ... )
    >>> builder.build()
    >>> event_names = [e["event"] for e in script_events]
    >>> "before_script_started" in event_names
    True
    >>> "before_script_done" in event_names
    True
    >>> bs_start = event_names.index("before_script_started")
    >>> bs_done = event_names.index("before_script_done")
    >>> win_start = event_names.index("window_started")
    >>> bs_start < bs_done < win_start
    True

    **Unexpanded shorthand workspace:**

    ``panes`` and ``shell_command`` shorthands build directly without calling
    :func:`~tmuxp.workspace.loader.expand`, leaving ``session_config``
    unmutated:

    >>> shorthand_cfg = {
    ...     "session_name": "shorthand-demo",
    ...     "windows": [
    ...         {
    ...             "window_name": "work",
    ...             "layout": "tiled",
    ...             "panes": [
    ...                 "pane",
    ...                 "echo ready",
    ...                 {"shell_command": ["pwd", "echo done"]},
    ...                 {"shell_command": "echo inline"},
    ...             ],
    ...         },
    ...         {"window_name": "scratch"},
    ...     ],
    ... }
    >>> builder = ClassicWorkspaceBuilder(
    ...     session_config=shorthand_cfg,
    ...     server=server,
    ... )
    >>> builder.build()
    >>> [len(w.panes) for w in builder.session.windows]
    [4, 1]
    >>> shorthand_cfg["windows"][0]["panes"][0]
    'pane'

    **Rebuilding a frozen session:**

    Dictionaries from :func:`~tmuxp.workspace.freezer.freeze` and
    :func:`~tmuxp.workspace.freezer.inline` pass straight into
    ``ClassicWorkspaceBuilder``:

    >>> from tmuxp.workspace.freezer import freeze, inline
    >>> frozen_cfg = inline(freeze(builder.session))
    >>> frozen_cfg["session_name"] = "rebuilt-demo"
    >>> rebuilt = ClassicWorkspaceBuilder(
    ...     session_config=frozen_cfg,
    ...     server=server,
    ... )
    >>> rebuilt.build()
    >>> [w.name for w in rebuilt.session.windows]
    ['work', 'scratch']

    Notes
    -----
    ``ClassicWorkspaceBuilder`` normalizes omitted or ``None`` ``windows``,
    ``None`` window items, window ``panes``, and pane ``shell_command``
    shorthands (``None``, ``"blank"``, ``"pane"``, command strings, command
    lists, single-string or mapping ``shell_command`` values, and omitted or
    empty ``panes``) without mutating ``session_config`` or expanding host shell
    variables (``~``, ``${VAR}``).

    When loading a workspace file from disk, run the full loader pipeline
    before constructing ``ClassicWorkspaceBuilder``:

    1. Parse YAML or JSON with
       :meth:`tmuxp._internal.config_reader.ConfigReader._from_file`.
    2. Expand ``~``, ``${VAR}``, and relative paths against the workspace
       file's directory with :func:`tmuxp.workspace.loader.expand`.
    3. Propagate ``shell_command_before``, ``start_directory``, and
       ``suppress_history`` across session, window, and pane scopes with
       :func:`tmuxp.workspace.loader.trickle`.
    """

    server: Server
    _session: Session | None
    session_name: str
    on_progress: t.Callable[[str], None] | None
    on_before_script: t.Callable[[], None] | None
    on_script_output: t.Callable[[str], None] | None
    on_build_event: t.Callable[[dict[str, t.Any]], None] | None
    _builder_options: WorkspaceBuilderOptions
    _pane_readiness_wait: bool
    _normalized_windows: list[_RawWindowConfigDict] | None
    _normalized_panes_by_window: dict[int, list[_NormalizedPaneConfig]]

    def __init__(
        self,
        session_config: dict[str, t.Any],
        server: Server,
        plugins: list[t.Any] | None = None,
        on_progress: t.Callable[[str], None] | None = None,
        on_before_script: t.Callable[[], None] | None = None,
        on_script_output: t.Callable[[str], None] | None = None,
        on_build_event: t.Callable[[dict[str, t.Any]], None] | None = None,
    ) -> None:
        """Initialize workspace loading.

        Parameters
        ----------
        session_config : dict
            Session configuration mapping; ``windows`` may be a :class:`list`,
            ``None``, or omitted (defaulting to one blank window).

        plugins : list
            plugins to be used for this session

        server : :class:`libtmux.Server`
            tmux server to build session in

        on_progress : callable, optional
            callback for progress updates during building

        on_before_script : callable, optional
            called just before ``before_script`` runs; use to clear the terminal
            (e.g. stop a spinner) so script output is not interleaved

        on_script_output : callable, optional
            called with each output line from ``before_script`` subprocess; when
            set, raw TTY tee is suppressed so the caller can route lines to a
            live panel instead

        on_build_event : callable, optional
            called with a dict event at each structural build milestone (session
            created, window started/done, pane creating, workspace built); used
            by the CLI to render a live session tree

        Notes
        -----
        TODO: Initialize :class:`libtmux.Session` from here, in
        ``self.session``.
        """
        if plugins is None:
            plugins = []
        if not session_config:
            raise exc.EmptyWorkspaceException

        # validation.validate_schema(session_config)

        assert isinstance(server, Server)
        self.server = server

        self.session_config = session_config
        self.plugins = plugins
        self.on_progress = on_progress
        self.on_before_script = on_before_script
        self.on_script_output = on_script_output
        self.on_build_event = on_build_event

        # Builder-behavior catalog (e.g. pane readiness). Parsed eagerly so an
        # invalid value fails fast; the readiness decision itself needs a live
        # session and is resolved in build().
        self._builder_options = WorkspaceBuilderOptions.from_config(session_config)
        # Safe default for direct iter_create_panes() use that bypasses build();
        # build() replaces this with the policy-resolved value.
        self._pane_readiness_wait = True
        self._normalized_windows = None
        self._normalized_panes_by_window = {}
        self._session = None

        if self.server is not None and self.session_exists(
            session_name=self.session_config["session_name"],
        ):
            try:
                session = self.server.sessions.get(
                    session_name=self.session_config["session_name"],
                )
                assert session is not None
                self._session = session
            except ObjectDoesNotExist:
                pass

    @property
    def session(self) -> Session:
        """Return tmux session using in workspace builder session."""
        if self._session is None:
            raise exc.SessionMissingWorkspaceException
        return self._session

    def session_exists(self, session_name: str) -> bool:
        """Return true if tmux session already exists."""
        assert session_name is not None
        assert isinstance(session_name, str)
        assert self.server is not None
        exists = self.server.has_session(session_name)
        if not exists:
            return exists

        try:
            self.server.sessions.get(session_name=session_name)
        except ObjectDoesNotExist:
            return False
        return True

    def build(self, session: Session | None = None, append: bool = False) -> None:
        """Build tmux workspace in session.

        Validates and normalizes ``windows``, window entries, ``panes``, and
        ``shell_command`` entries before creating a tmux session, invoking
        ``before_workspace_builder`` plugin hooks, or running ``before_script``.
        Without ``session``, creates a new :class:`libtmux.Session` on
        ``self.server``. Leaves ``self.session_config`` unmutated.

        Parameters
        ----------
        session : :class:`libtmux.Session`, optional
            Existing session to populate instead of creating a new one.
        append : bool
            Append windows to ``session`` instead of replacing its initial
            window.

        Raises
        ------
        tmuxp.exc.TmuxpException
            If both ``session`` and ``self.server`` are unset.
        TypeError
            If ``windows``, a window entry, ``panes``, a pane entry,
            ``shell_command``, a ``shell_command`` list entry, or ``"cmd"`` has
            an unsupported type.
        ValueError
            If a ``shell_command`` mapping omits ``"cmd"``.
        """
        if not session and not self.server:
            msg = (
                "ClassicWorkspaceBuilder.build requires server to be passed "
                "on initialization, or pass in session object to here."
            )
            raise exc.TmuxpException(
                msg,
            )

        normalized_windows = _normalize_session_windows(
            self.session_config.get("windows"),
        )
        normalized_panes_by_window: dict[int, list[_NormalizedPaneConfig]] = {}
        session_pane_total = 0
        for window_config in normalized_windows:
            win_id = id(window_config)
            panes = normalized_panes_by_window.get(win_id)
            if panes is None:
                panes = _normalize_window_panes(window_config.get("panes"))
                normalized_panes_by_window[win_id] = panes
            session_pane_total += len(panes)

        if not session:
            assert self.server is not None
            new_session_kwargs: _SessionOptions = {}
            if "start_directory" in self.session_config:
                new_session_kwargs["start_directory"] = self.session_config[
                    "start_directory"
                ]

            if os.getenv("TMUXP_DETECT_TERMINAL_SIZE", "1") == "1":
                terminal_size = shutil.get_terminal_size(
                    fallback=(get_default_columns(), get_default_rows()),
                )
                new_session_kwargs["x"] = terminal_size.columns
                new_session_kwargs["y"] = terminal_size.lines

            session = self.server.new_session(
                session_name=self.session_config["session_name"],
                **new_session_kwargs,
            )
            assert session is not None

            assert self.session_config["session_name"] == session.name
            assert len(self.session_config["session_name"]) > 0

        assert session is not None
        assert session.name is not None

        if self.on_progress:
            self.on_progress(f"Session created: {session.name}")

        self._session = session
        if self.on_build_event:
            self.on_build_event(
                {
                    "event": "session_created",
                    "name": session.name,
                    "window_total": len(normalized_windows),
                    "session_pane_total": session_pane_total,
                }
            )
        _log = TmuxpLoggerAdapter(
            logger,
            {"tmux_session": self.session_config["session_name"]},
        )
        _log.info("session created")

        assert session.server is not None

        self.server: Server = session.server
        assert self.server.sessions is not None
        assert self.server.has_session(session.name)
        assert session.id

        assert isinstance(session, Session)

        for plugin in self.plugins:
            plugin.before_workspace_builder(self.session)

        focus = None

        if "before_script" in self.session_config:
            if self.on_before_script:
                self.on_before_script()
            if self.on_build_event:
                self.on_build_event({"event": "before_script_started"})
            try:
                cwd = None

                # we want to run the before_script file cwd'd from the
                # session start directory, if it exists.
                if "start_directory" in self.session_config:
                    cwd = self.session_config["start_directory"]
                _log.debug(
                    "running before script",
                )
                run_before_script(
                    self.session_config["before_script"],
                    cwd=cwd,
                    on_line=self.on_script_output,
                )
            except Exception:
                _log.error(
                    "before script failed",
                    extra={
                        "tmux_config_path": str(
                            self.session_config["before_script"],
                        ),
                    },
                )
                self.session.kill()
                raise
            finally:
                if self.on_build_event:
                    self.on_build_event({"event": "before_script_done"})

        if "options" in self.session_config:
            for option, value in self.session_config["options"].items():
                self.session.set_option(option, value)

        if "global_options" in self.session_config:
            for option, value in self.session_config["global_options"].items():
                self.session.set_option(option, value, global_=True)

        if "environment" in self.session_config:
            for option, value in self.session_config["environment"].items():
                self.session.set_environment(option, value)

        # Resolve the pane-readiness decision once, now that the session exists
        # and its options (including `default-shell`) have been applied above.
        # AUTO waits only for zsh (the shell the prompt-redraw wait was added
        # for); ALWAYS/NEVER force the choice.
        readiness = self._builder_options.pane_readiness
        if readiness is PaneReadiness.ALWAYS:
            self._pane_readiness_wait = True
        elif readiness is PaneReadiness.NEVER:
            self._pane_readiness_wait = False
        else:  # PaneReadiness.AUTO
            self._pane_readiness_wait = shell_is_zsh(
                resolve_session_shell(self.session),
            )
        _log.debug(
            "pane readiness resolved",
            extra={
                "tmux_pane_readiness": readiness.value,
                "tmux_pane_readiness_wait": self._pane_readiness_wait,
            },
        )

        self._normalized_windows = normalized_windows
        self._normalized_panes_by_window = normalized_panes_by_window
        try:
            for window, window_config in self.iter_create_windows(session, append):
                assert isinstance(window, Window)

                for plugin in self.plugins:
                    plugin.on_window_create(window)

                focus_pane = None
                for pane, pane_config in self.iter_create_panes(window, window_config):
                    assert isinstance(pane, Pane)

                    if pane_config.get("focus"):
                        focus_pane = pane

                if window_config.get("focus"):
                    focus = window

                self.config_after_window(window, window_config)

                for plugin in self.plugins:
                    plugin.after_window_finished(window)

                if focus_pane:
                    focus_pane.select()

                if self.on_build_event:
                    self.on_build_event({"event": "window_done"})
        finally:
            self._normalized_windows = None
            self._normalized_panes_by_window = {}

        if focus:
            focus.select()

        if self.on_progress:
            self.on_progress("Workspace built")
        _log.info("workspace built")
        if self.on_build_event:
            self.on_build_event({"event": "workspace_built"})

    def iter_create_windows(
        self,
        session: Session,
        append: bool = False,
    ) -> Iterator[t.Any]:
        """Create windows in ``session`` from ``self.session_config``.

        Normalizes ``windows`` and each window's ``panes`` without mutating
        ``session_config`` or ``window_config`` to resolve initial
        ``start_directory``, ``shell``, ``environment``, and pane counts, then
        applies window ``options``.

        Parameters
        ----------
        session : :class:`libtmux.Session`
            Session in which to create windows.
        append : bool
            Append windows to ``session`` instead of replacing its initial
            window.

        Yields
        ------
        tuple[:class:`libtmux.Window`, dict[str, Any]]
            Created window paired with its ``window_config`` mapping.

        Raises
        ------
        TypeError
            If ``windows``, a window entry, ``panes``, a pane entry,
            ``shell_command``, a ``shell_command`` list entry, or ``"cmd"`` has
            an unsupported type.
        ValueError
            If a ``shell_command`` mapping omits ``"cmd"``.
        """
        windows = (
            self._normalized_windows
            if self._normalized_windows is not None
            else _normalize_session_windows(self.session_config.get("windows"))
        )
        for window_iterator, window_config in enumerate(
            windows,
            start=1,
        ):
            panes = self._normalized_panes_by_window.get(id(window_config))
            if panes is None:
                panes = _normalize_window_panes(window_config.get("panes"))
            window_name = window_config.get("window_name", None)

            if self.on_progress:
                self.on_progress(f"Creating window: {window_name or window_iterator}")
            if self.on_build_event:
                self.on_build_event(
                    {
                        "event": "window_started",
                        "name": window_name or str(window_iterator),
                        "pane_total": len(panes),
                    }
                )

            is_first_window_pass = self.first_window_pass(
                window_iterator,
                session,
                append,
            )

            w1 = None
            if is_first_window_pass:  # if first window, use window 1
                w1 = session.active_window
                w1.move_window("99")

            start_directory = window_config.get(
                "start_directory",
                self.session_config.get("start_directory"),
            )

            # If the first pane specifies a start_directory, use that instead.
            if "start_directory" in panes[0]:
                start_directory = panes[0]["start_directory"]

            window_shell = window_config.get("window_shell", None)

            # If the first pane specifies a shell, use that instead.
            if "shell" in panes[0] and panes[0]["shell"] != "":
                window_shell = panes[0]["shell"]

            environment = panes[0].get("environment", window_config.get("environment"))

            raw_index = window_config.get("window_index")
            window_index = "" if raw_index is None else str(raw_index)
            window = session.new_window(
                window_name=window_name,
                start_directory=start_directory,
                attach=False,  # do not move to the new window
                window_index=window_index,
                window_shell=window_shell,
                environment=environment,
            )
            assert isinstance(window, Window)
            window_log = TmuxpLoggerAdapter(
                logger,
                {
                    "tmux_session": session.name or "",
                    "tmux_window": window_name or "",
                },
            )
            window_log.debug("window created")

            if is_first_window_pass:  # if first window, use window 1
                session.active_window.kill()

            if "options" in window_config and isinstance(
                window_config["options"],
                dict,
            ):
                for key, val in window_config["options"].items():
                    window.set_option(key, val)

            if window_config.get("focus"):
                window.select()

            yield window, window_config

    def iter_create_panes(
        self,
        window: Window,
        window_config: dict[str, t.Any],
    ) -> Iterator[t.Any]:
        """Create panes for ``window`` and send their ``shell_command`` entries.

        Normalizes unexpanded ``panes`` and ``shell_command`` shorthands without
        mutating ``window_config``. Omitted or empty ``panes`` yields the
        window's initial blank pane.

        Parameters
        ----------
        window : :class:`libtmux.Window`
            Window to populate with panes.
        window_config : dict
            Window mapping from the workspace dictionary.

        Yields
        ------
        tuple[:class:`libtmux.Pane`, dict[str, Any]]
            Created or initial pane paired with a shallow-copied, normalized
            pane mapping whose ``"shell_command"`` entry is a list of command
            mappings.

        Raises
        ------
        TypeError
            If ``panes``, a pane entry, ``shell_command``, a ``shell_command``
            list entry, or ``"cmd"`` has an unsupported type.
        ValueError
            If a ``shell_command`` mapping omits ``"cmd"``.
        """
        assert isinstance(window, Window)

        pane_base_index = window.show_option("pane-base-index", global_=True)
        assert pane_base_index is not None

        pane = None
        panes = self._normalized_panes_by_window.get(id(window_config))
        if panes is None:
            panes = _normalize_window_panes(window_config.get("panes"))

        for pane_index, pane_config in enumerate(
            panes,
            start=pane_base_index,
        ):
            if self.on_progress:
                self.on_progress(f"Creating pane: {pane_index}")
            if self.on_build_event:
                self.on_build_event(
                    {
                        "event": "pane_creating",
                        "pane_num": pane_index - int(pane_base_index) + 1,
                        "pane_total": len(panes),
                    }
                )

            if pane_index == int(pane_base_index):
                pane = window.active_pane
            else:
                pane_start_directory = (
                    pane_config["start_directory"]
                    if "start_directory" in pane_config
                    else window_config.get(
                        "start_directory",
                        self.session_config.get("start_directory"),
                    )
                )
                split_shell = (
                    pane_config["shell"]
                    if "shell" in pane_config
                    else window_config.get("window_shell")
                )
                environment = pane_config.get(
                    "environment",
                    window_config.get("environment"),
                )

                assert pane is not None

                pane = pane.split(
                    attach=True,
                    start_directory=pane_start_directory,
                    shell=split_shell,
                    environment=environment,
                )

            assert isinstance(pane, Pane)
            pane_log = TmuxpLoggerAdapter(
                logger,
                {
                    "tmux_session": window.session.name or "",
                    "tmux_window": window.name or "",
                    "tmux_pane": pane.pane_id or "",
                },
            )
            pane_log.debug("pane created")

            # Skip readiness wait when a custom shell/command launcher is set.
            # The shell/window_shell key runs a command (e.g. "top", "sleep 999")
            # that replaces the default shell — the pane exits when the command
            # exits, so there is no interactive prompt to wait for. The
            # pane_readiness policy (resolved in build()) further gates whether
            # default-shell panes wait at all.
            pane_shell = pane_config.get("shell", window_config.get("window_shell"))
            if pane_shell is None and self._pane_readiness_wait:
                _wait_for_pane_ready(pane)

            if "layout" in window_config:
                window.select_layout(window_config["layout"])

            if "suppress_history" in pane_config:
                suppress = pane_config["suppress_history"]
            elif "suppress_history" in window_config:
                suppress = window_config["suppress_history"]
            else:
                suppress = True

            enter = pane_config.get("enter", True)
            sleep_before = pane_config.get("sleep_before", None)
            sleep_after = pane_config.get("sleep_after", None)
            for cmd in pane_config["shell_command"]:
                enter = cmd.get("enter", enter)
                sleep_before = cmd.get("sleep_before", sleep_before)
                sleep_after = cmd.get("sleep_after", sleep_after)

                if sleep_before is not None:
                    time.sleep(sleep_before)

                pane.send_keys(cmd["cmd"], suppress_history=suppress, enter=enter)
                pane_log.debug("sent command %s", cmd["cmd"])

                if sleep_after is not None:
                    time.sleep(sleep_after)

            if pane_config.get("focus"):
                assert pane.pane_id is not None
                window.select_pane(pane.pane_id)

            yield pane, pane_config

    def config_after_window(
        self,
        window: Window,
        window_config: dict[str, t.Any],
    ) -> None:
        """Actions to apply to window after window and pane finished.

        When building a tmux session, sometimes its easier to postpone things
        like setting options until after things are already structurally
        prepared.

        Parameters
        ----------
        window : :class:`libtmux.Window`
            window to create panes for
        window_config : dict
            config section for window
        """
        if "options_after" in window_config and isinstance(
            window_config["options_after"],
            dict,
        ):
            for key, val in window_config["options_after"].items():
                window.set_option(key, val)

    def find_current_attached_session(self) -> Session:
        """Return current attached session."""
        assert self.server is not None

        current_active_pane = get_current_pane(self.server)

        if current_active_pane is None:
            raise exc.ActiveSessionMissingWorkspaceException

        return next(
            (
                s
                for s in self.server.sessions
                if s.session_id == current_active_pane.session_id
            ),
        )

    def first_window_pass(self, i: int, session: Session, append: bool) -> bool:
        """Return True first window, used when iterating session windows."""
        return len(session.windows) == 1 and i == 1 and not append
