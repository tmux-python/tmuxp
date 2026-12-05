"""Load workspaces produced by public format conversion and import commands."""

from __future__ import annotations

import json
import pathlib
import shlex
import typing as t

import pytest
import yaml

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


def _marker(text: str, path: str = "trace") -> str:
    return f"printf '%s\\n' {shlex.quote(text)} >> {shlex.quote(path)}"


def _recorded(workspace: WorkspaceRun, path: pathlib.Path, last: str) -> list[str]:
    return workspace.read_result(path, ending=f"{last}\n").splitlines()


def _convert(
    workspace: WorkspaceRun, source: pathlib.Path, *, cwd: pathlib.Path | None = None
) -> pathlib.Path:
    result = workspace.cli("convert", "-y", str(source), cwd=cwd)
    workspace.observe("conversion status", result.returncode, 0)
    suffix = ".yaml" if source.suffix == ".json" else ".json"
    destination = source.with_suffix(suffix)
    workspace.observe("conversion destination exists", destination.is_file(), True)
    return destination


def _tmuxp(pane: object = None) -> dict[str, object]:
    return {
        "session_name": "migrated",
        "windows": [{"window_name": "build", "panes": [pane]}],
    }


def test_yaml_anchor_environment_reaches_child_after_conversion(
    workspace: WorkspaceRun,
) -> None:
    """Resolve YAML merge anchors to real process environment through JSON load."""
    source = workspace.write(
        "anchored.yaml",
        """
defaults: &defaults
  environment:
    FIRE_QUEUE: 'v2 # enqueue'
session_name: migrated
windows:
  - window_name: build
    panes:
      - <<: *defaults
        shell_command: >-
          printf '%s\\n' "$FIRE_QUEUE" > queue
""",
    )
    workspace.load(_convert(workspace, source))
    workspace.observe(
        "converted child environment",
        workspace.read_result(workspace.directory / "queue", ending="\n"),
        "v2 # enqueue\n",
    )


def test_json_conversion_preserves_shell_punctuation(workspace: WorkspaceRun) -> None:
    """Load a converted command whose colon and hash are meaningful literal bytes."""
    value = "build: $output # owner's lane"
    source = workspace.write("punctuation.json", _tmuxp(_marker(value)))
    workspace.load(_convert(workspace, source))
    workspace.observe(
        "command receipt after YAML load",
        _recorded(workspace, workspace.directory / "trace", value),
        [value],
    )


def test_conversion_does_not_submit_staged_command(workspace: WorkspaceRun) -> None:
    """Round-trip an explicit false Enter flag and submit it separately."""
    command = _marker("released")
    source = workspace.write(
        "staged.json", _tmuxp({"shell_command": command, "enter": False})
    )
    workspace.load(_convert(workspace, source))
    (pane,) = workspace.panes("migrated:build")
    receipt = workspace.directory / "trace"
    workspace.observe("receipt absent before Enter", receipt.exists(), False)
    workspace.tmux("send-keys", "-t", pane, "Enter")
    workspace.observe(
        "command after external Enter",
        _recorded(workspace, receipt, "released"),
        ["released"],
    )


def test_converted_null_pane_is_a_live_shell_next_to_job(
    workspace: WorkspaceRun,
) -> None:
    """Keep a blank pane and run its sibling after YAML null becomes JSON null."""
    source = workspace.write(
        "blank.yml",
        """
session_name: migrated
windows:
  - window_name: build
    panes:
      - null
      - printf '%s\\n' sibling > sibling
""",
    )
    workspace.load(_convert(workspace, source))
    panes = workspace.panes("migrated:build")
    workspace.observe("blank and worker panes", len(panes), 2)
    workspace.send_line(panes[0], _marker("blank-first", "blank"))
    workspace.observe(
        "blank accepted input",
        _recorded(workspace, workspace.directory / "blank", "blank-first"),
        ["blank-first"],
    )
    workspace.observe(
        "sibling ran its own command",
        workspace.read_result(workspace.directory / "sibling", ending="\n"),
        "sibling\n",
    )


