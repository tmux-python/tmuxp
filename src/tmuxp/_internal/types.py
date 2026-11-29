"""Internal re-exports of :mod:`tmuxp.types` annotations.

Prefer importing public workspace and plugin schemas from :mod:`tmuxp.types`.

Examples
--------
>>> from tmuxp._internal.types import PluginConfigSchema, WorkspaceConfig
>>> cfg: WorkspaceConfig = {
...     "session_name": "dev",
...     "windows": [{"window_name": "editor", "panes": ["vim"]}],
... }
>>> cfg["session_name"]
'dev'
"""

from __future__ import annotations

import logging

from tmuxp.types import (
    OptionValue,
    PaneConfig,
    PaneReadinessValue,
    PaneValue,
    PluginConfigSchema,
    ShellCommandConfig,
    ShellCommandValue,
    StrPath,
    WindowConfig,
    WorkspaceBuilderOptionsConfig,
    WorkspaceConfig,
)

logger = logging.getLogger(__name__)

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
