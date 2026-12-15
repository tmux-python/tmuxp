"""Drive workspace builders and plugins from the public load command."""

from __future__ import annotations

import pathlib
import shlex
import typing as t

import pytest

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


def _config(**settings: object) -> dict[str, object]:
    return {
        "session_name": "extended",
        "windows": [{"window_name": "work", "panes": [None]}],
        **settings,
    }


def _builder(workspace: WorkspaceRun, root: str, label: str) -> None:
    workspace.write(
        f"{root}/fire_builder.py",
        f"""\
from tmuxp.workspace.builder.classic import ClassicWorkspaceBuilder

class Builder(ClassicWorkspaceBuilder):
    def build(self, session=None, append=False):
        super().build(session, append)
        self.session.set_option('@fire_builder', {label!r})
""",
    )


def _mark(workspace: WorkspaceRun) -> str:
    return workspace.tmux("show-options", "-qv", "-t", "extended", "@fire_builder")


def test_builder_import_root_is_relative_to_workspace(workspace: WorkspaceRun) -> None:
    """Select a builder adjacent to the workspace from a different launch cwd."""
    _builder(workspace, "project/extension", "configuration origin")
    _builder(workspace, "extension", "caller origin")
    source = workspace.write(
        "project/work.json",
        _config(
            workspace_builder="fire_builder:Builder",
            workspace_builder_paths="extension",
        ),
    )
    workspace.load(source)
    workspace.observe(
        "builder selected from project", _mark(workspace), "configuration origin"
    )


def test_builder_import_roots_use_declared_precedence(workspace: WorkspaceRun) -> None:
    """Choose the first declared module when both directories contain a builder."""
    _builder(workspace, "second", "fallback")
    _builder(workspace, "first", "preferred")
    source = workspace.write(
        "work.json",
        _config(
            workspace_builder="fire_builder:Builder",
            workspace_builder_paths=["first", "second"],
        ),
    )
    workspace.load(source)
    workspace.observe("declared import precedence", _mark(workspace), "preferred")


def test_builder_lazy_dependency_is_visible_during_actual_build(
    workspace: WorkspaceRun,
) -> None:
    """Import a builder's dependency for the first time inside its build method."""
    workspace.write(
        "extension/fire_dependency.py", "LABEL = 'dependency during build'\n"
    )
    workspace.write(
        "extension/fire_builder.py",
        """\
from tmuxp.workspace.builder.classic import ClassicWorkspaceBuilder

class Builder(ClassicWorkspaceBuilder):
    def build(self, session=None, append=False):
        from fire_dependency import LABEL
        super().build(session, append)
        self.session.set_option('@fire_builder', LABEL)
""",
    )
    source = workspace.write(
        "work.json",
        _config(
            workspace_builder="fire_builder:Builder",
            workspace_builder_paths="extension",
        ),
    )
    workspace.load(source)
    workspace.observe(
        "lazy dependency reached native session",
        _mark(workspace),
        "dependency during build",
    )


def test_workspace_builder_root_expands_owned_environment(
    workspace: WorkspaceRun,
) -> None:
    """Resolve the builder import root from the caller's fixture-supplied variable."""
    _builder(workspace, "builder set", "expanded import path")
    workspace.env["FIRE_BUILDER_PATH"] = str(workspace.directory / "builder set")
    source = workspace.write(
        "work.json",
        _config(
            workspace_builder="fire_builder:Builder",
            workspace_builder_paths=["${FIRE_BUILDER_PATH}"],
        ),
    )
    workspace.load(source)
    workspace.observe(
        "expanded module reached daemon", _mark(workspace), "expanded import path"
    )