def test_conversion_roundtrip_preserves_numeric_window_index(
    workspace: WorkspaceRun,
) -> None:
    """Render YAML then JSON without changing the explicit native window index."""
    source = workspace.write(
        "indexes.json",
        {
            "session_name": "migrated",
            "windows": [{"window_name": "queue", "window_index": 9}],
        },
    )
    intermediate = _convert(workspace, source)
    source.rename(source.with_suffix(".original"))
    converted = _convert(workspace, intermediate)
    workspace.load(converted)
    workspace.observe(
        "native numeric window index",
        workspace.windows("migrated", "#{window_index}:#{window_name}"),
        ["9:queue"],
    )


def test_conversion_keeps_config_relative_directory(workspace: WorkspaceRun) -> None:
    """Keep a config-relative cwd when the converter and loader launch elsewhere."""
    called_from = workspace.directory / "launcher"
    called_from.mkdir()
    source = workspace.write("project/local.json", _tmuxp() | {"start_directory": "./"})
    workspace.load(_convert(workspace, source, cwd=called_from), cwd=called_from)
    workspace.observe(
        "converted project cwd",
        workspace.panes("migrated:build", "#{pane_current_path}"),
        [str(source.parent)],
    )


def test_conversion_keeps_yaml_string_spelled_like_boolean(
    workspace: WorkspaceRun,
) -> None:
    """Keep a quoted YAML scalar's text when it is passed to the pane."""
    source = workspace.write(
        "strings.yaml",
        """
session_name: migrated
environment: {FIRE_VALUE: 'false'}
windows:
  - window_name: build
    panes:
      - 'printf "%s\\n" "$FIRE_VALUE" > result'
""",
    )
    workspace.load(_convert(workspace, source))
    workspace.observe(
        "original string retained",
        workspace.read_result(workspace.directory / "result", ending="\n"),
        "false\n",
    )


def test_convert_bare_name_writes_beside_config_source(workspace: WorkspaceRun) -> None:
    """Resolve a bare workspace name and place the convertible copy next to it."""
    workspace.write("configs/batch.json", _tmuxp())
    result = workspace.cli("convert", "-y", "batch")
    workspace.observe("bare convert status", result.returncode, 0)
    output = workspace.config_dir / "batch.yaml"
    workspace.observe("artifact belongs to config directory", output.is_file(), True)
    workspace.load(output)
    workspace.observe(
        "converted named config is loadable", workspace.windows("migrated"), ["build"]
    )


def test_convert_decline_initial_prompt_never_creates_artifact(
    workspace: WorkspaceRun,
) -> None:
    """Decline conversion before accepting a destination."""
    source = workspace.write("source.json", _tmuxp())
    result = workspace.cli("convert", str(source), stdin=b"n\n")
    workspace.observe("declined conversion status", result.returncode, 0)
    workspace.observe("destination absent", source.with_suffix(".yaml").exists(), False)


def test_convert_decline_final_prompt_keeps_old_artifact(
    workspace: WorkspaceRun,
) -> None:
    """Keep an earlier destination if the operator declines the final write."""
    source = workspace.write("source.json", _tmuxp())
    destination = workspace.write("source.yaml", "# retained\n")
    result = workspace.cli("convert", str(source), stdin=b"y\nn\n")
    workspace.observe("declined write status", result.returncode, 0)
    workspace.observe(
        "previous file after declining", destination.read_text(), "# retained\n"
    )


def test_convert_yes_can_replace_existing_copy_and_keep_source(
    workspace: WorkspaceRun,
) -> None:
    """Overwrite the generated sibling on explicit approval while keeping the source."""
    source = workspace.write("replace.json", _tmuxp())
    original_bytes = source.read_bytes()
    workspace.write("replace.yaml", "# stale conversion\n")
    destination = _convert(workspace, source)
    workspace.observe(
        "source remains byte identical", source.read_bytes().hex(), original_bytes.hex()
    )
    workspace.load(destination)
    workspace.observe(
        "old destination was replaced", workspace.windows("migrated"), ["build"]
    )


@pytest.mark.parametrize(
    ("filename", "text"),
    [
        pytest.param("broken.yaml", "session_name: [", id="malformed-workspace"),
        pytest.param(
            "unsupported.toml",
            'session_name = "migrated"',
            id="unsupported-source-format",
        ),
    ],
)
def test_convert_rejected_input_leaves_no_destination(
    workspace: WorkspaceRun, filename: str, text: str
) -> None:
    """Leave the source intact when parsing or type selection rejects it."""
    source = workspace.write(filename, text)
    result = workspace.cli("convert", "-y", str(source))
    workspace.observe("conversion rejected", result.returncode, 1)
    workspace.observe(
        "only given source matches stem",
        sorted(path.name for path in workspace.directory.glob(f"{source.stem}.*")),
        [filename],
    )
    workspace.observe("source still intact", source.read_text(), text)


