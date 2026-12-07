r"""git 裁定的 s2 扫描面：非 .gitignore 忽略文件集合（自仓 dogfood 2026-12-07）。

触发证据：bandit/secscan/vulture 三引擎只剪 IGNORE_DIRS 全盘 walk，自仓
gitignored 面（verify/ 语料 3476 py、work/archive 草稿、build/ 构件）产出
2400+ findings（占 s2 总量 31%），与 ETL 口径（gitignore 感知：facts 445
文件 vs 盘上 4181 py）脱节；jscpd/ast-grep 原生尊重 .gitignore（实测越界
findings 为零）——本模块把同一纪律带给 walk 面引擎。

语义：git 仓根 → `git ls-files --cached --others --exclude-standard -z`
（tracked + untracked-not-ignored = 全部非 ignored；嵌套 .gitignore/
info:exclude/全局 excludes/`!` 反排除由 git 本体裁决——excludes.py 先例：
不重实现 gitignore 语义）；非 git 仓 / git 缺失 / 超时 / repo 非仓根
（monorepo 子目录切片语义未定义）→ None——调用方保持全量 walk，行为零
变化（非 git 仓没有 .gitignore 语义，None 是诚实回退而非降级）。

census 纪律：零第三方依赖；子进程只调 git 只读命令，统一走 procs.run_tree
（R-AQ 守卫：subprocess.run 站点全库只允许 procs.py——超时树杀契约共享）。
"""

from __future__ import annotations

from pathlib import Path

from . import procs

_TIMEOUT = 60


def _git(cmd: list[str], repo: Path) -> dict | None:
    """git 只读外呼（-C 免 cwd 面）：OSError/git 缺失/超时/rc!=0 统一 None。

    core.quotepath=off：非 ASCII 文件名原样输出（quotepath 反斜杠转义
    障碍，work/archive/probe_rn_quotepath.py 探针实录）；-z：NUL 分隔，
    任意文件名安全（run_tree utf-8+replace 解码纪律同族）。
    """
    try:
        rr = procs.run_tree(
            ["git", "-C", str(repo), "-c", "core.quotepath=off", *cmd],
            timeout=_TIMEOUT,
        )
    except OSError:
        # git 不在 PATH（Popen FileNotFoundError）——与非 git 仓同回退面
        return None
    if rr["timed_out"] or rr["returncode"] != 0:
        return None
    return rr


def not_ignored_files(repo: Path) -> set[str] | None:
    """未被 .gitignore 忽略的仓相对 posix 路径集合；非 git 仓根 → None。"""
    rr = _git(["rev-parse", "--show-toplevel"], repo)
    if rr is None:
        return None
    top = rr["stdout"].strip()
    if Path(top) != repo.resolve():
        # repo 是更大 worktree 的子目录（monorepo 切片）：仓根 .gitignore
        # 裁决不适用，回退全量 walk（保守面：宁扫不漏）
        return None
    rr = _git(["ls-files", "--cached", "--others", "--exclude-standard", "-z"], repo)
    if rr is None:
        return None
    return {p for p in rr["stdout"].split("\0") if p}
