"""Resolve workspaces through machine-readable CLI output and load the result."""

from __future__ import annotations

import json
import typing as t

import pytest

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


class _Hit(t.TypedDict):
    path: str
    source: str
    session_name: str


def _workspace_config(
    session: str, window: str, *panes: str | dict[str, list[str]] | None
) -> dict[str, object]:
    return {
        "session_name": session,
        "windows": [{"window_name": window, "panes": list(panes) or [""]}],
    }


@pytest.fixture
def catalog(workspace: WorkspaceRun) -> dict[str, str]:
    """Give the same words different meanings in three independently loadable files."""
    specifications = {
        "console deck": _workspace_config(
            "queue-ops",
            "Runner",
            ": # rocket.pad",
            {"shell_command": [": # wordplay", ": # café"]},
        ),
        "runner": _workspace_config(
            "team-console", "field", ": # rocketXpad", ": # play"
        ),
        "night": _workspace_config("batch", "console", ": # Runner"),
    }
    for name, config in specifications.items():
        workspace.write(f"configs/{name}.json", config)
    return {"console deck": "queue-ops", "runner": "team-console", "night": "batch"}


@pytest.mark.parametrize(
    ("terms", "chosen"),
    [
        pytest.param(("name:console",), ("console deck",), id="filename-with-space"),
        pytest.param(
            ("session:console",), ("runner",), id="configured-session-over-file"
        ),
        pytest.param(
            ("window:console",), ("night",), id="window-over-session-and-file"
        ),
        pytest.param(("pane:Runner",), ("night",), id="pane-command-over-window-name"),
        pytest.param(
            (r"path:runner\.json$",), ("runner",), id="absolute-path-with-extension"
        ),
        pytest.param(
            ("pane:café",), ("console deck",), id="second-command-of-pane-list"
        ),
        pytest.param(
            ("--word-regexp", "pane:play"), ("runner",), id="whole-word-excludes-suffix"
        ),
        pytest.param(
            ("--fixed-strings", "pane:rocket.pad"),
            ("console deck",),
            id="literal-dot-excludes-wildcard-peer",
        ),
        pytest.param(
            ("pane:rocket.pad",),
            ("console deck", "runner"),
            id="regex-selects-two-jobs",
        ),
        pytest.param(
            ("--ignore-case", "window:RUNNER"),
            ("console deck",),
            id="case-folded-window",
        ),
        pytest.param(
            ("--smart-case", "window:RUNNER"),
            (),
            id="uppercase-smart-query-excludes-mixed-case",
        ),
        pytest.param(
            ("pane:rocket", "window:Runner"),
            ("console deck",),
            id="all-fields-must-agree",
        ),
        pytest.param(
            ("--any", "session:queue", "window:console"),
            ("console deck", "night"),
            id="union-across-fields",
        ),
        pytest.param(
            ("--invert-match", "pane:rocket"), ("night",), id="exclude-matching-job"
        ),
        pytest.param(
            ("--field", "name", "café"), (), id="restriction-excludes-command-content"
        ),
    ],
)
def test_dispatch_search_results(
    workspace: WorkspaceRun,
    catalog: dict[str, str],
    terms: tuple[str, ...],
    chosen: tuple[str, ...],
) -> None:
    """Dispatch exactly the returned paths and compare the native session identities."""
    found = workspace.cli(
        "search", "--ndjson", *terms, cwd=workspace.directory / "home"
    )
    workspace.observe("search exit", found.returncode, 0)
    hits: list[_Hit] = [json.loads(line) for line in found.stdout.splitlines()]
    paths = [entry["path"] for entry in hits]
    workspace.observe(
        "dispatchable paths",
        sorted(paths),
        sorted(str(workspace.config_dir / f"{name}.json") for name in chosen),
    )
    if paths:
        workspace.load(*paths)
        workspace.observe(
            "dispatched sessions",
            workspace.sessions(),
            sorted(catalog[name] for name in chosen),
        )
    else:
        workspace.observe(
            "empty result leaves server unstarted", workspace.endpoint.exists(), False
        )


class EmptySearchDocument(AssertionError):
    """A successful JSON search produced zero bytes for an empty result."""


@pytest.mark.xfail(
    strict=True,
    raises=EmptySearchDocument,
    reason="tmuxp search --json emits zero bytes when no workspace matches",
)
def test_json_search_can_decode_an_empty_result(workspace: WorkspaceRun) -> None:
    """A client must be able to parse the empty result just as it parses a hit."""
    workspace.write("configs/plan.json", _workspace_config("plan", "ready"))
    cwd = workspace.directory / "home"
    positive = workspace.cli("search", "--json", "window:ready", cwd=cwd)
    workspace.observe("matching search exit", positive.returncode, 0)
    workspace.observe(
        "matching JSON result",
        [row["session_name"] for row in json.loads(positive.stdout)],
        ["plan"],
    )
    empty = workspace.cli("search", "--json", "window:absent", cwd=cwd)
    workspace.observe("empty search exit", empty.returncode, 0)
    if empty.stdout == b"":
        try:
            workspace.observe("JSON document present", False, True)
        except AssertionError as error:
            raise EmptySearchDocument from error
    workspace.observe("decoded empty result", json.loads(empty.stdout), [])


