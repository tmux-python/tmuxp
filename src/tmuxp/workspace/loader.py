"""Workspace hydration and loading for tmuxp."""

from __future__ import annotations

import logging
import os
import pathlib
import typing as t

if t.TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)


def expandshell(value: str) -> str:
    """Resolve shell variables based on user's ``$HOME`` and ``env``.

    :py:func:`os.path.expanduser` and :py:func:`os.path.expandvars`.

    Parameters
    ----------
    value : str
        value to expand

    Returns
    -------
    str
        value with shell variables expanded
    """
    return os.path.expandvars(os.path.expanduser(value))  # NOQA: PTH111


class _RawCommandDict(t.TypedDict, total=False):
    cmd: str
    enter: bool
    sleep_before: float
    sleep_after: float


class _CommandDict(t.TypedDict, total=False):
    cmd: t.Required[str]
    enter: bool
    sleep_before: float
    sleep_after: float


_RawCommandEntry: t.TypeAlias = str | _RawCommandDict | None
_RawCommands: t.TypeAlias = str | _RawCommandDict | list[_RawCommandEntry] | None


class _PaneInputDict(t.TypedDict, total=False):
    shell_command: _RawCommands
    shell_command_before: _RawCommands
    start_directory: str
    shell: str
    environment: dict[str, str]
    suppress_history: bool
    enter: bool
    sleep_before: float
    sleep_after: float
    focus: bool | str


class _ExpandedPaneDict(t.TypedDict, total=False):
    shell_command: t.Required[list[_CommandDict]]
    shell_command_before: _ExpandedPaneDict
    start_directory: str
    shell: str
    environment: dict[str, str]
    suppress_history: bool
    enter: bool
    sleep_before: float
    sleep_after: float
    focus: bool | str


class _MixedPaneInputDict(_PaneInputDict):
    cmd: t.Required[str]


_RawPaneInput: t.TypeAlias = (
    str
    | list[_RawCommandEntry]
    | _RawCommandDict
    | _MixedPaneInputDict
    | _PaneInputDict
    | None
)

_COMMAND_KEYS = frozenset({"cmd", "enter", "sleep_before", "sleep_after"})


def _normalize_expanded_cmd_dict(entry: Mapping[str, object]) -> _CommandDict:
    """Validate, shallow-copy, and shell-expand a single command mapping."""
    if "cmd" not in entry:
        msg = "shell_command dict entries must include a 'cmd' key"
        raise ValueError(msg)
    raw_cmd = entry["cmd"]
    if not isinstance(raw_cmd, str):
        msg = f"shell_command 'cmd' must be str, got {type(raw_cmd).__name__}"
        raise TypeError(msg)
    command: _CommandDict = {"cmd": expandshell(raw_cmd)}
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


def _expand_commands(
    raw_cmds: object,
    *,
    field_name: str = "shell_command",
) -> list[_CommandDict]:
    """Normalize and shell-expand ``shell_command`` or ``shell_command_before``."""
    cmd_items: list[object]
    if isinstance(raw_cmds, str):
        cmd_items = [] if raw_cmds in ("blank", "pane") else [raw_cmds]
    elif isinstance(raw_cmds, dict):
        cmd_items = [raw_cmds] if raw_cmds else []
    elif raw_cmds is None:
        cmd_items = []
    elif isinstance(raw_cmds, list):
        if len(raw_cmds) == 1 and (
            raw_cmds[0] is None or raw_cmds[0] in ("blank", "pane")
        ):
            cmd_items = []
        else:
            cmd_items = raw_cmds
    else:
        msg = (
            f"{field_name} must be str, list, dict, or None, "
            f"got {type(raw_cmds).__name__}"
        )
        raise TypeError(msg)

    normalized_cmds: list[_CommandDict] = []
    for cmd in cmd_items:
        if isinstance(cmd, str):
            normalized_cmds.append({"cmd": expandshell(cmd)})
        elif isinstance(cmd, dict):
            normalized_cmds.append(_normalize_expanded_cmd_dict(cmd))
        else:
            msg = f"{field_name} entries must be str or dict, got {type(cmd).__name__}"
            raise TypeError(msg)
    return normalized_cmds


