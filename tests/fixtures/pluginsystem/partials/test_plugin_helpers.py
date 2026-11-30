"""Tmuxp test plugin for asserting version constraints."""

from __future__ import annotations

import typing as t

from tmuxp.plugin import TmuxpPlugin

if t.TYPE_CHECKING:
    from typing_extensions import Unpack

    from tmuxp._internal.types import PluginConfigSchema


class MyTestTmuxpPlugin(TmuxpPlugin):
    """Base class for testing tmuxp plugins with version constraints."""

    def __init__(
        self,
        *,
        tmux_version: str | None = None,
        libtmux_version: str | None = None,
        tmuxp_version: str | None = None,
        **config: Unpack[PluginConfigSchema],
    ) -> None:
        super().__init__(**config)

        # WARNING! This should not be done in anything but a test
        if tmux_version:
            self.version_constraints["tmux"]["version"] = tmux_version
        if libtmux_version:
            self.version_constraints["libtmux"]["version"] = libtmux_version
        if tmuxp_version:
            self.version_constraints["tmuxp"]["version"] = tmuxp_version

        self._version_check()