def test_list_finds_parent_and_global_paths_with_the_same_basename(
    workspace: WorkspaceRun,
) -> None:
    """Distinguish same-named files by scope, then load both returned path spellings."""
    local = workspace.write("home/site/.tmuxp.json", _workspace_config("nearby", "dev"))
    nested = local.parent / "component"
    nested.mkdir()
    global_path = workspace.write(
        "configs/.tmuxp.json", _workspace_config("shared", "build")
    )
    listing = workspace.cli("ls", "--json", cwd=nested)
    workspace.observe("list exit", listing.returncode, 0)
    entries: list[_Hit] = json.loads(listing.stdout)["workspaces"]
    workspace.observe(
        "sources by path",
        sorted((row["source"], row["path"]) for row in entries),
        [("global", str(global_path)), ("local", "~/site/.tmuxp.json")],
    )
    workspace.load(*(row["path"] for row in entries), cwd=nested)
    workspace.observe("both paths dispatch", workspace.sessions(), ["nearby", "shared"])


def test_inventory_ignores_unloadable_file_kinds(workspace: WorkspaceRun) -> None:
    """Exclude unrelated files and directories shaped like workspace filenames."""
    target = workspace.write(
        "configs/job.yaml", "session_name: yaml-job\nwindows:\n  - window_name: work\n"
    )
    workspace.write("configs/helper.txt", "unused")
    workspace.write(
        "configs/directory.json/nested.json", _workspace_config("nested", "other")
    )
    found = workspace.cli("ls", "--json", cwd=workspace.directory / "home")
    workspace.observe("list exit", found.returncode, 0)
    entries: list[_Hit] = json.loads(found.stdout)["workspaces"]
    workspace.observe(
        "supported files at search root",
        [row["path"] for row in entries],
        [str(target)],
    )
    workspace.load(entries[0]["path"])
    workspace.observe("selected YAML workspace", workspace.sessions(), ["yaml-job"])


def test_search_ndjson_keeps_newlines_inside_a_path(workspace: WorkspaceRun) -> None:
    """A newline in a filename stays inside its NDJSON record."""
    paths = [
        workspace.write("configs/line\nbreak.json", _workspace_config("line-job", "a")),
        workspace.write("configs/other.json", _workspace_config("peer-job", "b")),
    ]
    found = workspace.cli(
        "search", "--ndjson", "session:-job$", cwd=workspace.directory / "home"
    )
    workspace.observe("search exit", found.returncode, 0)
    records: list[_Hit] = [json.loads(line) for line in found.stdout.splitlines()]
    workspace.observe(
        "NDJSON path boundaries",
        sorted(row["path"] for row in records),
        sorted(map(str, paths)),
    )
    workspace.load(*(row["path"] for row in records))
    workspace.observe(
        "both dispatched jobs", workspace.sessions(), ["line-job", "peer-job"]
    )


def test_full_inventory_config_can_build_a_second_workspace(
    workspace: WorkspaceRun,
) -> None:
    """Load a copy of the configuration supplied by the machine-readable inventory."""
    original = _workspace_config("source", "tools", None, None)
    workspace.write("configs/two.json", original)
    found = workspace.cli("ls", "--full", "--json", cwd=workspace.directory / "home")
    workspace.observe("full list exit", found.returncode, 0)
    config = json.loads(found.stdout)["workspaces"][0]["config"]
    workspace.observe("portable configuration", config, original)
    replica = workspace.write("elsewhere/copied.json", config)
    workspace.load(replica, flags=("-s", "from-inventory"))
    workspace.observe(
        "reconstructed window", workspace.windows("=from-inventory"), ["tools"]
    )
    workspace.observe(
        "reconstructed panes", len(workspace.panes("from-inventory:tools")), 2
    )


def test_frozen_artifact_becomes_discoverable_and_loadable(
    workspace: WorkspaceRun,
) -> None:
    """Publish a live session into the catalog, search by its new window, and reload."""
    source = workspace.write("seed.json", _workspace_config("original", "before"))
    workspace.load(source)
    workspace.tmux("rename-window", "-t", "original:before", "after-freeze")
    dst = workspace.config_dir / "fresh.json"
    frozen = workspace.cli("freeze", "-y", "-q", "-o", str(dst), "original")
    workspace.observe("freeze exit", frozen.returncode, 0)
    found = workspace.cli(
        "search", "--json", "window:after-freeze", cwd=workspace.directory / "home"
    )
    workspace.observe("search exit", found.returncode, 0)
    hits: list[_Hit] = json.loads(found.stdout)
    workspace.observe(
        "discovered frozen revision", [hit["path"] for hit in hits], [str(dst)]
    )
    workspace.load(hits[0]["path"], flags=("-s", "copy"))
    workspace.observe(
        "loaded post-rename window", workspace.windows("=copy"), ["after-freeze"]
    )


def test_refresh_removes_retired_paths_from_new_dispatches(
    workspace: WorkspaceRun,
) -> None:
    """After a rename, the next search returns the new dispatch address."""
    old = workspace.write("configs/retiring.json", _workspace_config("moving", "ready"))
    cwd = workspace.directory / "home"
    first = workspace.cli("search", "--json", "session:moving", cwd=cwd)
    workspace.observe("first search exit", first.returncode, 0)
    workspace.observe(
        "first address", [r["path"] for r in json.loads(first.stdout)], [str(old)]
    )
    new = old.rename(workspace.config_dir / "published.json")
    second = workspace.cli("search", "--json", "session:moving", cwd=cwd)
    workspace.observe("second search exit", second.returncode, 0)
    hits: list[_Hit] = json.loads(second.stdout)
    workspace.observe("republished address", [r["path"] for r in hits], [str(new)])
    workspace.load(hits[0]["path"])
    workspace.observe("republished workspace", workspace.windows("=moving"), ["ready"])
