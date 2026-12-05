"""Public :term:`type annotations <annotation>` and workspace schemas.

Provides tmuxp's workspace :class:`~typing.TypedDict` schemas and helper type
aliases for static type-checking and editor completion when constructing
workspaces, custom builders, or plugins in Python.

Notes
-----
:data:`StrPath` follows `typeshed's`_ path alias convention.

.. _typeshed's: https://github.com/python/typeshed/blob/9687d5/stdlib/_typeshed/__init__.pyi#L98

Examples
--------
>>> from tmuxp.types import WorkspaceConfig
>>> workspace: WorkspaceConfig = {
...     "session_name": "my-session",
...     "windows": [{"window_name": "main", "panes": ["echo hello"]}],
... }
>>> workspace["windows"][0].get("window_name")
'main'
"""

import logging
import os
import typing as t

logger = logging.getLogger(__name__)

StrPath: t.TypeAlias = str | os.PathLike[str]
""":class:`os.PathLike` or :class:`str` filesystem path."""

OptionValue: t.TypeAlias = str | int | bool | None
"""Scalar value accepted in workspace ``options`` and ``global_options`` mappings."""

PaneReadinessValue: t.TypeAlias = (
    t.Literal[
        "auto",
        "always",
        "never",
        "true",
        "false",
        "on",
        "off",
        "yes",
        "no",
        "1",
        "0",
    ]
    | bool
    | int
)
"""Unparsed ``pane_readiness`` setting in ``workspace_builder_options``."""


class PluginConfigSchema(t.TypedDict):
    """Keyword arguments accepted by :class:`tmuxp.plugin.TmuxpPlugin`.

    Every key is optional. :func:`tmuxp.plugin.setup_plugin_config` fills each
    omitted key from ``tmuxp.plugin.DEFAULT_CONFIG`` before the plugin runs its
    version checks.

    Attributes
    ----------
    plugin_name : t.NotRequired[str]
        Name of the plugin, used to identify it in version incompatibility
        messages.
    tmux_min_version : t.NotRequired[str]
        Oldest tmux version the plugin supports.
    tmux_max_version : t.NotRequired[str]
        Newest tmux version the plugin supports.
    tmux_version_incompatible : t.NotRequired[list[str]]
        Individual tmux versions the plugin rejects even though they fall
        inside the min / max range.
    libtmux_min_version : t.NotRequired[str]
        Oldest libtmux version the plugin supports.
    libtmux_max_version : t.NotRequired[str]
        Newest libtmux version the plugin supports.
    libtmux_version_incompatible : t.NotRequired[list[str]]
        Individual libtmux versions the plugin rejects even though they fall
        inside the min / max range.
    tmuxp_min_version : t.NotRequired[str]
        Oldest tmuxp version the plugin supports.
    tmuxp_max_version : t.NotRequired[str]
        Newest tmuxp version the plugin supports.
    tmuxp_version_incompatible : t.NotRequired[list[str]]
        Individual tmuxp versions the plugin rejects even though they fall
        inside the min / max range.
    """

    plugin_name: t.NotRequired[str]
    tmux_min_version: t.NotRequired[str]
    tmux_max_version: t.NotRequired[str]
    tmux_version_incompatible: t.NotRequired[list[str]]
    libtmux_min_version: t.NotRequired[str]
    libtmux_max_version: t.NotRequired[str]
    libtmux_version_incompatible: t.NotRequired[list[str]]
    tmuxp_min_version: t.NotRequired[str]
    tmuxp_max_version: t.NotRequired[str]
    tmuxp_version_incompatible: t.NotRequired[list[str]]


class WorkspaceBuilderOptionsConfig(t.TypedDict):
    """Behavior settings in the top-level ``workspace_builder_options`` mapping.

    Parsed by :meth:`tmuxp.workspace.options.WorkspaceBuilderOptions.from_config`
    independently of which builder ``workspace_builder`` selects.

    Attributes
    ----------
    pane_readiness : t.NotRequired[PaneReadinessValue]
        Prompt-wait policy for default-shell panes: ``"auto"`` waits only when
        the session shell is zsh, ``"always"`` (or truthy aliases) waits on
        every default-shell pane, and ``"never"`` (or falsy aliases) skips the
        wait. Panes with a custom ``shell`` or ``window_shell`` never wait.
    """

    pane_readiness: t.NotRequired[PaneReadinessValue]


class ShellCommandConfig(t.TypedDict):
    """Structured command entry sent to a tmux pane via ``send-keys``.

    Attributes
    ----------
    cmd : str
        Command string sent to the target pane shell.
    enter : t.NotRequired[bool]
        Whether to append a carriage return after sending ``cmd``. ``False``
        stages ``cmd`` at the prompt without executing it.
    sleep_before : t.NotRequired[int | float]
        Delay in seconds before sending ``cmd``.
    sleep_after : t.NotRequired[int | float]
        Delay in seconds after sending ``cmd``.
    """

    cmd: str
    enter: t.NotRequired[bool]
    sleep_before: t.NotRequired[int | float]
    sleep_after: t.NotRequired[int | float]


