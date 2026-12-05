"""Native geometry, focus, option scope, and index expectations."""

from __future__ import annotations

import typing as t

import pytest

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


def _load_windows(
    workspace: WorkspaceRun, *windows: dict[str, object], **session: object
) -> None:
    source = workspace.write(
        "layout.json", {"session_name": "fire", "windows": windows, **session}
    )
    workspace.load(source)


@pytest.mark.parametrize(
    ("layout", "positions"),
    [
        pytest.param(
            "even-horizontal", [(0, 0), (27, 0), (54, 0)], id="three-panes-across"
        ),
        pytest.param("even-vertical", [(0, 0), (0, 8), (0, 16)], id="three-panes-down"),
        pytest.param(
            "main-vertical", [(0, 0), (41, 0), (41, 12)], id="main-pane-beside-two"
        ),
        pytest.param(
            "tiled", [(0, 0), (40, 0), (0, 12), (40, 12)], id="four-panes-in-grid"
        ),
    ],
)
def test_native_layout(
    workspace: WorkspaceRun, layout: str, positions: list[tuple[int, int]]
) -> None:
    """Verify native positions for the configured tiling strategy."""
    _load_windows(
        workspace,
        {
            "window_name": "tiles",
            "layout": layout,
            "options": {"main-pane-width": 40, "main-pane-height": 12},
            "panes": [None] * len(positions),
        },
    )
    rows = workspace.panes("fire:tiles", "#{pane_left} #{pane_top}")
    actual = [tuple(map(int, row.split())) for row in rows]
    workspace.observe("native pane positions", actual, positions)


def test_main_horizontal_balances_two_panes_below_main_pane(
    workspace: WorkspaceRun,
) -> None:
    """Give the main pane the full width and balance the panes below it."""
    _load_windows(
        workspace,
        {
            "window_name": "tiles",
            "layout": "main-horizontal",
            "options": {"main-pane-height": 12},
            "panes": [None, None, None],
        },
    )
    geometry = workspace.panes(
        "fire:tiles", "#{pane_left} #{pane_top} #{pane_width} #{pane_height}"
    )
    workspace.observe("main horizontal pane count", len(geometry), 3)
    main, left, right = [tuple(map(int, row.split())) for row in geometry]
    left_col, left_row, left_width, left_height = left
    right_col, right_row, right_width, right_height = right
    workspace.observe("main pane spans the upper twelve rows", main, (0, 0, 80, 12))
    workspace.observe(
        "left bottom pane origin and height",
        (left_col, left_row, left_height),
        (0, 13, 10),
    )
    workspace.observe(
        "right bottom pane origin and height",
        (right_col, right_row, right_height),
        (left_width + 1, 13, 10),
    )
    workspace.observe(
        "bottom panes and divider fill the width", left_width + right_width + 1, 80
    )
    workspace.observe(
        "bottom panes differ by at most one column",
        abs(left_width - right_width) <= 1,
        True,
    )


def test_default_window_has_one_shell_pane(workspace: WorkspaceRun) -> None:
    """Create the default pane when the panes list is omitted."""
    _load_windows(workspace, {"window_name": "solo"})
    workspace.observe(
        "default pane index", workspace.panes("fire:solo", "#{pane_index}"), ["0"]
    )
    workspace.observe(
        "default pane shell",
        workspace.panes("fire:solo", "#{pane_current_command}"),
        ["sh"],
    )


def test_explicit_window_indices_leave_gaps(workspace: WorkspaceRun) -> None:
    """Preserve sparse explicit indices without adding a temporary window."""
    _load_windows(
        workspace,
        {"window_name": "build", "window_index": 4},
        {"window_name": "observe", "window_index": 7},
    )
    workspace.observe(
        "sparse native indices",
        workspace.windows("fire", "#{window_index}:#{window_name}"),
        ["4:build", "7:observe"],
    )


def test_session_base_index_changes_window_numbering(workspace: WorkspaceRun) -> None:
    """Apply session base-index before creating workspace windows."""
    _load_windows(
        workspace, {"window_name": "a"}, {"window_name": "b"}, options={"base-index": 5}
    )
    workspace.observe(
        "session base indices", workspace.windows("fire", "#{window_index}"), ["5", "6"]
    )


def test_global_pane_base_index_changes_pane_numbering(workspace: WorkspaceRun) -> None:
    """Keep pane order with a nonzero global pane-base-index."""
    _load_windows(
        workspace,
        {"window_name": "a", "panes": [None, None, None]},
        global_options={"pane-base-index": 4},
    )
    workspace.observe(
        "global pane indices",
        workspace.panes("fire:a", "#{pane_index}"),
        ["4", "5", "6"],
    )