def _expand_shell_command_before(
    raw_before: object,
) -> _ExpandedPaneDict:
    """Normalize and shell-expand a ``shell_command_before`` value."""
    if raw_before is None:
        return {"shell_command": []}
    if isinstance(raw_before, dict):
        if not raw_before:
            return {"shell_command": []}
        if "shell_command" in raw_before:
            return {
                "shell_command": _expand_commands(
                    raw_before["shell_command"],
                    field_name="shell_command_before",
                ),
            }
        return {
            "shell_command": [
                _normalize_expanded_cmd_dict(raw_before),
            ],
        }
    if isinstance(raw_before, (str, list)):
        return {
            "shell_command": _expand_commands(
                raw_before,
                field_name="shell_command_before",
            ),
        }
    msg = (
        "shell_command_before must be str, list, dict, or None, "
        f"got {type(raw_before).__name__}"
    )
    raise TypeError(msg)


def expand_cmd(p: _RawPaneInput) -> _ExpandedPaneDict:
    """Resolve shell variables and expand shorthands in a pane mapping."""
    raw_cmds: object
    base: dict[str, object] = {}
    if isinstance(p, str):
        raw_cmds = [p]
    elif isinstance(p, list):
        raw_cmds = p
    elif p is None:
        raw_cmds = []
    elif isinstance(p, dict):
        if not p:
            raw_cmds = []
        elif "cmd" in p and "shell_command" not in p:
            base = {k: v for k, v in p.items() if k not in _COMMAND_KEYS}
            raw_cmds = [p]
        else:
            base = {k: v for k, v in p.items() if k != "shell_command"}
            raw_cmds = p.get("shell_command", [])
    else:
        msg = (
            "pane configuration must be str, list, dict, or None, "
            f"got {type(p).__name__}"
        )
        raise TypeError(msg)

    normalized_cmds = _expand_commands(raw_cmds)
    return {**base, "shell_command": normalized_cmds}


def expand(
    workspace_dict: dict[str, t.Any],
    cwd: pathlib.Path | str | None = None,
    parent: t.Any | None = None,
) -> dict[str, t.Any]:
    """Resolve workspace variables and expand shorthand style / inline properties.

    This is necessary to keep the code in
    :class:`~tmuxp.workspace.builder.classic.ClassicWorkspaceBuilder` clean and
    also allow for neat, short-hand "sugarified" syntax.

    As a simple example, internally, tmuxp expects that workspace options
    like ``shell_command`` are a list (array)::

        'shell_command': ['htop']

    tmuxp workspace allow for it to be simply a string::

        'shell_command': 'htop'

    ConfigReader will load JSON/YAML files into python dicts for you.

    Parameters
    ----------
    workspace_dict : dict
        the tmuxp workspace for the session
    cwd : str
        directory to expand relative paths against. should be the dir of the
        workspace directory.
    parent : str
        (used on recursive entries) start_directory of parent window or session
        object.

    Returns
    -------
    dict
    """
    logger.debug(
        "expanding workspace config",
        extra={"tmux_session": workspace_dict.get("session_name", "")},
    )

    # Note: cli.py will expand workspaces relative to project's workspace directory
    # for the first cwd argument.
    cwd = pathlib.Path().cwd() if not cwd else pathlib.Path(cwd)

    if "session_name" in workspace_dict:
        workspace_dict["session_name"] = expandshell(workspace_dict["session_name"])
    if "window_name" in workspace_dict:
        workspace_dict["window_name"] = expandshell(workspace_dict["window_name"])
    if "environment" in workspace_dict:
        for key in workspace_dict["environment"]:
            val = workspace_dict["environment"][key]
            val = expandshell(val)
            if any(val.startswith(a) for a in [".", "./"]):
                val = str(cwd / val)
            workspace_dict["environment"][key] = val
    if "global_options" in workspace_dict:
        for key in workspace_dict["global_options"]:
            val = workspace_dict["global_options"][key]
            if isinstance(val, str):
                val = expandshell(val)
                if any(val.startswith(a) for a in [".", "./"]):
                    val = str(cwd / val)
            workspace_dict["global_options"][key] = val
    if "options" in workspace_dict:
        for key in workspace_dict["options"]:
            val = workspace_dict["options"][key]
            if isinstance(val, str):
                val = expandshell(val)
                if any(val.startswith(a) for a in [".", "./"]):
                    val = str(cwd / val)
            workspace_dict["options"][key] = val

    # Any workspace section, session, window, pane that can contain the
    # 'shell_command' value
    if "start_directory" in workspace_dict:
        workspace_dict["start_directory"] = expandshell(
            workspace_dict["start_directory"],
        )
        start_path = workspace_dict["start_directory"]
        if any(start_path.startswith(a) for a in [".", "./"]):
            # if window has a session, or pane has a window with a
            # start_directory of . or ./, make sure the start_directory can be
            # relative to the parent.
            #
            # This is for the case where you may be loading a workspace from
            # outside your shell current directory.
            if parent:
                cwd = pathlib.Path(parent["start_directory"])

            start_path = str((cwd / start_path).resolve(strict=False))

            workspace_dict["start_directory"] = start_path

    if "before_script" in workspace_dict:
        workspace_dict["before_script"] = expandshell(workspace_dict["before_script"])
        if any(workspace_dict["before_script"].startswith(a) for a in [".", "./"]):
            workspace_dict["before_script"] = str(cwd / workspace_dict["before_script"])

    if "shell_command" in workspace_dict and isinstance(
        workspace_dict["shell_command"],
        str,
    ):
        workspace_dict["shell_command"] = [workspace_dict["shell_command"]]

    if "shell_command_before" in workspace_dict:
        shell_command_before = workspace_dict["shell_command_before"]

        workspace_dict["shell_command_before"] = _expand_shell_command_before(
            shell_command_before,
        )

    # recurse into window and pane workspace items
    if "windows" in workspace_dict:
        workspace_dict["windows"] = [
            expand(window, parent=workspace_dict)
            for window in workspace_dict["windows"]
        ]
    elif "panes" in workspace_dict:
        raw_panes = workspace_dict["panes"]
        pane_items: list[_RawPaneInput]
        if raw_panes is None or raw_panes == []:
            pane_items = [None]
        elif isinstance(raw_panes, list):
            pane_items = raw_panes
        else:
            msg = f"panes must be list or None, got {type(raw_panes).__name__}"
            raise TypeError(msg)
        workspace_dict["panes"] = [
            expand(dict(expand_cmd(pane_dict)), parent=workspace_dict)
            for pane_dict in pane_items
        ]

    return workspace_dict