def _import(
    workspace: WorkspaceRun,
    dialect: str,
    source: pathlib.Path | str,
    *,
    prefix: str = "json\ny\n",
    destination: str = "imported.json",
) -> pathlib.Path:
    dest = workspace.directory / destination
    result = workspace.cli(
        "import", dialect, str(source), stdin=f"{prefix}{dest}\ny\n".encode()
    )
    workspace.observe("source import status", result.returncode, 0)
    workspace.observe("approved import file exists", dest.is_file(), True)
    return dest


def _tmuxinator(panes: list[object]) -> dict[str, object]:
    return {"name": "imported", "windows": [{"build": panes}]}


def _teamocil(panes: list[object]) -> dict[str, object]:
    return {"name": "imported", "windows": [{"name": "build", "panes": panes}]}


def test_import_tmuxinator_root_is_pane_cwd(workspace: WorkspaceRun) -> None:
    """Load an original tmuxinator input and observe its migrated project root."""
    root = workspace.directory / "source tree"
    root.mkdir()
    source = workspace.write("project.json", _tmuxinator([None]) | {"root": str(root)})
    workspace.load(_import(workspace, "tmuxinator", source))
    workspace.observe(
        "imported root",
        workspace.panes("imported:build", "#{pane_current_path}"),
        [str(root)],
    )


def test_import_tmuxinator_window_root_overrides_project(
    workspace: WorkspaceRun,
) -> None:
    """Use the window's checkout while a sibling uses the project root."""
    project = workspace.directory / "project"
    worktree = workspace.directory / "worktree"
    project.mkdir()
    worktree.mkdir()
    source = workspace.write(
        "project.json",
        {
            "name": "imported",
            "root": str(project),
            "windows": [
                {"build": {"root": str(worktree), "panes": [None]}},
                {"watch": None},
            ],
        },
    )
    workspace.load(_import(workspace, "tmuxinator", source))
    workspace.observe(
        "window override",
        workspace.panes("imported:build", "#{pane_current_path}"),
        [str(worktree)],
    )
    workspace.observe(
        "other window inherits project",
        workspace.panes("imported:watch", "#{pane_current_path}"),
        [str(project)],
    )


def test_import_tmuxinator_pre_runs_before_window_pre_and_body(
    workspace: WorkspaceRun,
) -> None:
    """Keep session and window prefixes in order inside the imported shell."""
    source = workspace.write(
        "project.json",
        {
            "name": "imported",
            "pre": [_marker("session pre")],
            "windows": [
                {"build": {"pre": _marker("window pre"), "panes": [_marker("body")]}}
            ],
        },
    )
    workspace.load(_import(workspace, "tmuxinator", source))
    workspace.observe(
        "imported command chronology",
        _recorded(workspace, workspace.directory / "trace", "body"),
        ["session pre", "window pre", "body"],
    )


def test_import_tmuxinator_legacy_tabs_become_ordered_windows(
    workspace: WorkspaceRun,
) -> None:
    """Keep the order of legacy tabs and dispatch the scalar command."""
    source = workspace.write(
        "legacy.json",
        {
            "project_name": "legacy",
            "tabs": [{"bootstrap": _marker("ready")}, {"watch": None}],
        },
    )
    workspace.load(_import(workspace, "tmuxinator", source))
    workspace.observe(
        "legacy window names", workspace.windows("legacy"), ["bootstrap", "watch"]
    )
    workspace.observe(
        "scalar tab command ran",
        _recorded(workspace, workspace.directory / "trace", "ready"),
        ["ready"],
    )


