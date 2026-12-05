"""Workspace hydration and loading for tmuxp."""

from __future__ import annotations

import logging
import os
import pathlib
import typing as t

logger = logging.getLogger(__name__)

if t.TYPE_CHECKING:
    from tmuxp.types import ShellCommandConfig, WorkspaceConfig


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


def _expand_shell_commands(
    raw: str | list[str | ShellCommandConfig | None] | None,
) -> list[str | ShellCommandConfig | None]:
    """Expand string shorthands and update existing command dictionaries in place."""
    if raw is None:
        return []
    commands: list[str | ShellCommandConfig | None] = (
        [raw] if isinstance(raw, str) else raw
    )
    if not commands or (len(commands) == 1 and commands[0] in (None, "blank", "pane")):
        return []
    for index, command in enumerate(commands):
        if isinstance(command, str):
            commands[index] = {"cmd": expandshell(command)}
        elif command is None:
            msg = "A null shell command must appear on its own"
            raise TypeError(msg)
        else:
            command["cmd"] = expandshell(command["cmd"])
    return commands


def expand_cmd(
    p: dict[str, t.Any] | str | list[str | ShellCommandConfig | None] | None,
) -> dict[str, t.Any]:
    """Resolve shell variables and expand shorthands in a tmuxp config mapping."""
    if isinstance(p, dict):
        if not p:
            return {"shell_command": []}
        p["shell_command"] = _expand_shell_commands(p.get("shell_command"))
        return p
    if isinstance(p, (str, list)):
        return {"shell_command": _expand_shell_commands(p)}
    return {"shell_command": []}


def expand(
    workspace_dict: WorkspaceConfig | dict[str, t.Any],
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
    raw = t.cast("dict[str, t.Any]", workspace_dict)

    # Note: cli.py will expand workspaces relative to project's workspace directory
    # for the first cwd argument.
    cwd = pathlib.Path().cwd() if not cwd else pathlib.Path(cwd)

    if "session_name" in raw:
        raw["session_name"] = expandshell(raw["session_name"])
    if "window_name" in raw:
        raw["window_name"] = expandshell(raw["window_name"])
    if "environment" in raw:
        for key in raw["environment"]:
            val = raw["environment"][key]
            val = expandshell(val)
            if any(val.startswith(a) for a in [".", "./"]):
                val = str(cwd / val)
            raw["environment"][key] = val
    if "global_options" in raw:
        for key in raw["global_options"]:
            val = raw["global_options"][key]
            if isinstance(val, str):
                val = expandshell(val)
                if any(val.startswith(a) for a in [".", "./"]):
                    val = str(cwd / val)
            raw["global_options"][key] = val
    if "options" in raw:
        for key in raw["options"]:
            val = raw["options"][key]
            if isinstance(val, str):
                val = expandshell(val)
                if any(val.startswith(a) for a in [".", "./"]):
                    val = str(cwd / val)
            raw["options"][key] = val

    # Any workspace section, session, window, pane that can contain the
    # 'shell_command' value
    if "start_directory" in raw:
        raw["start_directory"] = expandshell(
            raw["start_directory"],
        )
        start_path = raw["start_directory"]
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

            raw["start_directory"] = start_path

    if "before_script" in raw:
        raw["before_script"] = expandshell(raw["before_script"])
        if any(raw["before_script"].startswith(a) for a in [".", "./"]):
            raw["before_script"] = str(cwd / raw["before_script"])

    if "shell_command" in raw and isinstance(
        raw["shell_command"],
        str,
    ):
        raw["shell_command"] = [raw["shell_command"]]

    if "shell_command_before" in raw:
        shell_command_before = raw["shell_command_before"]

        raw["shell_command_before"] = expand_cmd(shell_command_before)

    # recurse into window and pane workspace items
    if "windows" in raw:
        raw["windows"] = [expand(window, parent=raw) for window in raw["windows"]]
    elif "panes" in raw:
        pane_dicts = raw["panes"]
        for pane_idx, pane_dict in enumerate(pane_dicts):
            pane_dicts[pane_idx] = {}
            pane_dicts[pane_idx].update(expand_cmd(pane_dict))
        raw["panes"] = [expand(pane, parent=raw) for pane in pane_dicts]

    return raw


def trickle(workspace_dict: WorkspaceConfig | dict[str, t.Any]) -> dict[str, t.Any]:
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
    raw = t.cast("dict[str, t.Any]", workspace_dict)

    # prepends a pane's ``shell_command`` list with the window and sessions'
    # ``shell_command_before``.

    session_start_directory = raw.get("start_directory")

    suppress_history = raw.get("suppress_history")

    for window_dict in raw["windows"]:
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

        # If panes were NOT specified for a window, assume that a single pane
        # with no shell commands is desired
        if "panes" not in window_dict:
            window_dict["panes"] = [{"shell_command": []}]

        for pane_idx, pane_dict in enumerate(window_dict["panes"]):
            commands_before = []

            # Prepend shell_command_before to commands
            if "shell_command_before" in raw:
                commands_before.extend(
                    raw["shell_command_before"]["shell_command"],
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

    return raw
