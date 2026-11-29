"""Tmux session freezing functionality for tmuxp."""

from __future__ import annotations

import logging
import typing as t

logger = logging.getLogger(__name__)

if t.TYPE_CHECKING:
    from libtmux.pane import Pane
    from libtmux.session import Session
    from libtmux.window import Window

    from tmuxp.types import WorkspaceConfig


def inline(workspace_dict: WorkspaceConfig | dict[str, t.Any]) -> t.Any:
    """Return workspace with inlined shorthands.

    Opposite of :func:`~tmuxp.workspace.loader.expand`.

    Parameters
    ----------
    workspace_dict : WorkspaceConfig | dict
        Expanded workspace whose single-item command lists are collapsed in
        place.

    Returns
    -------
    dict | str
        Workspace with shorthands inlined, or the bare command when ``workspace_dict``
        held only a single ``shell_command``.
    """
    raw = t.cast("dict[str, t.Any]", workspace_dict)
    if (
        "shell_command" in raw
        and isinstance(raw["shell_command"], list)
        and len(raw["shell_command"]) == 1
    ):
        raw["shell_command"] = raw["shell_command"][0]

        if len(raw.keys()) == 1:
            return raw["shell_command"]
    if (
        "shell_command_before" in raw
        and isinstance(raw["shell_command_before"], list)
        and len(raw["shell_command_before"]) == 1
    ):
        raw["shell_command_before"] = raw["shell_command_before"][0]

    # recurse into window and pane workspace items
    if "windows" in raw:
        raw["windows"] = [inline(window) for window in raw["windows"]]
    if "panes" in raw:
        raw["panes"] = [
            inline(pane) if isinstance(pane, dict) else pane for pane in raw["panes"]
        ]

    return raw


def freeze(session: Session) -> dict[str, t.Any]:
    """Freeze live tmux session into a tmuxp workspace.

    Parameters
    ----------
    session : :class:`libtmux.Session`
        session object

    Returns
    -------
    dict
        tmuxp compatible workspace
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