def test_global_options_and_local_options_remain_scoped(
    workspace: WorkspaceRun,
) -> None:
    """Apply local status-position while keeping the configured global default."""
    _load_windows(
        workspace,
        {"window_name": "a"},
        global_options={"status-position": "bottom"},
        options={"status-position": "top"},
    )
    workspace.tmux("new-session", "-d", "-s", "peer")
    workspace.observe(
        "local status position",
        workspace.tmux("show-options", "-v", "-t", "fire", "status-position"),
        "top",
    )
    workspace.observe(
        "global status position",
        workspace.tmux("show-options", "-gv", "status-position"),
        "bottom",
    )
    workspace.observe(
        "other session's inherited status position",
        workspace.tmux("show-options", "-Av", "-t", "peer", "status-position"),
        "bottom",
    )


def test_nested_focus_survives_later_window_creation(workspace: WorkspaceRun) -> None:
    """Keep the chosen pane in the chosen window after other panes are built."""
    _load_windows(
        workspace,
        {"window_name": "build"},
        {
            "window_name": "selected",
            "layout": "even-horizontal",
            "focus": True,
            "panes": [None, {"focus": True}, None],
        },
        {"window_name": "later", "panes": [None, None]},
    )
    workspace.observe(
        "active window",
        workspace.tmux("display-message", "-p", "-t", "fire", "#{window_name}"),
        "selected",
    )
    workspace.observe(
        "active pane in selected window",
        workspace.panes("fire:selected", "#{pane_active}"),
        ["0", "1", "0"],
    )


def test_window_focus_is_independent_of_sparse_index_order(
    workspace: WorkspaceRun,
) -> None:
    """Select an explicitly focused window even when its index sorts last."""
    _load_windows(
        workspace,
        {"window_name": "target", "focus": True, "window_index": 7},
        {"window_name": "other", "window_index": 2},
    )
    workspace.observe(
        "focus after explicit reordering",
        workspace.windows("fire", "#{window_index}:#{window_active}"),
        ["2:0", "7:1"],
    )


@pytest.mark.parametrize(
    ("key", "value", "observed"),
    [
        pytest.param("prefix", "C-a", "C-a", id="command-prefix"),
        pytest.param("mouse", True, "on", id="mouse-input-mode"),
        pytest.param("renumber-windows", True, "on", id="renumber-after-removal"),
        pytest.param("status", True, "on", id="enable-status-bar"),
        pytest.param("status-interval", 9, "9", id="status-refresh-interval"),
        pytest.param("display-time", 975, "975", id="message-display-duration"),
        pytest.param("set-titles", True, "on", id="terminal-title-policy"),
        pytest.param("key-table", "copy-mode", "copy-mode", id="initial-key-table"),
    ],
)
def test_session_option(
    workspace: WorkspaceRun, key: str, value: str | bool | int, observed: str
) -> None:
    """Observe each configured session option through native tmux."""
    _load_windows(workspace, {"window_name": "work"}, options={key: value})
    workspace.observe(
        key, workspace.tmux("show-options", "-v", "-t", "fire", key), observed
    )


@pytest.mark.parametrize(
    ("key", "value", "observed", "peer"),
    [
        pytest.param(
            "automatic-rename", True, "on", "off", id="automatic-window-naming"
        ),
        pytest.param(
            "allow-rename", True, "on", "off", id="application-window-renaming"
        ),
        pytest.param(
            "monitor-activity", True, "on", "off", id="monitor-window-activity"
        ),
        pytest.param(
            "monitor-bell", False, "off", "on", id="suppress-window-bell-monitor"
        ),
        pytest.param("remain-on-exit", True, "on", "off", id="retain-exited-pane"),
        pytest.param("mode-keys", "vi", "vi", "emacs", id="copy-mode-key-bindings"),
        pytest.param(
            "alternate-screen", False, "off", "on", id="alternate-screen-policy"
        ),
        pytest.param("clock-mode-style", "12", "12", "24", id="window-clock-style"),
        pytest.param(
            "window-size",
            "largest",
            "largest",
            "smallest",
            id="window-size-client-policy",
        ),
    ],
)
def test_window_option(
    workspace: WorkspaceRun, key: str, value: str | bool, observed: str, peer: str
) -> None:
    """Set a window-local option and check the sibling's value independently."""
    with workspace.config.open("a", encoding="utf-8") as config:
        config.write(f"set-option -gw {key} {peer}\n")
    _load_windows(
        workspace,
        {"window_name": "target", "options": {key: value}},
        {"window_name": "peer"},
    )
    workspace.observe(
        key, workspace.tmux("show-options", "-Aqwv", "-t", "fire:0", key), observed
    )
    workspace.observe(
        "peer effective value",
        workspace.tmux("show-options", "-Aqwv", "-t", "fire:1", key),
        peer,
    )
