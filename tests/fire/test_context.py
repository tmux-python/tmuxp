"""Working-directory, environment, and shell inheritance from live panes."""

from __future__ import annotations

import json
import pathlib
import shlex
import sys
import typing as t

import pytest

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


@pytest.mark.parametrize(
    ("session", "window", "pane", "expected"),
    [
        pytest.param(
            "./project", None, (None,), ("project",), id="session-relative-to-workspace"
        ),
        pytest.param(
            "{base}/outside",
            None,
            (None,),
            ("outside",),
            id="absolute-session-directory",
        ),
        pytest.param(
            "${FIRE_WORKDIR}",
            None,
            (None,),
            ("outside",),
            id="expanded-session-directory",
        ),
        pytest.param(
            "~/home-project",
            None,
            (None,),
            ("{home}/home-project",),
            id="home-relative-session",
        ),
        pytest.param(
            "./project",
            "{base}/outside",
            (None,),
            ("outside",),
            id="absolute-window-overrides-session",
        ),
        pytest.param(
            "./project",
            "./nested",
            (None,),
            ("project/nested",),
            id="dot-window-relative-to-session",
        ),
        pytest.param(
            "./project",
            "nested",
            (None,),
            ("project/nested",),
            id="bare-window-relative-to-session",
        ),
        pytest.param(
            "./project",
            "./nested",
            ("../sibling",),
            ("project/sibling",),
            id="pane-parent-path",
        ),
        pytest.param(
            "./project",
            "./nested",
            ("{base}/outside",),
            ("outside",),
            id="first-pane-overrides-window",
        ),
        pytest.param(
            "./project",
            "./nested",
            (None, "{base}/outside"),
            ("project/nested", "outside"),
            id="split-pane-overrides-window",
        ),
        pytest.param(
            "./project",
            "./nested",
            ("{base}/outside", None),
            ("outside", "project/nested"),
            id="split-inherits-window-beside-overridden-first-pane",
        ),
        pytest.param(
            "./shortcut",
            None,
            (None,),
            ("outside",),
            id="physical-directory-through-symlink",
        ),
        pytest.param(
            "./with spaces",
            None,
            (None, None),
            ("with spaces", "with spaces"),
            id="spaces-in-inherited-directory",
        ),
        pytest.param(
            None, None, (None,), ("{cli}",), id="omitted-directory-uses-launch-cwd"
        ),
    ],
)
def test_working_directory(
    workspace: WorkspaceRun,
    session: str | None,
    window: str | None,
    pane: tuple[str | None, ...],
    expected: tuple[str, ...],
) -> None:
    """Check native cwd for each pane, including first-pane and split paths."""
    base = workspace.directory / "project-files"
    home = pathlib.Path(workspace.env["HOME"])
    for path in ("project/nested", "project/sibling", "outside", "with spaces"):
        (base / path).mkdir(parents=True)
    (home / "home-project").mkdir()
    (base / "shortcut").symlink_to(base / "outside")
    workspace.env["FIRE_WORKDIR"] = str(base / "outside")
    names = {
        "{base}": str(base),
        "{home}": str(home),
        "{cli}": str(workspace.directory),
    }

    def path_value(value: str) -> str:
        for token, path in names.items():
            value = value.replace(token, path)
        return value

    panes = [
        {} if value is None else {"start_directory": path_value(value)}
        for value in pane
    ]
    window_config: dict[str, object] = {"window_name": "cwd", "panes": panes}
    if window is not None:
        window_config["start_directory"] = path_value(window)
    config: dict[str, object] = {"session_name": "fire", "windows": [window_config]}
    if session is not None:
        config["start_directory"] = path_value(session)
    source = workspace.write("project-files/workspace.json", config)
    workspace.load(source)
    expected_paths = [str((base / path_value(value)).resolve()) for value in expected]
    workspace.observe(
        "pane physical directories",
        workspace.panes("fire:cwd", "#{pane_current_path}"),
        expected_paths,
    )


