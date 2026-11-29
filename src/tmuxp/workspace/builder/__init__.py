"""Workspace builders: turn a workspace ``dict`` into a tmux session.

:class:`~tmuxp.workspace.builder.classic.ClassicWorkspaceBuilder` is the default
implementation. It builds both workspaces hydrated by
:mod:`tmuxp.workspace.loader` and unexpanded ``panes`` / ``shell_command``
shorthands (including :func:`~tmuxp.workspace.freezer.freeze` output). A
workspace may select a different builder with the ``workspace_builder`` key,
resolved by :mod:`tmuxp.workspace.builder.registry`.

``WorkspaceBuilder`` remains importable here as a backwards-compatible alias of
:class:`~tmuxp.workspace.builder.classic.ClassicWorkspaceBuilder`.
"""

from __future__ import annotations

from tmuxp.workspace.builder.classic import (
    ClassicWorkspaceBuilder,
    get_default_columns,
    get_default_rows,
)
from tmuxp.workspace.builder.protocol import WorkspaceBuilderProtocol
from tmuxp.workspace.builder.registry import (
    WORKSPACE_BUILDERS_GROUP,
    available_builders,
    prepended_sys_path,
    resolve_builder_class,
    resolve_builder_paths,
)

# Backwards-compatible alias: the classic builder was historically named
# ``WorkspaceBuilder`` and imported from ``tmuxp.workspace.builder``.
WorkspaceBuilder = ClassicWorkspaceBuilder

__all__ = [
    "WORKSPACE_BUILDERS_GROUP",
    "ClassicWorkspaceBuilder",
    "WorkspaceBuilder",
    "WorkspaceBuilderProtocol",
    "available_builders",
    "get_default_columns",
    "get_default_rows",
    "prepended_sys_path",
    "resolve_builder_class",
    "resolve_builder_paths",
]
