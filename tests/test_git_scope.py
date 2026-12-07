"""git_scope：git 裁定扫描面（自仓 dogfood 2026-12-07 修复面）。

真 git 仓裁决（不重实现 gitignore 语义——嵌套/!反排除/info:exclude 交
git 本体）；非 git 仓/子目录切片/错误分支统一回退 None → 调用方全量
walk 行为零变化（fixture 兼容红线）。
"""

from __future__ import annotations

from vrp import git_scope
from vrp.git_scope import not_ignored_files

from tests.git_helpers import _git, _init_repo


def test_non_git_dir_returns_none(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert not_ignored_files(tmp_path) is None


def test_git_repo_tracked_untracked_ignored_split(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    (repo / "tracked.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "untracked.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "ignored.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "tracked.py")
    # 无 commit 也成立：--cached 读 index
    files = not_ignored_files(repo)
    assert files is not None
    assert files == {".gitignore", "tracked.py", "untracked.py"}


def test_gitignore_negation_exception_passes(tmp_path):
    """`work/*` + `!work/e2e_s6.py` 反排除形态：git 裁决胜过任何重实现。"""
    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("work/*\n!work/e2e_s6.py\n", encoding="utf-8")
    (repo / "work").mkdir()
    (repo / "work" / "e2e_s6.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "work" / "scratch.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    files = not_ignored_files(repo)
    assert files is not None
    assert "work/e2e_s6.py" in files
    assert "work/scratch.py" not in files


def test_subdirectory_of_git_repo_returns_none(tmp_path):
    """repo 非仓根（monorepo 子目录切片）：仓根 .gitignore 裁决不适用。"""
    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("*.py\n", encoding="utf-8")
    sub = repo / "packages" / "slice"
    sub.mkdir(parents=True)
    (sub / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    assert not_ignored_files(sub) is None


def test_git_missing_binary_returns_none(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("git not on PATH")

    monkeypatch.setattr(git_scope.procs, "run_tree", boom)
    assert not_ignored_files(tmp_path) is None


def test_git_timeout_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(
        git_scope.procs,
        "run_tree",
        lambda *args, **kwargs: {
            "returncode": -1,
            "timed_out": True,
            "stdout": "",
            "stderr": "timed out",
        },
    )
    assert not_ignored_files(tmp_path) is None


def test_git_nonzero_rc_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(
        git_scope.procs,
        "run_tree",
        lambda *args, **kwargs: {
            "returncode": 128,
            "timed_out": False,
            "stdout": "",
            "stderr": "fatal: not a git repository",
        },
    )
    assert not_ignored_files(tmp_path) is None
