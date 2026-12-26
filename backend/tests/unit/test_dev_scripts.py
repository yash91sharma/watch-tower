"""The dev scripts work on the checkout that they are in: the main checkout or a worktree."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parents[3]
# A fake tool: it writes its name, folder and arguments to $LOG. "uv" fails, so that the
# script stops there.
FAKE_TOOL = """#!/bin/sh
echo "$(basename "$0") $PWD $*" >> "$LOG"
[ "$(basename "$0")" != uv ]
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repo with the dev scripts and one commit."""
    main = tmp_path / "repo"
    for folder in (".githooks", ".devcontainer"):
        shutil.copytree(REPO / folder, main / folder)
    for folder in ("backend", "frontend", "e2e"):
        (main / folder).mkdir()
        (main / folder / "file").touch()
    git(main, "init", "-q")
    git(main, "add", ".")
    git(main, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    return main


def git(folder: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=folder, check=True)  # noqa: S607


def add_worktree(repo: Path, path: Path) -> Path:
    git(repo, "worktree", "add", "-q", str(path))
    return path


def run(script: Path, cwd: Path, tmp_path: Path) -> tuple[int, list[str]]:
    """Run the script with fake tools. Return its exit code and the tool calls."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("docker", "uv", "pnpm"):
        (tools / name).write_text(FAKE_TOOL)
        (tools / name).chmod(0o755)
    log = tmp_path / "log"
    log.touch()
    env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "LOG": str(log)}
    result = subprocess.run([str(script)], cwd=cwd, env=env, check=False)
    return result.returncode, log.read_text().splitlines()


def test_the_hook_checks_the_main_checkout(repo: Path, tmp_path: Path) -> None:
    code, calls = run(repo / ".githooks/pre-commit", repo, tmp_path)

    assert code == 0
    assert calls[-1].endswith("bash /workspace/.devcontainer/check.sh")


def test_the_hook_checks_the_worktree_of_the_commit(repo: Path, tmp_path: Path) -> None:
    tree = add_worktree(repo, repo / ".claude/worktrees/one")

    code, calls = run(tree / ".githooks/pre-commit", tree, tmp_path)

    assert code == 0
    assert calls[-1].endswith(
        "bash /workspace/.claude/worktrees/one/.devcontainer/check.sh"
    )


def test_the_hook_refuses_a_worktree_that_wt_dev_cannot_see(
    repo: Path, tmp_path: Path
) -> None:
    tree = add_worktree(repo, tmp_path / "outside")

    code, calls = run(tree / ".githooks/pre-commit", tree, tmp_path)

    assert code == 1
    assert not any("check.sh" in call for call in calls)


@pytest.mark.parametrize("script", ["check.sh", "mutation.sh"])
def test_a_script_uses_its_own_checkout(
    repo: Path, tmp_path: Path, script: str
) -> None:
    tree = add_worktree(repo, repo / ".claude/worktrees/one")

    _, calls = run(tree / ".devcontainer" / script, repo, tmp_path)

    assert calls[-1].startswith(f"uv {tree}/backend ")


def test_the_check_installs_the_frontend_deps_only_in_a_worktree(
    repo: Path, tmp_path: Path
) -> None:
    tree = add_worktree(repo, repo / ".claude/worktrees/one")

    _, calls = run(tree / ".devcontainer/check.sh", tree, tmp_path)

    assert calls[0] == f"pnpm {tree}/frontend install --frozen-lockfile"


def test_the_check_installs_no_deps_in_the_main_checkout(
    repo: Path, tmp_path: Path
) -> None:
    _, calls = run(repo / ".devcontainer/check.sh", repo, tmp_path)

    assert [call.split()[0] for call in calls] == ["uv"]