def _record(destination: pathlib.Path) -> str:
    code = (
        "import json, os, pathlib, sys\n"
        "path = pathlib.Path(sys.argv[1])\n"
        "pending = path.with_suffix('.pending')\n"
        "pending.write_text(json.dumps([os.environ.get('FIRE_VALUE'),"
        " os.environ.get('TMUX_PANE'), os.getcwd()]))\n"
        "pending.replace(path)\n"
    )
    return shlex.join([sys.executable, "-I", "-c", code, str(destination)])


@pytest.mark.parametrize(
    ("session", "window", "pane_values", "expected"),
    [
        pytest.param(
            "session", None, (None,), ("session",), id="inherit-session-environment"
        ),
        pytest.param(
            "session",
            "window",
            (None,),
            ("window",),
            id="window-overrides-session-environment",
        ),
        pytest.param(
            "session",
            "window",
            ("first",),
            ("first",),
            id="first-pane-overrides-environment",
        ),
        pytest.param(
            "session",
            "window",
            (None, "split"),
            ("window", "split"),
            id="split-overrides-environment",
        ),
        pytest.param(
            "session",
            None,
            ("", None),
            ("", "session"),
            id="explicit-empty-environment",
        ),
        pytest.param(
            None,
            "quarter 2 # build",
            (None,),
            ("quarter 2 # build",),
            id="environment-keeps-literal-spaces",
        ),
        pytest.param(
            "${FIRE_FROM_PARENT}",
            None,
            (None,),
            ("from-launcher",),
            id="environment-expansion",
        ),
        pytest.param(
            "./local",
            None,
            (None,),
            ("{base}/local",),
            id="relative-session-environment-path",
        ),
    ],
)
def test_child_environment(
    workspace: WorkspaceRun,
    session: str | None,
    window: str | None,
    pane_values: tuple[str | None, ...],
    expected: tuple[str, ...],
) -> None:
    """Let controlled children report what their shells actually inherited."""
    workspace.env["FIRE_FROM_PARENT"] = "from-launcher"
    workspace.env.pop("FIRE_VALUE", None)
    panes: list[dict[str, object]] = []
    receipts: list[pathlib.Path] = []
    for index, value in enumerate(pane_values):
        receipt = workspace.directory / f"environment-{index}.json"
        receipts.append(receipt)
        pane: dict[str, object] = {"shell_command": _record(receipt)}
        if value is not None:
            pane["environment"] = {"FIRE_VALUE": value}
        panes.append(pane)
    window_config: dict[str, object] = {"window_name": "environment", "panes": panes}
    if window is not None:
        window_config["environment"] = {"FIRE_VALUE": window}
    config: dict[str, object] = {"session_name": "fire", "windows": [window_config]}
    if session is not None:
        config["environment"] = {"FIRE_VALUE": session}
    workspace.load(workspace.write("environment.json", config))
    targets = workspace.panes("fire:environment")
    for target, path, value in zip(targets, receipts, expected, strict=True):
        workspace.observe(
            f"{target} actual child context",
            json.loads(workspace.read_result(path)),
            [
                value.replace("{base}", str(workspace.directory)),
                target,
                str(workspace.directory),
            ],
        )


@pytest.mark.parametrize(
    "override", [False, True], ids=["window-shell-default", "first-pane-shell-override"]
)
def test_shipped_shell_launcher(workspace: WorkspaceRun, override: bool) -> None:
    """Observe the selected custom launcher before it enters an interactive shell."""
    window_receipt = workspace.directory / "window-shell.json"
    pane_receipt = workspace.directory / "pane-shell.json"
    window: dict[str, object] = {
        "window_name": "shell",
        "window_shell": _record(window_receipt) + "; exec /bin/sh -i",
        "panes": [
            {"shell": _record(pane_receipt) + "; exec /bin/sh -i"} if override else None
        ],
    }
    workspace.env.pop("FIRE_VALUE", None)
    workspace.load(
        workspace.write("shell.json", {"session_name": "fire", "windows": [window]})
    )
    (target,) = workspace.panes("fire:shell")
    receipt = pane_receipt if override else window_receipt
    workspace.observe(
        "selected launcher receipt",
        json.loads(workspace.read_result(receipt)),
        [None, target, str(workspace.directory)],
    )
    workspace.observe(
        "overridden launcher was not run",
        (window_receipt if override else pane_receipt).exists(),
        False,
    )