ShellCommandValue: t.TypeAlias = (
    str | ShellCommandConfig | list[str | ShellCommandConfig | None] | None
)
"""Single command, command mapping, command list, or ``None`` for a blank command."""


class PaneConfig(t.TypedDict):
    """Pane declaration inside a workspace window.

    Session- and window-level defaults (``start_directory``,
    ``shell_command_before``, ``suppress_history``, ``environment``) trickle
    down to each pane unless overridden here.

    Attributes
    ----------
    shell_command : t.NotRequired[ShellCommandValue]
        Command or list of commands sent to the pane via ``tmux send-keys``.
    shell_command_before : t.NotRequired[ShellCommandValue]
        Commands prepended before ``shell_command`` during workspace expansion.
    shell : t.NotRequired[str]
        Program or shell command passed directly when splitting or creating the
        pane, replacing the session's default interactive shell.
    start_directory : t.NotRequired[StrPath]
        Working directory for the pane; overrides window and session
        ``start_directory``.
    environment : t.NotRequired[dict[str, str]]
        Environment variables passed when creating or splitting the pane.
    focus : t.NotRequired[str | bool]
        Select this pane after building its window when truthy.
    suppress_history : t.NotRequired[bool]
        Override window and session ``suppress_history`` for commands in this
        pane.
    enter : t.NotRequired[bool]
        Default ``enter`` flag inherited by commands in ``shell_command``.
    sleep_before : t.NotRequired[int | float]
        Default delay in seconds before each command in ``shell_command``.
    sleep_after : t.NotRequired[int | float]
        Default delay in seconds after each command in ``shell_command``.
    target : t.NotRequired[str]
        Target pane position preserved when importing teamocil layouts.
    """

    shell_command: t.NotRequired[ShellCommandValue]
    shell_command_before: t.NotRequired[ShellCommandValue]
    shell: t.NotRequired[str]
    start_directory: t.NotRequired[StrPath]
    environment: t.NotRequired[dict[str, str]]
    focus: t.NotRequired[str | bool]
    suppress_history: t.NotRequired[bool]
    enter: t.NotRequired[bool]
    sleep_before: t.NotRequired[int | float]
    sleep_after: t.NotRequired[int | float]
    target: t.NotRequired[str]


PaneValue: t.TypeAlias = str | PaneConfig | list[str | ShellCommandConfig | None] | None
"""Pane entry in ``WindowConfig['panes']``, including inline shorthands or ``None``."""


class WindowConfig(t.TypedDict):
    """Window declaration inside a tmuxp workspace.

    Session-level defaults (``start_directory``, ``shell_command_before``,
    ``suppress_history``) trickle down to windows and their panes unless
    overridden here.

    Attributes
    ----------
    window_name : t.NotRequired[str | None]
        Name given to the tmux window; omitting it or passing ``None`` lets
        tmux name the window from its active command.
    window_index : t.NotRequired[int | str]
        Explicit tmux window index passed to ``new-window -t``.
    window_shell : t.NotRequired[str]
        Default shell or command passed when creating panes in this window;
        individual panes can override it with ``shell``.
    start_directory : t.NotRequired[StrPath]
        Default working directory inherited by panes in this window; relative
        paths resolve against the session ``start_directory``.
    shell_command : t.NotRequired[ShellCommandValue]
        Window-level command list expanded across panes.
    shell_command_before : t.NotRequired[ShellCommandValue]
        Commands prepended before each pane's ``shell_command`` in this window.
    shell_command_after : t.NotRequired[ShellCommandValue]
        Post-command filter list populated when importing teamocil workspaces.
    layout : t.NotRequired[str]
        tmux layout preset (such as ``main-horizontal`` or ``tiled``) or custom
        layout checksum string applied to the window.
    clear : t.NotRequired[bool]
        Clear flag preserved when importing teamocil windows.
    options : t.NotRequired[dict[str, OptionValue]]
        Window options applied via ``set-window-option`` before panes are
        split.
    options_after : t.NotRequired[dict[str, OptionValue]]
        Window options applied after all panes and commands in the window have
        been created (for example ``synchronize-panes``).
    environment : t.NotRequired[dict[str, str]]
        Default environment variables inherited by panes in this window.
    focus : t.NotRequired[str | bool]
        Select this window after building the session when truthy.
    suppress_history : t.NotRequired[bool]
        Default ``suppress_history`` inherited by panes in this window.
    panes : t.NotRequired[list[PaneValue]]
        Panes created inside this window; omitting ``panes`` creates a single
        blank pane on expansion.
    """

    window_name: t.NotRequired[str | None]
    window_index: t.NotRequired[int | str]
    window_shell: t.NotRequired[str]
    start_directory: t.NotRequired[StrPath]
    shell_command: t.NotRequired[ShellCommandValue]
    shell_command_before: t.NotRequired[ShellCommandValue]
    shell_command_after: t.NotRequired[ShellCommandValue]
    layout: t.NotRequired[str]
    clear: t.NotRequired[bool]
    options: t.NotRequired[dict[str, OptionValue]]
    options_after: t.NotRequired[dict[str, OptionValue]]
    environment: t.NotRequired[dict[str, str]]
    focus: t.NotRequired[str | bool]
    suppress_history: t.NotRequired[bool]
    panes: t.NotRequired[list[PaneValue]]


