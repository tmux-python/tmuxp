"""Tests for public workspace ``TypedDict`` schemas in :mod:`tmuxp.types`."""

from __future__ import annotations

import copy
import pathlib
import types
import typing as t

import pytest

from tmuxp._internal.config_reader import ConfigReader
from tmuxp.cli.import_config import ImportConfigFn
from tmuxp.cli.load import load_plugins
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
    __all__ as types_all,
)
from tmuxp.workspace import freezer, importers, loader
from tmuxp.workspace.builder import ClassicWorkspaceBuilder, WorkspaceBuilder
from tmuxp.workspace.options import PaneReadiness, WorkspaceBuilderOptions

if t.TYPE_CHECKING:
    from libtmux.server import Server

RawConfigNode: t.TypeAlias = (
    str | int | float | bool | list["RawConfigNode"] | dict[str, "RawConfigNode"] | None
)
TypeAnnotation: t.TypeAlias = (
    type
    | types.GenericAlias
    | types.UnionType
    | t._SpecialForm
    | str
    | int
    | bool
    | None
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"
EXAMPLE_FILES = sorted(
    [
        REPO_ROOT / ".tmuxp.yaml",
        *(
            p
            for p in EXAMPLES_DIR.iterdir()
            if p.suffix in {".yaml", ".json"} and p.is_file()
        ),
    ],
)


def _contains_any_or_object(tp: TypeAnnotation) -> bool:
    """Return True if ``tp`` or any nested generic argument is ``Any`` or ``object``."""
    if tp is t.Any or tp is object:
        return True
    origin = t.get_origin(tp)
    if origin is t.Any or origin is object:
        return True
    return any(_contains_any_or_object(arg) for arg in t.get_args(tp))


def _assert_shell_command_keys(
    value: RawConfigNode,
    allowed_cmd_keys: set[str],
    required_cmd_keys: frozenset[str],
    source: pathlib.Path,
) -> None:
    """Assert structured command dicts satisfy ``ShellCommandConfig`` key rules."""
    if isinstance(value, dict):
        unknown = set(value.keys()) - allowed_cmd_keys
        assert not unknown, f"{source}: unknown ShellCommandConfig keys {unknown}"
        missing = required_cmd_keys - set(value.keys())
        assert not missing, (
            f"{source}: missing required ShellCommandConfig keys {missing}"
        )
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                unknown = set(item.keys()) - allowed_cmd_keys
                assert not unknown, (
                    f"{source}: unknown ShellCommandConfig keys {unknown}"
                )
                missing = required_cmd_keys - set(item.keys())
                assert not missing, (
                    f"{source}: missing required ShellCommandConfig keys {missing}"
                )


def test_public_types_exports_and_runtime_hints() -> None:
    """Verify public exports on ``tmuxp.types`` and strict runtime type hints."""
    expected_exports = {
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
    }
    assert expected_exports <= set(types_all)

    aliases: tuple[TypeAnnotation, ...] = (
        OptionValue,
        PaneReadinessValue,
        PaneValue,
        ShellCommandValue,
        StrPath,
    )
    for alias in aliases:
        assert not _contains_any_or_object(alias)

    typed_dicts = (
        PluginConfigSchema,
        WorkspaceBuilderOptionsConfig,
        ShellCommandConfig,
        PaneConfig,
        WindowConfig,
        WorkspaceConfig,
    )
    for td_cls in typed_dicts:
        hints = t.get_type_hints(td_cls, include_extras=True)
        assert hints, f"{td_cls.__name__} resolved empty type hints"
        for field_name, field_type in hints.items():
            assert not _contains_any_or_object(field_type), (
                f"{td_cls.__name__}.{field_name} contains Any or object: {field_type!r}"
            )

    workspace_hints = t.get_type_hints(WorkspaceConfig)
    window_hints = t.get_type_hints(WindowConfig)
    assert workspace_hints["plugins"] == list[str]
    assert window_hints["window_name"] == (str | None)
    assert list[str | ShellCommandConfig | None] in t.get_args(PaneValue)

    assert WorkspaceConfig.__required_keys__ == frozenset({"session_name", "windows"})
    assert WindowConfig.__required_keys__ == frozenset()
    assert PaneConfig.__required_keys__ == frozenset()
    assert ShellCommandConfig.__required_keys__ == frozenset({"cmd"})

    assert "suppress_history" not in ShellCommandConfig.__annotations__
    assert not (
        {"enter", "sleep_before", "sleep_after"} & set(WindowConfig.__annotations__)
    )
    assert not (
        {"enter", "sleep_before", "sleep_after"} & set(WorkspaceConfig.__annotations__)
    )


@pytest.mark.parametrize(
    "example_path",
    EXAMPLE_FILES,
    ids=[p.name for p in EXAMPLE_FILES],
)
def test_shipped_examples_match_typeddict_keys(example_path: pathlib.Path) -> None:
    """Guard against schema drift across every shipped YAML/JSON workspace example."""
    workspace_keys = set(WorkspaceConfig.__annotations__.keys())
    workspace_required = WorkspaceConfig.__required_keys__
    window_keys = set(WindowConfig.__annotations__.keys())
    window_required = WindowConfig.__required_keys__
    pane_keys = set(PaneConfig.__annotations__.keys())
    pane_required = PaneConfig.__required_keys__
    cmd_keys = set(ShellCommandConfig.__annotations__.keys())
    cmd_required = ShellCommandConfig.__required_keys__

    data = ConfigReader._from_file(example_path)
    unknown_top = set(data.keys()) - workspace_keys
    assert not unknown_top, (
        f"{example_path}: unknown WorkspaceConfig keys {unknown_top}"
    )
    missing_top = workspace_required - set(data.keys())
    assert not missing_top, (
        f"{example_path}: missing required WorkspaceConfig keys {missing_top}"
    )

    for sc_key in ("shell_command", "shell_command_before"):
        if sc_key in data:
            _assert_shell_command_keys(
                data[sc_key],
                cmd_keys,
                cmd_required,
                example_path,
            )

    for window in data.get("windows", []):
        assert isinstance(window, dict)
        unknown_win = set(window.keys()) - window_keys
        assert not unknown_win, (
            f"{example_path}: unknown WindowConfig keys {unknown_win}"
        )
        missing_win = window_required - set(window.keys())
        assert not missing_win, (
            f"{example_path}: missing required WindowConfig keys {missing_win}"
        )
        for sc_key in ("shell_command", "shell_command_before", "shell_command_after"):
            if sc_key in window:
                _assert_shell_command_keys(
                    window[sc_key],
                    cmd_keys,
                    cmd_required,
                    example_path,
                )

        for pane in window.get("panes", []):
            if isinstance(pane, dict):
                unknown_pane = set(pane.keys()) - pane_keys
                assert not unknown_pane, (
                    f"{example_path}: unknown PaneConfig keys {unknown_pane}"
                )
                missing_pane = pane_required - set(pane.keys())
                assert not missing_pane, (
                    f"{example_path}: missing required PaneConfig keys {missing_pane}"
                )
                for sc_key in ("shell_command", "shell_command_before"):
                    if sc_key in pane:
                        _assert_shell_command_keys(
                            pane[sc_key],
                            cmd_keys,
                            cmd_required,
                            example_path,
                        )
            elif isinstance(pane, list):
                _assert_shell_command_keys(pane, cmd_keys, cmd_required, example_path)


def test_typed_workspace_config_importers() -> None:
    """Verify importers return ``WorkspaceConfig`` and conform to ``ImportConfigFn``."""
    mux_fn: ImportConfigFn = importers.import_tmuxinator
    teamocil_fn: ImportConfigFn = importers.import_teamocil

    mux_result: WorkspaceConfig = mux_fn(
        {
            "project_name": "typed-mux",
            "project_root": "~/work",
            "tmux_options": "-f ~/.tmux.alt.conf",
            "socket_name": "mux-sock",
            "pre": "echo session-pre",
            "pre_window": "echo window-pre",
            "rbenv": "3.3.0",
            "windows": [
                {"editor": {"layout": "main-vertical", "panes": ["vim", None]}},
            ],
        },
    )
    assert mux_result["session_name"] == "typed-mux"
    assert mux_result.get("config") == "~/.tmux.alt.conf"
    assert set(mux_result.keys()) <= set(WorkspaceConfig.__annotations__.keys())

    teamocil_result: WorkspaceConfig = teamocil_fn(
        {
            "session": {
                "name": "typed-teamocil",
                "root": "~/code",
                "windows": [
                    {
                        "name": "dev",
                        "clear": True,
                        "filters": {
                            "before": ["echo before"],
                            "after": ["echo after"],
                        },
                        "panes": [
                            {"cmd": "echo hi", "focus": True, "target": "bottom"}
                        ],
                    },
                ],
            },
        },
    )
    assert teamocil_result["session_name"] == "typed-teamocil"
    assert set(teamocil_result.keys()) <= set(WorkspaceConfig.__annotations__.keys())
    for win in teamocil_result["windows"]:
        assert set(win.keys()) <= set(WindowConfig.__annotations__.keys())
        for pane in win.get("panes", []):
            if isinstance(pane, dict):
                assert set(pane.keys()) <= set(PaneConfig.__annotations__.keys())


def test_typed_workspace_config_load_plugins_and_freezer_inline(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify ``load_plugins`` and ``freezer.inline`` accept ``WorkspaceConfig``."""
    plugin_module = tmp_path / "typed_dummy_plugin.py"
    plugin_module.write_text(
        "from tmuxp.plugin import TmuxpPlugin\n"
        "class DummyPlugin(TmuxpPlugin):\n"
        "    def __init__(self) -> None:\n"
        "        super().__init__(plugin_name='typed-dummy-plugin')\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    typed_minimal: WorkspaceConfig = {
        "session_name": "minimal-typed",
        "plugins": ["typed_dummy_plugin.DummyPlugin"],
        "windows": [
            {
                "panes": [
                    None,
                    [None],
                    {"shell_command": ["echo inlined"]},
                ],
            },
        ],
    }

    loaded = load_plugins(typed_minimal)
    assert len(loaded) == 1
    assert loaded[0].plugin_name == "typed-dummy-plugin"

    inlined = freezer.inline(copy.deepcopy(typed_minimal))
    assert inlined["windows"][0]["panes"][2] == "echo inlined"


def test_typed_workspace_config_with_builder(
    server: Server,
    tmp_path: pathlib.Path,
) -> None:
    """Pass a typed ``WorkspaceConfig`` directly to ``WorkspaceBuilder`` and build."""
    typed_cfg: WorkspaceConfig = {
        "session_name": "typed-session",
        "start_directory": tmp_path,
        "environment": {"TYPED_ENV": "1"},
        "options": {"history-limit": 2000},
        "suppress_history": True,
        "workspace_builder": "classic",
        "workspace_builder_paths": [tmp_path],
        "workspace_builder_options": {"pane_readiness": "never"},
        "windows": [
            {
                "window_name": "typed-win",
                "window_index": 5,
                "start_directory": str(tmp_path),
                "layout": "even-horizontal",
                "panes": [
                    {
                        "shell_command": [
                            {
                                "cmd": "printf 'ready'",
                                "enter": True,
                                "sleep_before": 0,
                                "sleep_after": 0,
                            },
                        ],
                        "enter": True,
                        "sleep_before": 0,
                        "sleep_after": 0,
                        "focus": True,
                    },
                    {
                        "shell": "sh",
                        "shell_command": [],
                    },
                ],
            },
        ],
    }

    parsed_opts = WorkspaceBuilderOptions.from_config(typed_cfg)
    assert parsed_opts.pane_readiness is PaneReadiness.NEVER

    # Verify WorkspaceBuilder accepts WorkspaceConfig directly without dict() cast.
    direct_cfg: WorkspaceConfig = {
        "session_name": "typed-direct",
        "workspace_builder_options": {"pane_readiness": False},
        "windows": [
            {
                "window_name": "main",
                "window_index": 3,
                "panes": [
                    {
                        "shell": "sh",
                        "shell_command": [],
                        "sleep_before": 0,
                    },
                ],
            },
        ],
    }
    direct_builder = WorkspaceBuilder(session_config=direct_cfg, server=server)
    assert isinstance(direct_builder, ClassicWorkspaceBuilder)
    try:
        direct_builder.build()
        assert direct_builder.session.name == "typed-direct"
        assert [w.window_index for w in direct_builder.session.windows] == ["3"]
    finally:
        if direct_builder._session is not None:
            direct_builder.session.kill()

    # Also verify expand -> trickle -> ClassicWorkspaceBuilder round-trip.
    serializable_cfg = copy.deepcopy(typed_cfg)
    serializable_cfg["start_directory"] = str(tmp_path)
    serializable_cfg["workspace_builder_paths"] = [str(tmp_path)]
    dumped = ConfigReader(serializable_cfg).dump("yaml")
    assert "session_name: typed-session" in dumped

    expanded = loader.trickle(loader.expand(serializable_cfg, cwd=tmp_path))
    builder = ClassicWorkspaceBuilder(session_config=expanded, server=server)
    try:
        builder.build()
        assert builder.session.name == "typed-session"
        win = builder.session.windows.get(window_name="typed-win")
        assert win is not None
        assert win.window_index == "5"
        assert len(win.panes) == 2
    finally:
        if builder._session is not None:
            builder.session.kill()
