"""Test for tmuxp configuration import, inlining, expanding and export."""

from __future__ import annotations

import logging
import pathlib
import typing as t

import pytest

from tests.constants import EXAMPLE_PATH
from tmuxp import exc
from tmuxp._internal.config_reader import ConfigReader
from tmuxp.workspace import loader, validation

if t.TYPE_CHECKING:
    from tests.fixtures.structures import WorkspaceTestData


def load_workspace(path: str | pathlib.Path) -> dict[str, t.Any]:
    """Load tmuxp workspace configuration from file."""
    return ConfigReader._from_file(
        pathlib.Path(path) if isinstance(path, str) else path,
    )


def test_export_json(
    tmp_path: pathlib.Path,
    config_fixture: WorkspaceTestData,
) -> None:
    """Test exporting configuration dictionary to JSON."""
    json_workspace_file = tmp_path / "config.json"

    configparser = ConfigReader(config_fixture.sample_workspace.sample_workspace_dict)

    json_workspace_data = configparser.dump("json", indent=2)

    json_workspace_file.write_text(json_workspace_data, encoding="utf-8")

    new_workspace_data = ConfigReader._from_file(path=json_workspace_file)
    assert config_fixture.sample_workspace.sample_workspace_dict == new_workspace_data


def test_workspace_expand1(config_fixture: WorkspaceTestData) -> None:
    """Expand shell commands from string to list."""
    test_workspace = loader.expand(config_fixture.expand1.before_workspace)
    assert test_workspace == config_fixture.expand1.after_workspace()


def test_workspace_expand2(config_fixture: WorkspaceTestData) -> None:
    """Expand shell commands from string to list."""
    unexpanded_dict = ConfigReader._load(
        fmt="yaml",
        content=config_fixture.expand2.unexpanded_yaml(),
    )
    expanded_dict = ConfigReader._load(
        fmt="yaml",
        content=config_fixture.expand2.expanded_yaml(),
    )
    assert loader.expand(unexpanded_dict) == expanded_dict


"""Test config inheritance for the nested 'start_command'."""

inheritance_workspace_before = {
    "session_name": "sample workspace",
    "start_directory": "/",
    "windows": [
        {
            "window_name": "editor",
            "start_directory": "~",
            "panes": [{"shell_command": ["vim"]}, {"shell_command": ['cowsay "hey"']}],
            "layout": "main-vertical",
        },
        {
            "window_name": "logging",
            "panes": [{"shell_command": ["tail -F /var/log/syslog"]}],
        },
        {"window_name": "shufu", "panes": [{"shell_command": ["htop"]}]},
        {"options": {"automatic-rename": True}, "panes": [{"shell_command": ["htop"]}]},
    ],
}

inheritance_workspace_after = {
    "session_name": "sample workspace",
    "start_directory": "/",
    "windows": [
        {
            "window_name": "editor",
            "start_directory": "~",
            "panes": [{"shell_command": ["vim"]}, {"shell_command": ['cowsay "hey"']}],
            "layout": "main-vertical",
        },
        {
            "window_name": "logging",
            "panes": [{"shell_command": ["tail -F /var/log/syslog"]}],
        },
        {"window_name": "shufu", "panes": [{"shell_command": ["htop"]}]},
        {"options": {"automatic-rename": True}, "panes": [{"shell_command": ["htop"]}]},
    ],
}


def test_inheritance_workspace() -> None:
    """TODO: Create a test to verify workspace config inheritance to object tree."""
    workspace = inheritance_workspace_before

    # TODO: Look at verifying window_start_directory
    # if 'start_directory' in workspace:
    #     session_start_directory = workspace['start_directory']
    # else:
    #     session_start_directory = None

    # for windowconfitem in workspace['windows']:
    #     window_start_directory = None
    #
    #     if 'start_directory' in windowconfitem:
    #         window_start_directory = windowconfitem['start_directory']
    #     elif session_start_directory:
    #         window_start_directory = session_start_directory
    #
    #     for paneconfitem in windowconfitem['panes']:
    #         if 'start_directory' in paneconfitem:
    #             pane_start_directory = paneconfitem['start_directory']
    #         elif window_start_directory:
    #             paneconfitem['start_directory'] = window_start_directory
    #         elif session_start_directory:
    #             paneconfitem['start_directory'] = session_start_directory

    assert workspace == inheritance_workspace_after