def test_import_tmuxinator_native_split_applies_layout(workspace: WorkspaceRun) -> None:
    """Keep the imported panes side by side with their own receipts."""
    source = workspace.write(
        "layout.json",
        {
            "name": "imported",
            "windows": [
                {
                    "build": {
                        "layout": "even-horizontal",
                        "panes": [_marker("left", "left"), _marker("right", "right")],
                    }
                }
            ],
        },
    )
    workspace.load(_import(workspace, "tmuxinator", source))
    bounds = workspace.panes("imported:build", "#{pane_left}:#{pane_top}:#{pane_width}")
    workspace.observe("native pane count", len(bounds), 2)
    left, right = [tuple(int(field) for field in pane.split(":")) for pane in bounds]
    left_col, left_row, left_width = left
    right_col, right_row, right_width = right
    workspace.observe("left origin", (left_col, left_row), (0, 0))
    workspace.observe(
        "right origin and border", (right_col, right_row), (left_width + 1, 0)
    )
    workspace.observe(
        "pane widths fill eighty columns", left_width + right_width + 1, 80
    )
    workspace.observe(
        "pane widths are balanced", abs(left_width - right_width) <= 1, True
    )
    for job in ("left", "right"):
        workspace.observe(
            f"{job} receipt",
            _recorded(workspace, workspace.directory / job, job),
            [job],
        )


def test_import_tmuxinator_bare_name_ignores_same_named_tmuxp_source(
    workspace: WorkspaceRun,
) -> None:
    """Select a source in the original dialect's workspace directory."""
    workspace.write("configs/project.json", _tmuxp())
    workspace.write("home/.tmuxinator/project.json", _tmuxinator([None]))
    workspace.load(_import(workspace, "tmuxinator", "project"))
    workspace.observe("dialect-specific source won", workspace.sessions(), ["imported"])


def test_import_preview_has_no_workspace_command_side_effect(
    workspace: WorkspaceRun,
) -> None:
    """Witness a parsed import before and after an explicit subsequent load."""
    source = workspace.write("pending.json", _tmuxinator([_marker("executed")]))
    result = _import(workspace, "tmuxinator", source)
    workspace.observe(
        "preview did not run job", (workspace.directory / "trace").exists(), False
    )
    workspace.observe(
        "preview did not create server", workspace.endpoint.exists(), False
    )
    workspace.load(result)
    workspace.observe(
        "approved load ran job",
        _recorded(workspace, workspace.directory / "trace", "executed"),
        ["executed"],
    )


def test_import_teamocil_nested_session_root_reaches_native_panes(
    workspace: WorkspaceRun,
) -> None:
    """Load from a nested session and run a shell command in its project directory."""
    root = workspace.directory / "service"
    root.mkdir()
    source = workspace.write(
        "service.json",
        {"session": _teamocil([{"cmd": _marker("ready")}]) | {"root": str(root)}},
    )
    workspace.load(_import(workspace, "teamocil", source))
    workspace.observe(
        "nested session's physical cwd",
        workspace.panes("imported:build", "#{pane_current_path}"),
        [str(root)],
    )
    workspace.observe(
        "job receipt in project cwd",
        _recorded(workspace, root / "trace", "ready"),
        ["ready"],
    )


def test_import_teamocil_filters_before_commands(workspace: WorkspaceRun) -> None:
    """Run each legacy before filter before the corresponding pane body."""
    source = workspace.write(
        "filters.json",
        {
            "name": "imported",
            "windows": [
                {
                    "name": "build",
                    "filters": {
                        "before": [_marker("filter one"), _marker("filter two")]
                    },
                    "panes": [{"cmd": _marker("job")}],
                }
            ],
        },
    )
    workspace.load(_import(workspace, "teamocil", source))
    workspace.observe(
        "filter ordering",
        _recorded(workspace, workspace.directory / "trace", "job"),
        ["filter one", "filter two", "job"],
    )


def test_import_teamocil_splits_keep_order_and_blank_neighbor(
    workspace: WorkspaceRun,
) -> None:
    """Build both entries in the legacy splits form, including a commandless pane."""
    source = workspace.write(
        "splits.json",
        {
            "name": "imported",
            "windows": [
                {
                    "name": "build",
                    "splits": [{}, {"cmd": _marker("second")}],
                    "layout": "even-vertical",
                }
            ],
        },
    )
    workspace.load(_import(workspace, "teamocil", source))
    workspace.observe(
        "two vertical panes",
        workspace.panes("imported:build", "#{pane_top}"),
        ["0", "12"],
    )
    workspace.observe(
        "second pane completed",
        _recorded(workspace, workspace.directory / "trace", "second"),
        ["second"],
    )


