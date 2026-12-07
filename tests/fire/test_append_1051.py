"""Check the borrowed-session rollback tracked in issue #1051."""

from __future__ import annotations

import shlex
import typing as t

import pytest

if t.TYPE_CHECKING:
    from tests.fire.conftest import WorkspaceRun


class BorrowedSessionDestroyed(AssertionError):
    """The original panes were removed and the peer survived."""


@pytest.mark.xfail(
    strict=True,
    raises=BorrowedSessionDestroyed,
    reason="https://github.com/tmux-python/tmuxp/issues/1051",
)
def test_borrowed_session_survives_failed_append(workspace: WorkspaceRun) -> None:
    """Require the pre-existing pane IDs and processes to survive a failed append."""
    workspace.tmux("new-session", "-d", "-s", "current", "-n", "original")
    workspace.tmux("new-window", "-d", "-t", "current", "-n", "watch")
    workspace.tmux("new-session", "-d", "-s", "peer", "-n", "untouched")
    fields = "#{session_name}:#{window_name}:#{pane_id}:#{pane_pid}:#{pane_dead}"

    def identities() -> list[str]:
        return sorted(workspace.tmux("list-panes", "-a", "-F", fields).splitlines())

    before = identities()
    workspace.observe(
        "original windows on the borrowed and peer sessions",
        [row.split(":")[:2] for row in before],
        [["current", "original"], ["current", "watch"], ["peer", "untouched"]],
    )
    context = workspace.tmux(
        "display-message",
        "-p",
        "-t",
        "current:original",
        "#{pid},#{session_id},#{pane_id}",
    )
    pid, session, pane = context.split(",")
    script = workspace.write("fail-bootstrap", "#!/bin/sh\nexit 7\n")
    script.chmod(0o700)
    source = workspace.write(
        "append.json",
        {
            "session_name": "unused",
            "before_script": shlex.quote(str(script)),
            "windows": [{"window_name": "extra", "panes": [None]}],
        },
    )
    attempted = workspace.cli(
        "load",
        "-a",
        "-y",
        "--no-progress",
        str(source),
        variables={
            "TMUX": f"{workspace.endpoint},{pid},{session.removeprefix('$')}",
            "TMUX_PANE": pane,
        },
    )
    after = identities()
    workspace.observe(
        "actual failed bootstrap", b"failed with returncode 7" in attempted.stderr, True
    )
    workspace.observe("append failed", attempted.returncode, 1)
    try:
        workspace.observe(
            "borrowed and peer panes survive failed append", after, before
        )
    except AssertionError as error:
        if after == [row for row in before if row.startswith("peer:")]:
            raise BorrowedSessionDestroyed(str(error)) from error
        raise