def test_shell_command_before(config_fixture: WorkspaceTestData) -> None:
    """Config inheritance for the nested 'start_command'."""
    test_workspace = config_fixture.shell_command_before.config_unexpanded
    test_workspace = loader.expand(test_workspace)

    assert test_workspace == config_fixture.shell_command_before.config_expanded()

    test_workspace = loader.trickle(test_workspace)
    assert test_workspace == config_fixture.shell_command_before.config_after()


def test_in_session_scope(config_fixture: WorkspaceTestData) -> None:
    """Verify shell_command before_session is in session scope."""
    sconfig = ConfigReader._load(
        fmt="yaml",
        content=config_fixture.shell_command_before_session.before,
    )

    validation.validate_schema(sconfig)

    assert loader.expand(sconfig) == sconfig
    assert loader.expand(loader.trickle(sconfig)) == ConfigReader._load(
        fmt="yaml",
        content=config_fixture.shell_command_before_session.expected,
    )


def test_trickle_relative_start_directory(config_fixture: WorkspaceTestData) -> None:
    """Verify tmuxp config proliferates relative start directory to descendants."""
    test_workspace = loader.trickle(config_fixture.trickle.before)
    assert test_workspace == config_fixture.trickle.expected


def test_trickle_window_with_no_pane_workspace() -> None:
    """Verify tmuxp window config automatically infers a single pane."""
    test_yaml = """
    session_name: test_session
    windows:
    - window_name: test_1
      panes:
      - shell_command:
        - ls -l
    - window_name: test_no_panes
    """
    sconfig = ConfigReader._load(fmt="yaml", content=test_yaml)
    validation.validate_schema(sconfig)

    assert loader.expand(loader.trickle(sconfig))["windows"][1]["panes"][0] == {
        "shell_command": [],
    }


def test_expands_blank_panes(config_fixture: WorkspaceTestData) -> None:
    """Expand blank config into full form.

    Handle ``NoneType`` and 'blank'::

    # nothing, None, 'blank'
    'panes': [
        None,
        'blank'
    ]

    # should be blank
    'panes': [
        'shell_command': []
    ]

    Blank strings::

        panes: [
            ''
        ]

        # should output to:
        panes:
            'shell_command': ['']

    """
    yaml_workspace_file = EXAMPLE_PATH / "blank-panes.yaml"
    test_workspace = load_workspace(yaml_workspace_file)
    assert loader.expand(test_workspace) == config_fixture.expand_blank.expected


def test_no_session_name() -> None:
    """Verify exception raised when tmuxp configuration has no session name."""
    yaml_workspace = """
    - window_name: editor
      panes:
      shell_command:
      - tail -F /var/log/syslog
      start_directory: /var/log
    - window_name: logging
      automatic-rename: true
      panes:
      - shell_command:
      - htop
    """

    sconfig = ConfigReader._load(fmt="yaml", content=yaml_workspace)

    with pytest.raises(exc.WorkspaceError) as excinfo:
        validation.validate_schema(sconfig)
        assert excinfo.match(r'requires "session_name"')


def test_no_windows() -> None:
    """Verify exception raised when tmuxp configuration has no windows."""
    yaml_workspace = """
    session_name: test session
    """

    sconfig = ConfigReader._load(fmt="yaml", content=yaml_workspace)

    with pytest.raises(exc.WorkspaceError) as excinfo:
        validation.validate_schema(sconfig)
        assert excinfo.match(r'list of "windows"')