def trickle(workspace_dict: dict[str, t.Any]) -> dict[str, t.Any]:
    """Return a dict with "trickled down" / inherited workspace values.

    This will only work if workspace has been expanded to full form with
    :func:`~tmuxp.workspace.loader.expand`.

    tmuxp allows certain commands to be default at the session, window
    level. shell_command_before trickles down and prepends the
    ``shell_command`` for the pane.

    Parameters
    ----------
    workspace_dict : dict
        the tmuxp workspace.

    Returns
    -------
    dict
    """
    logger.debug(
        "trickling down workspace defaults",
        extra={"tmux_session": workspace_dict.get("session_name", "")},
    )

    # prepends a pane's ``shell_command`` list with the window and sessions'
    # ``shell_command_before``.

    session_start_directory = workspace_dict.get("start_directory")

    suppress_history = workspace_dict.get("suppress_history")

    for window_dict in workspace_dict["windows"]:
        # Prepend start_directory to relative window commands
        if session_start_directory:
            if "start_directory" not in window_dict:
                window_dict["start_directory"] = session_start_directory
            elif not any(
                window_dict["start_directory"].startswith(a) for a in ["~", "/"]
            ):
                window_start_path = (
                    pathlib.Path(session_start_directory)
                    / window_dict["start_directory"]
                )
                window_dict["start_directory"] = str(window_start_path)

        # We only need to trickle to the window, workspace builder checks wconf
        if suppress_history is not None and "suppress_history" not in window_dict:
            window_dict["suppress_history"] = suppress_history

        if not window_dict.get("panes"):
            window_dict["panes"] = [{"shell_command": []}]

        for pane_idx, pane_dict in enumerate(window_dict["panes"]):
            commands_before = []

            # Prepend shell_command_before to commands
            if "shell_command_before" in workspace_dict:
                commands_before.extend(
                    workspace_dict["shell_command_before"]["shell_command"],
                )
            if "shell_command_before" in window_dict:
                commands_before.extend(
                    window_dict["shell_command_before"]["shell_command"],
                )
            if "shell_command_before" in pane_dict:
                commands_before.extend(
                    pane_dict["shell_command_before"]["shell_command"],
                )

            if "shell_command" in pane_dict:
                commands_before.extend(pane_dict["shell_command"])

            window_dict["panes"][pane_idx]["shell_command"] = commands_before
            # pane_dict['shell_command'] = commands_before

    return workspace_dict