def test_builder_import_root_does_not_run_pth_startup(workspace: WorkspaceRun) -> None:
    """Import the chosen builder without running an unrelated .pth startup line."""
    _builder(workspace, "extension", "loaded")
    marker = workspace.directory / "incidental-script-ran"
    workspace.write(
        "extension/unrelated.pth",
        f"import pathlib; pathlib.Path({str(marker)!r}).touch()\n",
    )
    source = workspace.write(
        "work.json",
        _config(
            workspace_builder="fire_builder:Builder",
            workspace_builder_paths="extension",
        ),
    )
    workspace.load(source)
    workspace.observe("chosen builder ran", _mark(workspace), "loaded")
    workspace.observe("unrelated startup file was inert", marker.exists(), False)


@pytest.mark.parametrize(
    ("options", "diagnostic"),
    [
        pytest.param(
            {"workspace_builder_paths": ["extension", "missing"]},
            b"workspace_builder_paths entry is invalid",
            id="later-missing-import-root",
        ),
        pytest.param(
            {"workspace_builder": "fire_builder:artifact"},
            b"not a valid workspace builder",
            id="resolved-object-lacks-builder-interface",
        ),
    ],
)
def test_invalid_extension_is_rejected_before_workspace_command(
    workspace: WorkspaceRun, options: dict[str, object], diagnostic: bytes
) -> None:
    """Reject a bad import root or non-builder object without creating a workspace."""
    _builder(workspace, "extension", "must not build")
    file = workspace.directory / "extension" / "fire_builder.py"
    with file.open("a", encoding="utf-8") as source_file:
        source_file.write("\nartifact = object()\n")
    source = workspace.write(
        "work.json",
        _config(
            **(
                {
                    "workspace_builder": "fire_builder:Builder",
                    "workspace_builder_paths": ["extension"],
                }
                | options
            )
        ),
    )
    result = workspace.cli("load", "-d", "-y", "--no-progress", str(source))
    workspace.observe("rejected builder status", result.returncode, 1)
    workspace.observe("specific builder diagnostic", diagnostic in result.stdout, True)
    workspace.observe(
        "rejected builder started no server", workspace.endpoint.exists(), False
    )


_PLUGIN = """\
import os
from pathlib import Path
from tmuxp.plugin import TmuxpPlugin

def record(line):
    with Path(os.environ['FIRE_PLUGIN_LOG']).open('a', encoding='utf-8') as stream:
        stream.write(line + '\\n')

class Witness(TmuxpPlugin):
    def before_workspace_builder(self, session):
        session.set_environment('FIRE_PLUGIN_VALUE', 'hook started')
        record('before ' + session.name)

    def on_window_create(self, window):
        record(f'create {window.name} {len(window.panes)}')

    def after_window_finished(self, window):
        value = window.show_option('@fire_after')
        record(f'finish {window.name} {len(window.panes)} {value}')

    def before_script(self, session):
        record('complete ' + ','.join(window.name for window in session.windows))

class Later(TmuxpPlugin):
    def __init__(self):
        super().__init__(plugin_name='later-only', tmux_min_version='9999.0')

class Second(TmuxpPlugin):
    def before_workspace_builder(self, session):
        record('second ' + session.name)
"""


def _plugin_config(
    workspace: WorkspaceRun, plugins: list[str], **settings: object
) -> tuple[pathlib.Path, pathlib.Path]:
    workspace.write("extension/fire_plugin.py", _PLUGIN)
    trace = workspace.directory / "hooks"
    workspace.env["FIRE_PLUGIN_LOG"] = str(trace)
    windows = [
        {
            "window_name": "work",
            "panes": [None],
            "options_after": {"@fire_after": "first"},
        }
    ]
    source = workspace.write(
        "work.json",
        _config(
            **(
                {
                    "workspace_builder_paths": "extension",
                    "plugins": plugins,
                    "windows": windows,
                }
                | settings
            )
        ),
    )
    return source, trace


