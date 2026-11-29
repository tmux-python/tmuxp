"""Configuration import adapters to load teamocil and tmuxinator files in tmuxp."""

from __future__ import annotations

import logging
import typing as t

logger = logging.getLogger(__name__)

if t.TYPE_CHECKING:
    from tmuxp.types import ShellCommandConfig, WindowConfig, WorkspaceConfig


def import_tmuxinator(workspace_dict: dict[str, t.Any]) -> WorkspaceConfig:
    """Convert a `tmuxinator`__ workspace into a tmuxp workspace.

    __ https://github.com/aziz/tmuxinator

    Parameters
    ----------
    workspace_dict : dict
        Loaded tmuxinator YAML or JSON; ``project_name``, ``name``,
        ``project_root``, ``root``, and ``tabs`` are popped in place.

    Returns
    -------
    WorkspaceConfig
        Equivalent tmuxp workspace with ``session_name`` set to ``None`` when
        neither ``project_name`` nor ``name`` was present, and windows mapped
        in iteration order.
    """
    logger.debug(
        "importing tmuxinator workspace",
        extra={
            "tmux_session": workspace_dict.get("project_name")
            or workspace_dict.get("name", ""),
        },
    )

    session_name: str | None
    if "project_name" in workspace_dict:
        session_name = workspace_dict.pop("project_name")
    elif "name" in workspace_dict:
        session_name = workspace_dict.pop("name")
    else:
        session_name = None

    tmuxp_workspace: WorkspaceConfig = {
        "session_name": session_name,
        "windows": [],
    }

    if "project_root" in workspace_dict:
        tmuxp_workspace["start_directory"] = workspace_dict.pop("project_root")
    elif "root" in workspace_dict:
        tmuxp_workspace["start_directory"] = workspace_dict.pop("root")

    if "cli_args" in workspace_dict:
        config_arg: str = workspace_dict["cli_args"]
        if "-f" in config_arg:
            config_arg = config_arg.replace("-f", "").strip()
        tmuxp_workspace["config"] = config_arg
    elif "tmux_options" in workspace_dict:
        tmux_options: str = workspace_dict["tmux_options"]
        if "-f" in tmux_options:
            tmux_options = tmux_options.replace("-f", "").strip()
        tmuxp_workspace["config"] = tmux_options

    if "socket_name" in workspace_dict:
        tmuxp_workspace["socket_name"] = workspace_dict["socket_name"]

    if "tabs" in workspace_dict:
        workspace_dict["windows"] = workspace_dict.pop("tabs")

    if "pre" in workspace_dict and "pre_window" in workspace_dict:
        tmuxp_workspace["shell_command"] = workspace_dict["pre"]

        if isinstance(workspace_dict["pre"], str):
            tmuxp_workspace["shell_command_before"] = [workspace_dict["pre_window"]]
        else:
            tmuxp_workspace["shell_command_before"] = workspace_dict["pre_window"]
    elif "pre" in workspace_dict:
        if isinstance(workspace_dict["pre"], str):
            tmuxp_workspace["shell_command_before"] = [workspace_dict["pre"]]
        else:
            tmuxp_workspace["shell_command_before"] = workspace_dict["pre"]

    if "rbenv" in workspace_dict:
        shell_cmd_before = tmuxp_workspace.get("shell_command_before")
        cmd_list: list[str | ShellCommandConfig | None]
        if shell_cmd_before is None:
            cmd_list = []
        elif isinstance(shell_cmd_before, list):
            cmd_list = shell_cmd_before
        else:
            cmd_list = [shell_cmd_before]
        cmd_list.append("rbenv shell {}".format(workspace_dict["rbenv"]))
        tmuxp_workspace["shell_command_before"] = cmd_list

    for window_item in workspace_dict["windows"]:
        for k, v in window_item.items():
            new_window: WindowConfig = {"window_name": k}

            if isinstance(v, str) or v is None:
                new_window["panes"] = [v]
                tmuxp_workspace["windows"].append(new_window)
                continue
            if isinstance(v, list):
                new_window["panes"] = v
                tmuxp_workspace["windows"].append(new_window)
                continue

            if "pre" in v:
                new_window["shell_command_before"] = v["pre"]
            if "panes" in v:
                new_window["panes"] = v["panes"]
            if "root" in v:
                new_window["start_directory"] = v["root"]

            if "layout" in v:
                new_window["layout"] = v["layout"]
            tmuxp_workspace["windows"].append(new_window)
    return tmuxp_workspace


def import_teamocil(workspace_dict: dict[str, t.Any]) -> WorkspaceConfig:
    """Convert a `teamocil`__ workspace into a tmuxp workspace.

    __ https://github.com/remiprev/teamocil

    Parameters
    ----------
    workspace_dict : dict
        Loaded teamocil YAML or JSON (with or without an outer ``session``
        wrapper); ``root``, ``splits``, ``cmd``, and ``width`` are popped in
        place from the session, window, and pane mappings.

    Returns
    -------
    WorkspaceConfig
        Equivalent tmuxp workspace with windows and panes in source order and
        unsupported pane ``width`` entries stripped.

    Notes
    -----
    Todos:

    - change  'root' to a cd or start_directory
    - width in pane -> main-pain-width
    - with_env_var
    - clear
    - cmd_separator
    """
    _inner = workspace_dict.get("session", workspace_dict)
    logger.debug(
        "importing teamocil workspace",
        extra={"tmux_session": _inner.get("name", "")},
    )

    if "session" in workspace_dict:
        workspace_dict = workspace_dict["session"]

    tmuxp_workspace: WorkspaceConfig = {
        "session_name": workspace_dict.get("name", None),
        "windows": [],
    }

    if "root" in workspace_dict:
        tmuxp_workspace["start_directory"] = workspace_dict.pop("root")

    for w in workspace_dict["windows"]:
        window_dict: WindowConfig = {"window_name": w["name"]}

        if "clear" in w:
            window_dict["clear"] = w["clear"]

        if "filters" in w:
            if w["filters"].get("before"):
                window_dict["shell_command_before"] = w["filters"]["before"]
            if w["filters"].get("after"):
                window_dict["shell_command_after"] = w["filters"]["after"]

        if "root" in w:
            window_dict["start_directory"] = w.pop("root")

        if "splits" in w:
            w["panes"] = w.pop("splits")

        if "panes" in w:
            for p in w["panes"]:
                if "cmd" in p:
                    p["shell_command"] = p.pop("cmd")
                if "width" in p:
                    # TODO support for height/width
                    p.pop("width")
            window_dict["panes"] = w["panes"]

        if "layout" in w:
            window_dict["layout"] = w["layout"]
        tmuxp_workspace["windows"].append(window_dict)

    return tmuxp_workspace