def test_import_teamocil_window_root_overrides_parent(workspace: WorkspaceRun) -> None:
    """Preserve the directory override for a window executing relative commands."""
    parent = workspace.directory / "root"
    child = workspace.directory / "worker"
    parent.mkdir()
    child.mkdir()
    source = workspace.write(
        "roots.json",
        {
            "name": "imported",
            "root": str(parent),
            "windows": [
                {
                    "name": "build",
                    "root": str(child),
                    "panes": [{"cmd": _marker("written")}],
                }
            ],
        },
    )
    workspace.load(_import(workspace, "teamocil", source))
    workspace.observe(
        "override receives receipt",
        _recorded(workspace, child / "trace", "written"),
        ["written"],
    )
    workspace.observe(
        "parent did not receive child receipt", (parent / "trace").exists(), False
    )


def test_import_accepts_default_output_format_and_loads_yaml(
    workspace: WorkspaceRun,
) -> None:
    """Use the importer's default format prompt to save loadable YAML."""
    source = workspace.write("project.json", _teamocil([{"cmd": _marker("body")}]))
    dest = _import(
        workspace, "teamocil", source, prefix="\ny\n", destination="imported.yaml"
    )
    document = dest.read_text()
    node = yaml.compose(document, Loader=yaml.SafeLoader)
    workspace.observe(
        "default import uses a YAML block mapping",
        isinstance(node, yaml.MappingNode) and node.flow_style is False,
        True,
    )
    workspace.observe(
        "default YAML data",
        yaml.safe_load(document)["session_name"],
        "imported",
    )
    workspace.load(dest)
    workspace.observe(
        "yaml import ran job",
        _recorded(workspace, workspace.directory / "trace", "body"),
        ["body"],
    )


def test_import_reprompts_after_invalid_format_choice(workspace: WorkspaceRun) -> None:
    """Recover from an invalid format choice and save the next accepted choice."""
    source = workspace.write("project.json", _teamocil([{}]))
    dest = _import(workspace, "teamocil", source, prefix="toml\njson\ny\n")
    workspace.observe(
        "reprompt led to valid JSON",
        json.loads(dest.read_text())["session_name"],
        "imported",
    )
    workspace.load(dest)
    workspace.observe(
        "recovered import loaded", workspace.windows("imported"), ["build"]
    )


def test_import_declining_preview_writes_nothing(workspace: WorkspaceRun) -> None:
    """Stop after reviewing the preview without requesting a destination."""
    source = workspace.write("project.json", _tmuxinator([None]))
    result = workspace.cli("import", "tmuxinator", str(source), stdin=b"json\nn\n")
    workspace.observe("preview decline status", result.returncode, 0)
    workspace.observe(
        "no generated files",
        [p.name for p in workspace.directory.glob("*.json")],
        [source.name],
    )


def test_import_existing_destination_is_preserved_and_next_is_loadable(
    workspace: WorkspaceRun,
) -> None:
    """Reject a collision and keep the next save as an independent file."""
    source = workspace.write("project.json", _teamocil([{}]))
    existing = workspace.write("in-use.json", "old artifact")
    dest = _import(workspace, "teamocil", source, prefix=f"json\ny\n{existing}\n")
    workspace.observe(
        "conflicting artifact unchanged", existing.read_text(), "old artifact"
    )
    workspace.load(dest)
    workspace.observe(
        "new independent import loaded", workspace.windows("imported"), ["build"]
    )


def test_import_append_dispatches_into_borrowed_workspace(
    workspace: WorkspaceRun,
) -> None:
    """Append a converted job to a running workspace without recreating its pane."""
    workspace.tmux("new-session", "-d", "-s", "active", "-n", "preserved")
    original = workspace.panes("active:preserved")
    source = workspace.write("project.json", _teamocil([{"cmd": _marker("appended")}]))
    dest = _import(workspace, "teamocil", source)
    result = workspace.cli(
        "load",
        "-y",
        "-a",
        "--no-progress",
        str(dest),
        variables={"TMUX": f"{workspace.endpoint},0,0", "TMUX_PANE": original[0]},
    )
    workspace.observe("imported append exit", result.returncode, 0)
    workspace.observe(
        "append retained original session", workspace.sessions(), ["active"]
    )
    workspace.observe(
        "append kept original pane", workspace.panes("active:preserved"), original
    )
    workspace.observe(
        "append built imported window",
        workspace.windows("active"),
        ["preserved", "build"],
    )
    workspace.observe(
        "imported command receipt",
        _recorded(workspace, workspace.directory / "trace", "appended"),
        ["appended"],
    )