def test_before_builder_hook_changes_environment_of_live_pane(
    workspace: WorkspaceRun,
) -> None:
    """Read an exported value written by a plugin before the pane was created."""
    windows = [
        {
            "window_name": "work",
            "panes": ['printf "%s\\n" "$FIRE_PLUGIN_VALUE" > value'],
            "options_after": {"@fire_after": "shown"},
        }
    ]
    source, _ = _plugin_config(workspace, ["fire_plugin.Witness"], windows=windows)
    workspace.load(source)
    workspace.observe(
        "plugin environment reaches shell",
        workspace.read_result(workspace.directory / "value", ending="\n"),
        "hook started\n",
    )


def test_window_hooks_bracket_splitting_and_options_after(
    workspace: WorkspaceRun,
) -> None:
    """Read real native pane counts and after-options at both phases of a hook."""
    windows = [
        {
            "window_name": "work",
            "panes": [None, None, None],
            "options_after": {"@fire_after": "ready"},
        }
    ]
    source, trace = _plugin_config(workspace, ["fire_plugin.Witness"], windows=windows)
    workspace.load(source)
    workspace.observe(
        "native counts observed across hooks",
        trace.read_text().splitlines(),
        ["before extended", "create work 1", "finish work 3 ready", "complete work"],
    )


def test_completion_hook_sees_all_windows_after_bootstrap(
    workspace: WorkspaceRun,
) -> None:
    """Run bootstrap before the plugin observes the completed workspace."""
    trace = workspace.directory / "hooks"
    script = workspace.write(
        "bootstrap",
        f"#!/bin/sh\nprintf '%s\\n' crossed-bootstrap >> {shlex.quote(str(trace))}\n",
    )
    script.chmod(0o700)
    windows = [
        {"window_name": name, "panes": [None], "options_after": {"@fire_after": "done"}}
        for name in ("build", "inspect")
    ]
    source, _ = _plugin_config(
        workspace,
        ["fire_plugin.Witness"],
        before_script=shlex.quote(str(script)),
        windows=windows,
    )
    workspace.load(source)
    workspace.observe(
        "bootstrap and whole workspace hook order",
        trace.read_text().splitlines(),
        [
            "before extended",
            "crossed-bootstrap",
            "create build 1",
            "finish build 1 done",
            "create inspect 1",
            "finish inspect 1 done",
            "complete build,inspect",
        ],
    )


def test_plugin_order_controls_observed_before_hooks(workspace: WorkspaceRun) -> None:
    """Run both declared plugin hooks in the caller's order."""
    source, trace = _plugin_config(
        workspace, ["fire_plugin.Second", "fire_plugin.Witness"]
    )
    workspace.load(source)
    workspace.observe(
        "first two declared hooks",
        trace.read_text().splitlines()[:2],
        ["second extended", "before extended"],
    )


def test_approved_plugin_skip_still_dispatches_workspace(
    workspace: WorkspaceRun,
) -> None:
    """Skip an incompatible plugin explicitly while retaining a later valid plugin."""
    source, trace = _plugin_config(
        workspace, ["fire_plugin.Later", "fire_plugin.Second"]
    )
    result = workspace.cli(
        "load",
        "-d",
        "--no-progress",
        "-f",
        str(workspace.config),
        str(source),
        stdin=b"y\n",
    )
    workspace.observe("approved skip load status", result.returncode, 0)
    workspace.observe(
        "later compatible plugin ran", trace.read_text(), "second extended\n"
    )
    workspace.observe("workspace was loaded", workspace.windows("extended"), ["work"])


def test_declined_plugin_skip_starts_no_workspace(workspace: WorkspaceRun) -> None:
    """Abort a load if the operator declines to skip an incompatible plugin."""
    source, trace = _plugin_config(
        workspace, ["fire_plugin.Later", "fire_plugin.Second"]
    )
    result = workspace.cli(
        "load",
        "-d",
        "--no-progress",
        "-f",
        str(workspace.config),
        str(source),
        stdin=b"n\n",
    )
    workspace.observe("declined skip load status", result.returncode, 1)
    workspace.observe("no plugin hooks ran", trace.exists(), False)
    workspace.observe("no server started", workspace.endpoint.exists(), False)