class WorkspaceConfig(t.TypedDict):
    """Top-level tmuxp workspace declaration.

    Represents a declarative YAML or JSON workspace file in Python. Values set
    at the session level (``start_directory``, ``shell_command_before``,
    ``suppress_history``) trickle down to windows and panes unless overridden
    lower in the hierarchy.

    Attributes
    ----------
    session_name : str | None
        Name of the tmux session to create or attach, or ``None`` in an
        imported workspace whose source file omitted a session name.
    windows : list[WindowConfig]
        Ordered windows created inside the tmux session.
    start_directory : t.NotRequired[StrPath]
        Default working directory for the session, ``before_script``, and any
        window or pane that does not set its own ``start_directory``.
    before_script : t.NotRequired[StrPath]
        Executable or shell command run as a subprocess before windows are
        built; non-zero exit aborts the build and kills the new session.
    shell_command_before : t.NotRequired[ShellCommandValue]
        Commands prepended before every pane's ``shell_command`` across the
        workspace.
    shell_command : t.NotRequired[ShellCommandValue]
        Session-level shell commands populated by external workspace importers.
    environment : t.NotRequired[dict[str, str]]
        Environment variables set on the tmux session via ``set-environment``.
    global_options : t.NotRequired[dict[str, OptionValue]]
        Global tmux server options applied with ``set-option -g``.
    options : t.NotRequired[dict[str, OptionValue]]
        Session-scoped tmux options applied with ``set-option``.
    config : t.NotRequired[StrPath]
        Custom ``tmux.conf`` path populated when importing tmuxinator ``-f``
        options.
    socket_name : t.NotRequired[str]
        tmux socket name (``tmux -L``).
    socket_path : t.NotRequired[StrPath]
        tmux socket path (``tmux -S``).
    plugins : t.NotRequired[list[str]]
        Dotted import paths of :class:`~tmuxp.plugin.TmuxpPlugin` classes
        loaded for this workspace.
    suppress_history : t.NotRequired[bool]
        Default ``suppress_history`` inherited by windows and panes across the
        workspace.
    workspace_builder : t.NotRequired[str]
        Entry-point name, ``module:attr`` reference, or dotted path selecting
        the builder class that constructs the live tmux session; executes that
        builder's Python code on load.
    workspace_builder_paths : t.NotRequired[StrPath | list[StrPath]]
        Trusted directory or directories temporarily prepended to ``sys.path``
        while importing and running ``workspace_builder``.
    workspace_builder_options : t.NotRequired[WorkspaceBuilderOptionsConfig]
        Builder behavior catalog (such as ``pane_readiness``) parsed by
        :class:`~tmuxp.workspace.options.WorkspaceBuilderOptions`.
    """

    session_name: str | None
    windows: list[WindowConfig]
    start_directory: t.NotRequired[StrPath]
    before_script: t.NotRequired[StrPath]
    shell_command_before: t.NotRequired[ShellCommandValue]
    shell_command: t.NotRequired[ShellCommandValue]
    environment: t.NotRequired[dict[str, str]]
    global_options: t.NotRequired[dict[str, OptionValue]]
    options: t.NotRequired[dict[str, OptionValue]]
    config: t.NotRequired[StrPath]
    socket_name: t.NotRequired[str]
    socket_path: t.NotRequired[StrPath]
    plugins: t.NotRequired[list[str]]
    suppress_history: t.NotRequired[bool]
    workspace_builder: t.NotRequired[str]
    workspace_builder_paths: t.NotRequired[StrPath | list[StrPath]]
    workspace_builder_options: t.NotRequired[WorkspaceBuilderOptionsConfig]


__all__ = [
    "OptionValue",
    "PaneConfig",
    "PaneReadinessValue",
    "PaneValue",
    "PluginConfigSchema",
    "ShellCommandConfig",
    "ShellCommandValue",
    "StrPath",
    "WindowConfig",
    "WorkspaceBuilderOptionsConfig",
    "WorkspaceConfig",
]
