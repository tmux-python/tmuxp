"""Workspace hydration and loading for tmuxp."""

from __future__ import annotations

import logging
import os
import pathlib
import re
import typing as t

if t.TYPE_CHECKING:

    class _ShellCommand(t.TypedDict):
        cmd: str
        enter: t.NotRequired[bool]
        sleep_before: t.NotRequired[float]
        sleep_after: t.NotRequired[float]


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


_TEMPLATE_RE = re.compile(r"\{\{\s*(\w+)\s*\}\}")

_YAML_UNSAFE_RE = re.compile(r"[\n\r:{}\[\]]")


def _validate_template_values(context: dict[str, str]) -> None:
    """Raise ValueError if any template value could break YAML structure.

    Examples
    --------
    >>> _validate_template_values({"key": "simple"})

    >>> _validate_template_values({"key": "foo: bar"})  # doctest: +ELLIPSIS
    Traceback (most recent call last):
        ...
    ValueError: --set value for 'key' contains YAML-unsafe characters ...
    """
    for key, value in context.items():
        if _YAML_UNSAFE_RE.search(value):
            msg = (
                f"--set value for {key!r} contains YAML-unsafe characters "
                f"(colons, braces, brackets, or newlines): {value!r}"
            )
            raise ValueError(msg)


def render_template(content: str, context: dict[str, str]) -> str:
    """Render ``{{ variable }}`` expressions in raw config content.

    Replaces template expressions with values from *context*. Expressions
    referencing keys not in *context* are left unchanged so that
    ``$ENV_VAR`` expansion (which runs later, after YAML parsing) is
    unaffected.

    Raises :class:`ValueError` if any value contains characters that could
    corrupt YAML structure (colons, braces, brackets, newlines).

    Parameters
    ----------
    content : str
        Raw file content (YAML or JSON) before parsing.
    context : dict
        Mapping of variable names to replacement values, typically
        from ``--set KEY=VALUE`` CLI arguments.

    Returns
    -------
    str
        Content with matching ``{{ key }}`` expressions replaced.

    Examples
    --------
    >>> render_template("root: {{ project }}", {"project": "myapp"})
    'root: myapp'

    >>> render_template("root: {{ unknown }}", {"project": "myapp"})
    'root: {{ unknown }}'

    >>> render_template("no templates here", {"key": "val"})
    'no templates here'
    """
    _validate_template_values(context)

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in context:
            return context[key]
        return match.group(0)

    return _TEMPLATE_RE.sub(_replace, content)


def _expand_shell_commands(
    raw: str | list[str | _ShellCommand | None] | None,
) -> list[str | _ShellCommand | None]:
    """Expand string shorthands and update existing command dictionaries in place."""
    if raw is None:
        return []
    commands: list[str | _ShellCommand | None] = [raw] if isinstance(raw, str) else raw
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
    p: dict[str, t.Any] | str | list[str | _ShellCommand | None] | None,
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
    if "window_name" in workspace_dict and isinstance(
        workspace_dict["window_name"], str
    ):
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

    # Desugar synchronize shorthand into options / options_after
    if "synchronize" in workspace_dict:
        sync = workspace_dict.pop("synchronize")
        if sync is True or sync == "before":
            workspace_dict.setdefault("options", {})["synchronize-panes"] = "on"
        elif sync == "after":
            workspace_dict.setdefault("options_after", {})["synchronize-panes"] = "on"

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

    for _hook_key in (
        "on_project_start",
        "on_project_restart",
        "on_project_exit",
        "on_project_stop",
    ):
        if _hook_key in workspace_dict:
            _hook_val = workspace_dict[_hook_key]
            if isinstance(_hook_val, str):
                workspace_dict[_hook_key] = expandshell(_hook_val)
            elif isinstance(_hook_val, list):
                workspace_dict[_hook_key] = [expandshell(v) for v in _hook_val]

    if "shell_command" in workspace_dict and isinstance(
        workspace_dict["shell_command"],
        str,
    ):
        workspace_dict["shell_command"] = [workspace_dict["shell_command"]]

    if "shell_command_before" in workspace_dict:
        shell_command_before = workspace_dict["shell_command_before"]

        workspace_dict["shell_command_before"] = expand_cmd(shell_command_before)

    if "shell_command_after" in workspace_dict:
        shell_command_after = workspace_dict["shell_command_after"]

        workspace_dict["shell_command_after"] = expand_cmd(shell_command_after)

    # Desugar pane title session-level config into per-window options
    _VALID_PANE_TITLE_POSITIONS = {"top", "bottom", "off"}
    if workspace_dict.get("enable_pane_titles") and "windows" in workspace_dict:
        position = workspace_dict.pop("pane_title_position", "top")
        if position not in _VALID_PANE_TITLE_POSITIONS:
            logger.warning(
                "invalid pane_title_position %r, expected one of %s; "
                "defaulting to 'top'",
                position,
                _VALID_PANE_TITLE_POSITIONS,
            )
            position = "top"
        fmt = workspace_dict.pop(
            "pane_title_format",
            "#{pane_index}: #{pane_title}",
        )
        workspace_dict.pop("enable_pane_titles")
        for window in workspace_dict["windows"]:
            window.setdefault("options", {})
            window["options"].setdefault("pane-border-status", position)
            window["options"].setdefault("pane-border-format", fmt)
    elif "enable_pane_titles" in workspace_dict:
        workspace_dict.pop("enable_pane_titles")
        workspace_dict.pop("pane_title_position", None)
        workspace_dict.pop("pane_title_format", None)

    # recurse into window and pane workspace items
    if "windows" in workspace_dict:
        workspace_dict["windows"] = [
            expand(window, parent=workspace_dict)
            for window in workspace_dict["windows"]
        ]
    elif "panes" in workspace_dict:
        pane_dicts = workspace_dict["panes"]
        for pane_idx, pane_dict in enumerate(pane_dicts):
            pane_dicts[pane_idx] = {}
            pane_dicts[pane_idx].update(expand_cmd(pane_dict))
        workspace_dict["panes"] = [
            expand(pane, parent=workspace_dict) for pane in pane_dicts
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

        # If panes were NOT specified for a window, assume that a single pane
        # with no shell commands is desired
        if "panes" not in window_dict:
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