def test_no_window_name() -> None:
    """Verify exception raised when tmuxp config missing window name."""
    yaml_workspace = """
    session_name: test session
    windows:
    - window_name: editor
      panes:
      shell_command:
      - tail -F /var/log/syslog
      start_directory: /var/log
    - automatic-rename: true
      panes:
      - shell_command:
      - htop
    """

    sconfig = ConfigReader._load(fmt="yaml", content=yaml_workspace)

    with pytest.raises(exc.WorkspaceError) as excinfo:
        validation.validate_schema(sconfig)
        assert excinfo.match('missing "window_name"')


def test_replaces_env_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test loading configuration resolves environmental variables."""
    env_key = "TESTHEY92"
    env_val = "HEYO1"
    yaml_workspace = """
    start_directory: {TEST_VAR}/test
    shell_command_before: {TEST_VAR}/test2
    before_script: {TEST_VAR}/test3
    session_name: hi - {TEST_VAR}
    options:
        default-command: {TEST_VAR}/lol
    global_options:
        default-shell: {TEST_VAR}/moo
    windows:
    - window_name: editor
      panes:
      - shell_command:
      - tail -F /var/log/syslog
      start_directory: /var/log
    - window_name: logging @ {TEST_VAR}
      automatic-rename: true
      panes:
      - shell_command:
      - htop
    """.format(TEST_VAR=f"${{{env_key}}}")

    sconfig = ConfigReader._load(fmt="yaml", content=yaml_workspace)

    monkeypatch.setenv(str(env_key), str(env_val))
    sconfig = loader.expand(sconfig)
    assert f"{env_val}/test" == sconfig["start_directory"]
    assert (
        f"{env_val}/test2" in sconfig["shell_command_before"]["shell_command"][0]["cmd"]
    )
    assert f"{env_val}/test3" == sconfig["before_script"]
    assert f"hi - {env_val}" == sconfig["session_name"]
    assert f"{env_val}/moo" == sconfig["global_options"]["default-shell"]
    assert f"{env_val}/lol" == sconfig["options"]["default-command"]
    assert f"logging @ {env_val}" == sconfig["windows"][1]["window_name"]


def test_validate_plugins() -> None:
    """Test validation of plugins loading via tmuxp configuration file."""
    yaml_workspace = """
    session_name: test session
    plugins: tmuxp-plugin-one.plugin.TestPluginOne
    windows:
    - window_name: editor
      panes:
      shell_command:
      - tail -F /var/log/syslog
      start_directory: /var/log
    """

    sconfig = ConfigReader._load(fmt="yaml", content=yaml_workspace)

    with pytest.raises(exc.WorkspaceError) as excinfo:
        validation.validate_schema(sconfig)
        assert excinfo.match("only supports list type")


def test_expand_logs_debug(
    tmp_path: pathlib.Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """expand() logs DEBUG with tmux_session extra."""
    workspace = {"session_name": "test_expand", "windows": [{"window_name": "main"}]}
    with caplog.at_level(logging.DEBUG, logger="tmuxp.workspace.loader"):
        loader.expand(workspace, cwd=str(tmp_path))
    records = [r for r in caplog.records if r.msg == "expanding workspace config"]
    assert len(records) >= 1
    assert getattr(records[0], "tmux_session", None) == "test_expand"


def test_trickle_logs_debug(
    tmp_path: pathlib.Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """trickle() logs DEBUG with tmux_session extra."""
    workspace = {
        "session_name": "test_trickle",
        "windows": [{"window_name": "main", "panes": [{"shell_command": []}]}],
    }
    with caplog.at_level(logging.DEBUG, logger="tmuxp.workspace.loader"):
        loader.trickle(workspace)
    records = [
        r for r in caplog.records if r.msg == "trickling down workspace defaults"
    ]
    assert len(records) >= 1
    assert getattr(records[0], "tmux_session", None) == "test_trickle"


def test_validate_schema_logs_debug(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """validate_schema() logs DEBUG with tmux_session extra."""
    workspace = {
        "session_name": "test_validate",
        "windows": [{"window_name": "main"}],
    }
    with caplog.at_level(logging.DEBUG, logger="tmuxp.workspace.validation"):
        validation.validate_schema(workspace)
    records = [r for r in caplog.records if r.msg == "validating workspace schema"]
    assert len(records) >= 1
    assert getattr(records[0], "tmux_session", None) == "test_validate"


def test_expand_and_trickle_null_empty_panes_and_command_dicts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """expand() and trickle() normalize null/empty panes and single command dicts."""
    monkeypatch.setenv("DEPLOY_ENV", "staging")
    yaml_workspace = """
    session_name: loader_shorthands
    shell_command_before:
      cmd: echo before-${DEPLOY_ENV}
      sleep_after: 0
    windows:
      - window_name: omitted_panes
      - window_name: null_panes
        panes:
      - window_name: empty_panes
        panes: []
      - window_name: single_cmd_dict
        panes:
          - shell_command:
              cmd: ./deploy.sh ${DEPLOY_ENV}
              enter: false
          - shell_command: {}
    """
    raw = ConfigReader._load(fmt="yaml", content=yaml_workspace)
    hydrated = loader.trickle(loader.expand(raw))

    expected_before = {"cmd": "echo before-staging", "sleep_after": 0}
    for idx in (0, 1, 2):
        assert hydrated["windows"][idx]["panes"] == [
            {"shell_command": [expected_before]},
        ]

    assert hydrated["windows"][3]["panes"] == [
        {
            "shell_command": [
                expected_before,
                {"cmd": "./deploy.sh staging", "enter": False},
            ],
        },
        {
            "shell_command": [expected_before],
        },
    ]
    assert loader.expand_cmd(
        {"cmd": "echo ${DEPLOY_ENV}", "enter": False, "focus": True},
    ) == {
        "focus": True,
        "shell_command": [{"cmd": "echo staging", "enter": False}],
    }


@pytest.mark.parametrize(
    ("yaml_workspace", "expected_exc", "match"),
    [
        (
            "session_name: bad\nwindows:\n  - window_name: w\n    panes: 123\n",
            TypeError,
            r"panes must be list or None, got int",
        ),
        (
            (
                "session_name: bad\nwindows:\n  - window_name: w\n"
                "    panes:\n      - 123\n"
            ),
            TypeError,
            r"pane configuration must be str, list, dict, or None, got int",
        ),
        (
            (
                "session_name: bad\nwindows:\n  - window_name: w\n    panes:\n"
                "      - shell_command: 123\n"
            ),
            TypeError,
            r"shell_command must be str, list, dict, or None, got int",
        ),
        (
            (
                "session_name: bad\nwindows:\n  - window_name: w\n    panes:\n"
                "      - shell_command:\n          - true\n"
            ),
            TypeError,
            r"shell_command entries must be str or dict, got bool",
        ),
        (
            (
                "session_name: bad\nwindows:\n  - window_name: w\n    panes:\n"
                "      - shell_command:\n          enter: false\n"
            ),
            ValueError,
            r"shell_command dict entries must include a 'cmd' key",
        ),
        (
            (
                "session_name: bad\nwindows:\n  - window_name: w\n    panes:\n"
                "      - shell_command:\n          cmd: 123\n"
            ),
            TypeError,
            r"shell_command 'cmd' must be str, got int",
        ),
        (
            (
                "session_name: bad\nshell_command_before:\n  enter: false\n"
                "windows:\n  - window_name: w\n"
            ),
            ValueError,
            r"shell_command dict entries must include a 'cmd' key",
        ),
        (
            (
                "session_name: bad\nshell_command_before: 123\n"
                "windows:\n  - window_name: w\n"
            ),
            TypeError,
            r"shell_command_before must be str, list, dict, or None, got int",
        ),
        (
            "session_name: bad\nwindows: 123\n",
            TypeError,
            r"windows must be list or None, got int",
        ),
        (
            "session_name: bad\nwindows:\n  - 123\n",
            TypeError,
            r"window configuration must be dict or None, got int",
        ),
    ],
)
def test_expand_rejects_malformed_panes_and_commands(
    yaml_workspace: str,
    expected_exc: type[Exception],
    match: str,
) -> None:
    """expand() raises TypeError or ValueError on malformed panes/commands."""
    raw = ConfigReader._load(fmt="yaml", content=yaml_workspace)
    with pytest.raises(expected_exc, match=match):
        loader.expand(raw)


def test_expand_and_trickle_omitted_and_null_windows(
    tmp_path: pathlib.Path,
) -> None:
    """Omitted windows, null windows, and null window items default to blank windows."""
    omitted_yaml = """
    session_name: starter
    start_directory: ./app
    suppress_history: false
    shell_command_before: source .venv/bin/activate
    """
    omitted_raw = ConfigReader._load(fmt="yaml", content=omitted_yaml)
    omitted_expanded = loader.expand(omitted_raw, cwd=tmp_path)
    assert "windows" not in omitted_expanded

    omitted_hydrated = loader.trickle(omitted_expanded)
    expected_dir = str((tmp_path / "app").resolve(strict=False))
    assert omitted_hydrated["windows"] == [
        {
            "start_directory": expected_dir,
            "suppress_history": False,
            "panes": [
                {"shell_command": [{"cmd": "source .venv/bin/activate"}]},
            ],
        },
    ]

    null_raw = ConfigReader._load(
        fmt="yaml",
        content="session_name: null_windows\nwindows:\n",
    )
    null_expanded = loader.expand(null_raw, cwd=tmp_path)
    assert null_expanded["windows"] == [{"panes": [{"shell_command": []}]}]
    assert loader.trickle(null_expanded)["windows"] == [
        {"panes": [{"shell_command": []}]},
    ]

    dash_raw = ConfigReader._load(
        fmt="yaml",
        content=(
            "session_name: dash_windows\n"
            "shell_command_before: echo ready\n"
            "windows:\n  -\n  -\n"
        ),
    )
    dash_hydrated = loader.trickle(loader.expand(dash_raw, cwd=tmp_path))
    assert dash_hydrated["windows"] == [
        {"panes": [{"shell_command": [{"cmd": "echo ready"}]}]},
        {"panes": [{"shell_command": [{"cmd": "echo ready"}]}]},
    ]

    assert loader.trickle({"session_name": "direct_null", "windows": None})[
        "windows"
    ] == [{"panes": [{"shell_command": []}]}]
    assert loader.trickle({"session_name": "direct_dash", "windows": [None]})[
        "windows"
    ] == [{"panes": [{"shell_command": []}]}]
    assert (
        loader.trickle(
            loader.expand({"session_name": "explicit_empty", "windows": []}),
        )["windows"]
        == []
    )

    with pytest.raises(TypeError, match=r"windows must be list or None, got int"):
        loader.trickle({"session_name": "bad", "windows": 123})
    with pytest.raises(
        TypeError,
        match=r"window configuration must be dict or None, got int",
    ):
        loader.trickle({"session_name": "bad", "windows": [123]})


def test_trickle_preserves_windowless_custom_workspace_builder() -> None:
    """trickle() leaves omitted windows absent for custom workspace builders."""
    custom = loader.trickle(
        loader.expand(
            {
                "session_name": "custom_builder",
                "workspace_builder": "pkg.mod:CustomBuilder",
            },
        ),
    )
    assert "windows" not in custom

    for builtin in (
        "classic",
        "tmuxp.workspace.builder:WorkspaceBuilder",
        "tmuxp.workspace.builder.WorkspaceBuilder",
        "tmuxp.workspace.builder.classic:ClassicWorkspaceBuilder",
        "tmuxp.workspace.builder.classic.ClassicWorkspaceBuilder",
    ):
        hydrated = loader.trickle(
            loader.expand(
                {
                    "session_name": "builtin_builder",
                    "workspace_builder": builtin,
                },
            ),
        )
        assert hydrated["windows"] == [{"panes": [{"shell_command": []}]}]
