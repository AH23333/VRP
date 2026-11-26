"""MCP 可用性 eval 题集 harness（CC2，构想v13 §CC2）。

现有 verify/smoke 与 tests/test_mcp_server.py 只验"工具对不对"；本件造
"题集 + 对答案脚本"验 LLM 用得好不好（真实可用性）——B+ chat 工具环落地
后的首个 LLM 验收场景配套。范式源：anthropics/skills mcp-builder
Phase 4 evaluation，六要求逐条落地：

- 独立：每题自足（题面自带文件/符号全名，无需上下文）
- 只读：LLM 答题只允许 vrp 读工具（vrp_query/dossier）；harness 与判分器
  永不写 facts.db（ro 纪律，curate 注入禁止——题面因此含诚实空集题）
- 复杂：多步工具链（search 拿 fid -> callers/callees/path/symbol 钻取）
- 真实：开发者真会问的问题（死代码/未测函数/重复对/依赖路径）
- 可验证：单答案客观判（数字/名单/分区名）
- 稳定：答案只锚定确定性字段（符号数/全名/路径/类别），禁时间戳/git head

灵魂：真值经真实 MCP 工具面（build_server + ClientSession +
vrp_query）重算——真值必须等于 LLM 眼中工具的返回，不绕过 MCP 层
直查 sqlite；重算器在 tests/mcp_eval_truth.py（BB5 census 钉死 vrp
运行时异步原语零使用——MCP 客户端协议驱动属测试/评估工具面，不进
运行时包）；钉死值放 mcp_eval_questions.json（单一真值源）。

判分语义：数字精确；字符串 trim 后精确（大小写敏感）；列表 order-
insensitive 逐元素 trim；缺答=错；多答=警告不计分；rc=0 全对否则 1。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

from . import analyze, procs

QUESTIONS_PATH = Path(__file__).parent / "mcp_eval_questions.json"
FIXTURE_NAME = "todo-app"
_KINDS = ("number", "string", "list")

# 题序即钉死序（harness 与 questions.json 必须逐 id 对齐，load_questions 校验）。
QUESTION_IDS = (
    "q01_symbol_count",
    "q02_module_list",
    "q03_dead_code",
    "q04_callers_of_add_item",
    "q05_callees_of_run",
    "q06_path_main_to_models",
    "q07_partition_of_store",
    "q08_untested_store_function",
    "q09_similar_pair",
    "q10_slice_membership",
)

# ---------------------------------------------------------------------------
# 夹具源码（确定性常量——两次 _write_fixture 产物必须逐文件字节一致）
# ---------------------------------------------------------------------------

_APP_INIT = ""
_MODELS = '''"""Data models for the todo application."""
from __future__ import annotations


def make_item(title: str, done: bool = False) -> dict:
    """Build a single todo item as a plain record."""
    return {"title": title, "done": done}
'''
_STORE = '''"""In-memory todo store."""
from __future__ import annotations

from app.models import make_item


def add_item(items: list, title: str) -> dict:
    item = make_item(title)
    items.append(item)
    return item


def list_items(items: list) -> list:
    return [item["title"] for item in items]


def remove_item(items: list, title: str) -> list:
    return [item for item in items if item["title"] != title]
'''
_CLI = '''"""Command line interface for the todo app."""
from __future__ import annotations

from app import store
from app.report_a import render_summary
from app.report_b import format_summary


def run(argv: list) -> str:
    items: list = []
    store.add_item(items, "write spec")
    store.add_item(items, "ship release")
    store.remove_item(items, "write spec")
    titles = store.list_items(items)
    if "--legacy" in argv:
        return format_summary(titles)
    return render_summary(titles)
'''
_MAIN = '''"""Entry point for the todo app."""
from __future__ import annotations

from app.cli import run


def main() -> None:
    run([])


if __name__ == "__main__":
    main()
'''
_REPORT_A = '''"""Render the todo summary."""
from __future__ import annotations


def render_summary(titles: list) -> str:
    """Build a human-readable summary from todo titles."""
    lines: list = ["# Todo", ""]
    total = 0
    for title in titles:
        total += 1
        status = "open" if title else "done"
        lines.append(f"- {title} ({status})")
    lines.append("")
    lines.append(f"Total items: {total}")
    if not titles:
        lines.append("Nothing to do.")
    return chr(10).join(lines)
'''
# 近似重复对：函数体逐字节相同、仅函数名（与模块 docstring）不同——
# similar_to jaccard=1.0 的已证范式（tests/deep/test_deep_similar_to_eval.py）。
_REPORT_B = _REPORT_A.replace("render_summary", "format_summary").replace(
    '"""Render the todo summary."""', '"""Format the todo summary."""'
)
_UTILS = '''"""Legacy helpers kept for old integrations."""
from __future__ import annotations


def legacy_backup(items: list) -> list:
    """Return a copy of items for the legacy export pipeline."""
    backup: list = []
    for item in items:
        backup.append(item)
    return backup
'''
_TEST_STORE = '''"""Tests for the in-memory todo store."""
from app.models import make_item
from app.store import add_item, list_items


def test_add_item():
    items = []
    item = add_item(items, "write tests")
    assert item["title"] == "write tests"
    assert items == [item]


def test_list_items():
    items = [make_item("a"), make_item("b")]
    assert list_items(items) == ["a", "b"]
'''
_README = "# todo-app\n\nTiny fixture app for the vrp MCP usability eval.\n"
_PYPROJECT = "[tool.pytest.ini_options]\n"
_GITIGNORE = ".vrp/\n__pycache__/\n"

_FIXTURE_FILES = (
    ("app/__init__.py", _APP_INIT),
    ("app/models.py", _MODELS),
    ("app/store.py", _STORE),
    ("app/cli.py", _CLI),
    ("app/main.py", _MAIN),
    ("app/report_a.py", _REPORT_A),
    ("app/report_b.py", _REPORT_B),
    ("app/utils.py", _UTILS),
    ("tests/test_store.py", _TEST_STORE),
    ("README.md", _README),
    ("pyproject.toml", _PYPROJECT),
    (".gitignore", _GITIGNORE),
)


def _write_fixture(repo: Path) -> None:
    """在传入目录写入确定性迷你项目（纯写文件；git/管道在 build_fixture）。"""
    repo = Path(repo)
    for rel, content in _FIXTURE_FILES:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def _git_init(repo: Path) -> None:
    """git init + 首次提交（M4 freshness 需要 git_head；提交身份用 -c 覆盖）。

    git 一律走 procs.run_tree（树杀超时+utf-8/replace 编码纪律，
    R-AP/R-AU 收口）——裸 subprocess.run 被 census 守卫钉死。
    """

    def git(*args: str) -> None:
        res = procs.run_tree(["git", *args], cwd=repo, timeout=120)
        if res["timed_out"] or res["returncode"] != 0:
            raise SystemExit(
                "mcp_eval: git "
                + " ".join(args)
                + f" failed: rc={res['returncode']} timed_out={res['timed_out']}"
                + f" stderr={res['stderr'].strip()[:200]}"
            )

    git("init", "-q")
    git("add", "-A")
    git(
        "-c", "user.email=vrp-eval@example.com", "-c", "user.name=vrp-eval",
        "commit", "-q", "-m", "fixture: initial import",
    )


def _rmtree(path: Path) -> None:
    """Windows 适配删除：git objects 带只读位，裸 rmtree 会拒绝访问——
    onexc 先清只读位再重删。"""

    def _onexc(func, p, _exc) -> None:
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=_onexc)


def build_fixture(out_dir: Path, print_fn=None) -> Path:
    """建夹具仓（固定名 todo-app）+ git init + 全链 run_pipeline。

    仓名固定：qualified_name 带项目前缀（= 仓名），钉死答案用 todo-app.* 前缀。
    """
    say = print_fn or print
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    repo = out_dir / FIXTURE_NAME
    if repo.exists():
        _rmtree(repo)
    _write_fixture(repo)
    _git_init(repo)
    say(f"[fixture] written: {repo}")
    analyze.run_pipeline(repo, FIXTURE_NAME, print_fn=say)
    return repo


# ---------------------------------------------------------------------------
# 题集加载与校验
# ---------------------------------------------------------------------------

def load_questions() -> dict:
    """读 mcp_eval_questions.json 并校验与 harness 题序逐 id 对齐。"""
    data = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("mcp_eval: questions file must be a JSON object")
    if data.get("version") != 1:
        raise SystemExit(f"mcp_eval: unsupported questions version: {data.get('version')!r}")
    questions = data.get("questions")
    if not isinstance(questions, list):
        raise SystemExit("mcp_eval: questions must be a list")
    if tuple(q.get("id") for q in questions) != QUESTION_IDS:
        raise SystemExit(
            "mcp_eval: questions.json ids must match the harness question order exactly"
        )
    for q in questions:
        missing = [k for k in ("id", "question", "tool_types", "steps", "expected", "kind") if k not in q]
        if missing:
            raise SystemExit(f"mcp_eval: question {q.get('id')!r} missing fields: {missing}")
        if q["kind"] not in _KINDS:
            raise SystemExit(f"mcp_eval: question {q['id']!r} bad kind: {q['kind']!r}")
    return data


# ---------------------------------------------------------------------------
# 真值重算：已迁 tests/mcp_eval_truth.py（BB5 census 钉死 vrp 运行时
# 异步原语零使用——MCP 客户端协议驱动属测试/评估工具面，同
# tests/test_mcp_server.py 模式，不进运行时包）。漂移警报
# （tests/test_mcp_eval.py::test_drift_alarm）经重算器对账钉死值。
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 判分
# ---------------------------------------------------------------------------

def _norm_elem(v):
    """列表元素归一：字符串去首尾空白（大小写不折叠）。"""
    return v.strip() if isinstance(v, str) else v


def _matches(expected: object, answer: object, kind: str) -> bool:
    """数字精确；字符串 trim 后精确（大小写敏感）；列表 order-insensitive 逐元素 trim。"""
    if kind == "number":
        if isinstance(answer, bool) or not isinstance(answer, (int, float)):
            return False
        return answer == expected
    if kind == "string":
        return isinstance(answer, str) and answer.strip() == str(expected).strip()
    if kind == "list":
        if not isinstance(answer, list) or len(answer) != len(expected):
            return False
        return sorted((_norm_elem(x) for x in answer), key=repr) == sorted(
            (_norm_elem(x) for x in expected), key=repr
        )
    return False


def grade(answers: dict, questions: dict, say=print) -> int:
    """对答案：逐题 ✓/✗ + score: N/10；返回 rc（0 全对否则 1）。

    缺答=错；多答（未知 id）=警告不计分。
    """
    qs = questions["questions"]
    known = {q["id"] for q in qs}
    score = 0
    for q in qs:
        if q["id"] not in answers:
            say(f"\u2717 {q['id']}: missing answer")
        elif _matches(q["expected"], answers[q["id"]], q["kind"]):
            score += 1
            say(f"\u2713 {q['id']}")
        else:
            say(f"\u2717 {q['id']}: wrong answer (kind={q['kind']})")
    extras = sorted(set(answers) - known)
    if extras:
        say(f"warning: ignored unknown answer keys: {', '.join(extras)}")
    say(f"score: {score}/{len(qs)}")
    return 0 if score == len(qs) else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def prepare(out_dir: Path) -> int:
    """建夹具 + 跑链 + 打印 10 题（英文）+ 提示 vrp mcp <fixture> 连接答题。"""
    repo = build_fixture(out_dir)
    questions = load_questions()
    print()
    print(f"fixture ready: {repo}")
    print(f"connect an MCP client:  vrp mcp {repo}")
    print("answer using the read-only tools only (vrp_query / dossier)")
    print()
    for q in questions["questions"]:
        print(f"{q['id']}: {q['question']}")
    print()
    print('write answers to answers.json as {"<question id>": <answer>} and run:')
    print("  python -m vrp.mcp_eval check answers.json")
    return 0


def check(answers_path: Path) -> int:
    """离线对答案（对比 questions.json 钉死 expected，不重跑管道）。"""
    answers = json.loads(Path(answers_path).read_text(encoding="utf-8"))
    if not isinstance(answers, dict):
        print("answers file must be a JSON object mapping question ids to answers")
        return 1
    return grade(answers, load_questions())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vrp.mcp_eval",
        description="MCP usability eval: prepare the fixture, then check answers.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_prepare = sub.add_parser(
        "prepare", help="build the fixture repo, run the pipeline, print the 10 questions"
    )
    p_prepare.add_argument(
        "--out",
        default=str(Path(tempfile.gettempdir()) / "vrp-mcp-eval"),
        help="directory to place the fixture repo in",
    )
    p_check = sub.add_parser("check", help="grade an answers.json against the pinned expected answers")
    p_check.add_argument("answers", help="path to answers.json")
    args = parser.parse_args(argv)
    if args.cmd == "prepare":
        return prepare(Path(args.out))
    return check(Path(args.answers))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
