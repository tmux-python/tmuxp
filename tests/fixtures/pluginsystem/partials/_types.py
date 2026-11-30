"""Version overrides for the plugin compatibility fixtures."""

from __future__ import annotations

from typing import NotRequired

from tmuxp._internal.types import PluginConfigSchema


class PluginTestConfigSchema(PluginConfigSchema):
    """Plugin settings plus the runtime versions simulated by the fixture."""

    tmux_version: NotRequired[str]
    libtmux_version: NotRequired[str]
    tmuxp_version: NotRequired[str]
