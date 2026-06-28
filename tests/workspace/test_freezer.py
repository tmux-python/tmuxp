"""Tests tmux session freezing functionality for tmuxp."""

from __future__ import annotations

import logging
import typing

import pytest
from libtmux.test.retry import retry_until

from tests.fixtures import utils as test_utils
from tmuxp._internal.config_reader import ConfigReader
from tmuxp.workspace import freezer, loader, validation
from tmuxp.workspace.builder import WorkspaceBuilder

if typing.TYPE_CHECKING:
    import pathlib

    from libtmux.session import Session

    from tests.fixtures.structures import WorkspaceTestData


def test_freeze_config(session: Session) -> None:
    """Test freezing a tmux session."""
    session_config = ConfigReader._from_file(
        test_utils.get_workspace_file("workspace/freezer/sample_workspace.yaml"),
    )

    builder = WorkspaceBuilder(session_config=session_config, server=session.server)
    builder.build(session=session)
    assert session == builder.session

    # Wait for all configured windows to register instead of a fixed sleep.
    expected_windows = len(session_config["windows"])
    retry_until(lambda: len(session.windows) >= expected_windows, 2)

    new_config = freezer.freeze(session)

    validation.validate_schema(new_config)

    # These should dump without an error
    ConfigReader._dump(fmt="json", content=new_config)
    ConfigReader._dump(fmt="yaml", content=new_config)

    # Inline configs should also dump without an error
    compact_config = freezer.inline(new_config)

    ConfigReader._dump(fmt="json", content=compact_config)
    ConfigReader._dump(fmt="yaml", content=compact_config)


"""Tests for :meth:`freezer.inline()`."""

ibefore_workspace = {  # inline config
    "session_name": "sample workspace",
    "start_directory": "~",
    "windows": [
        {
            "shell_command": ["top"],
            "window_name": "editor",
            "panes": [{"shell_command": ["vim"]}, {"shell_command": ['cowsay "hey"']}],
            "layout": "main-vertical",
        },
        {
            "window_name": "logging",
            "panes": [{"shell_command": ["tail -F /var/log/syslog"]}],
        },
        {"options": {"automatic-rename": True}, "panes": [{"shell_command": ["htop"]}]},
    ],
}

iafter_workspace = {
    "session_name": "sample workspace",
    "start_directory": "~",
    "windows": [
        {
            "shell_command": "top",
            "window_name": "editor",
            "panes": ["vim", 'cowsay "hey"'],
            "layout": "main-vertical",
        },
        {"window_name": "logging", "panes": ["tail -F /var/log/syslog"]},
        {"options": {"automatic-rename": True}, "panes": ["htop"]},
    ],
}


def test_inline_workspace() -> None:
    """:meth:`freezer.inline()` shell commands list to string."""
    test_workspace = freezer.inline(ibefore_workspace)
    assert test_workspace == iafter_workspace


def test_export_yaml(
    tmp_path: pathlib.Path,
    config_fixture: WorkspaceTestData,
) -> None:
    """Test exporting a frozen tmux session to YAML."""
    yaml_workspace_file = tmp_path / "config.yaml"

    sample_workspace = freezer.inline(
        config_fixture.sample_workspace.sample_workspace_dict,
    )
    configparser = ConfigReader(sample_workspace)

    yaml_workspace_data = configparser.dump("yaml", indent=2, default_flow_style=False)

    yaml_workspace_file.write_text(yaml_workspace_data, encoding="utf-8")

    new_workspace_data = ConfigReader._from_file(yaml_workspace_file)
    assert config_fixture.sample_workspace.sample_workspace_dict == new_workspace_data


def test_freeze_logs_debug(
    session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """freeze() logs DEBUG with tmux_session extra."""
    session_config = ConfigReader._from_file(
        test_utils.get_workspace_file("workspace/freezer/sample_workspace.yaml"),
    )
    builder = WorkspaceBuilder(session_config=session_config, server=session.server)
    builder.build(session=session)

    # Wait for all configured windows to register instead of a fixed sleep.
    expected_windows = len(session_config["windows"])
    retry_until(lambda: len(session.windows) >= expected_windows, 2)

    with caplog.at_level(logging.DEBUG, logger="tmuxp.workspace.freezer"):
        freezer.freeze(session)

    freeze_records = [r for r in caplog.records if r.msg == "freezing session"]
    assert len(freeze_records) >= 1
    assert hasattr(freeze_records[0], "tmux_session")

    window_records = [r for r in caplog.records if r.msg == "frozen window"]
    assert len(window_records) >= 1
    assert hasattr(window_records[0], "tmux_window")


def test_freeze_preserves_window_user_options_and_empty_name(
    session: Session,
) -> None:
    """Freeze window @ user options as strings and empty window names as ''."""
    window = session.active_window
    window.set_option("automatic-rename", "off")
    window.rename_window("")
    window.set_option("@badge", "007")
    window.set_option("@enabled", "on")

    frozen = freezer.freeze(session)
    validation.validate_schema(frozen)

    yaml_text = ConfigReader._dump(fmt="yaml", content=frozen)
    reloaded = ConfigReader._load(fmt="yaml", content=yaml_text)
    expanded = loader.expand(reloaded)

    frozen_window = expanded["windows"][0]
    assert frozen_window["window_name"] == ""
    assert frozen_window["options"]["@badge"] == "007"
    assert frozen_window["options"]["@enabled"] == "on"
