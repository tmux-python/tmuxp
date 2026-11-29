"""Tmux session freezing functionality for tmuxp."""

from __future__ import annotations

import logging
import typing as t

logger = logging.getLogger(__name__)

if t.TYPE_CHECKING:
    from libtmux.pane import Pane
    from libtmux.session import Session
    from libtmux.window import Window


def inline(workspace_dict: dict[str, t.Any]) -> t.Any:
    """Collapse single-item command lists and pane mappings into shorthands.

    Mutates ``workspace_dict`` recursively, compacting single-entry
    ``shell_command`` and ``shell_command_before`` lists such as :func:`freeze`
    output. When called on a full workspace dictionary, the result can be
    serialized to YAML or JSON, or passed directly to
    :class:`~tmuxp.workspace.builder.classic.ClassicWorkspaceBuilder`.

    Parameters
    ----------
    workspace_dict : dict
        Workspace or pane mapping to compact in place.

    Returns
    -------
    dict[str, Any] | Any
        Compacted workspace mapping, or the unwrapped command value when called
        on a single-key pane mapping.

    Examples
    --------
    >>> from tmuxp.workspace.freezer import inline
    >>> inline(
    ...     {
    ...         "session_name": "demo",
    ...         "windows": [
    ...             {
    ...                 "window_name": "main",
    ...                 "panes": [{"shell_command": ["htop"]}],
    ...             },
    ...         ],
    ...     }
    ... )
    {'session_name': 'demo', 'windows': [{'window_name': 'main', 'panes': ['htop']}]}
    """
    if (
        "shell_command" in workspace_dict
        and isinstance(workspace_dict["shell_command"], list)
        and len(workspace_dict["shell_command"]) == 1
    ):
        workspace_dict["shell_command"] = workspace_dict["shell_command"][0]

        if len(workspace_dict.keys()) == 1:
            return workspace_dict["shell_command"]
    if (
        "shell_command_before" in workspace_dict
        and isinstance(workspace_dict["shell_command_before"], list)
        and len(workspace_dict["shell_command_before"]) == 1
    ):
        workspace_dict["shell_command_before"] = workspace_dict["shell_command_before"][
            0
        ]

    # recurse into window and pane workspace items
    if "windows" in workspace_dict:
        workspace_dict["windows"] = [
            inline(window) for window in workspace_dict["windows"]
        ]
    if "panes" in workspace_dict:
        workspace_dict["panes"] = [inline(pane) for pane in workspace_dict["panes"]]

    return workspace_dict


def freeze(session: Session) -> dict[str, t.Any]:
    """Snapshot a live tmux session into a workspace dictionary.

    The returned dictionary can be compacted with :func:`inline`, serialized to
    YAML or JSON, or passed directly to
    :class:`~tmuxp.workspace.builder.classic.ClassicWorkspaceBuilder` without
    calling :func:`~tmuxp.workspace.loader.expand`.

    Parameters
    ----------
    session : :class:`libtmux.Session`
        Live tmux session to inspect.

    Returns
    -------
    dict
        Workspace dictionary capturing windows, layouts, options, paths, and
        active commands.
    """
    logger.debug("freezing session", extra={"tmux_session": session.session_name})

    session_config: dict[str, t.Any] = {
        "session_name": session.session_name,
        "windows": [],
    }

    for window in session.windows:
        window_config: dict[str, t.Any] = {
            "options": window.show_options(),
            "window_name": window.name,
            "layout": window.window_layout,
            "panes": [],
        }

        if getattr(window, "window_active", "0") == "1":
            window_config["focus"] = "true"

        # If all panes have same path, set 'start_directory' instead
        # of using 'cd' shell commands.
        def pane_has_same_path(window: Window, pane: Pane) -> bool:
            return window.panes[0].pane_current_path == pane.pane_current_path

        if all(pane_has_same_path(window=window, pane=pane) for pane in window.panes):
            window_config["start_directory"] = window.panes[0].pane_current_path

        for pane in window.panes:
            pane_config: str | dict[str, t.Any] = {"shell_command": []}
            assert isinstance(pane_config, dict)

            if "start_directory" not in window_config and pane.pane_current_path:
                pane_config["shell_command"].append("cd " + pane.pane_current_path)

            if getattr(pane, "pane_active", "0") == "1":
                pane_config["focus"] = "true"

            current_cmd = pane.pane_current_command

            def filter_interpreters_and_shells(current_cmd: str | None) -> bool:
                return current_cmd is not None and (
                    current_cmd.startswith("-")
                    or any(
                        current_cmd.endswith(cmd) for cmd in ["python", "ruby", "node"]
                    )
                )

            if filter_interpreters_and_shells(current_cmd=current_cmd):
                current_cmd = None

            if current_cmd:
                pane_config["shell_command"].append(current_cmd)
            elif not len(pane_config["shell_command"]):
                pane_config = "pane"

            window_config["panes"].append(pane_config)

        session_config["windows"].append(window_config)
        logger.debug(
            "frozen window",
            extra={
                "tmux_session": session.session_name,
                "tmux_window": window.name,
            },
        )

    return session_config
