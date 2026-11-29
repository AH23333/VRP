"""CC3 安全面 MCP 可用性 eval 题集 harness（EE5，构想v14）——CC2 框架复用。

CC2（vrp/mcp_eval.py）验"通用导航工具用得好不好"；CC3 验 EE5 安全候选
消费面（vrp_query sinks/taint_candidates）——LLM 安全审查场景的题集+
对答案脚本。六要素逐条落地（anthropics/skills mcp-builder Phase 4，
同 CC2）：
- 独立：每题自足（题面自带文件/符号全名，无需上下文）；
- 只读：LLM 侧只允许 vrp 读工具（vrp_query）；harness 与重算器永不写
  facts.db（题目面因此含诚实空集题）；
- 复杂：多工具链（sinks/taint_candidates/search/symbol/facts 钻取）；
- 真实：开发者真会问的安全审查问题（候选总量/规则面/可达链/死码 sink/
  零候选模块）；
- 可验证：单答案客观判（数字/名单/字符串）；
- 稳定：答案只钉确定性字段（数量/全名/规则 id/severity），禁 fid/
  行号/git head/时间戳。

防侧信道（docs/评估/A-B评估协议-防侧信道.md）：真值重算经真实 MCP
工具面（tests/mcp_eval_cc3_truth.py，build_server + ClientSession +
vrp_query），不绕过 MCP 层直查 sqlite；钉死值放
mcp_eval_cc3_questions.json（单一真值源）；漂移警报
（tests/test_mcp_eval_cc3.py::test_drift_alarm）经重算器对账钉死值。

诚实空集探针：c06 钉 sec_app/pure.py 零候选（干净模块=安全审查里
"无发现"必须如实呈现，不编造）。

判分复用 CC2 mcp_eval.grade：数字精确；字符串 trim 后精确（大小写
敏感）；列表 order-insensitive 逐元素 trim；缺答=错；多答=警告不
计分；rc=0 全对否则 1。

夹具 sec-app（确定性常量，两次 _write_fixture 逐文件字节一致——
测试钉死）：入口链 sec_app/entry.py::main→admin.run_command（subprocess
shell=True，high）/admin.load_blob（pickle.loads，high）/admin.hash_token
（hashlib.md5，low）三条入口可达 sink；sec_app/legacy.py::legacy_run
（os.system，medium）死码 sink（v_dead_code 恰一+入口不可达）；
sec_app/pure.py 零候选；tests/test_admin.py 一条真实测试。git/删除
复用 mcp_eval._git_init/_rmtree（procs.run_tree 树杀纪律）；安全候选
由 vrp.s2_secscan.scan 直跑（纯 stdlib AST 面，与 'vrp s2' 同产物——
facts.db findings source='s2-secscan'）。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

from . import analyze, mcp_eval, s2_secscan

QUESTIONS_PATH_CC3 = Path(__file__).parent / "mcp_eval_cc3_questions.json"
FIXTURE_NAME_CC3 = "sec-app"
_KINDS = ("number", "string", "list")

# 题序单钉死序（harness 与 questions.json 必须逐 id 对齐，load 校验）。
QUESTION_IDS_CC3 = (
    "c01_total_sinks",
    "c02_rule_ids",
    "c03_reachable_anchors",
    "c04_shell_entry_chain",
    "c05_unreachable_rules",
    "c06_clean_module_sinks",
    "c07_shell_severity",
    "c08_dead_code_sink",
    "c09_sink_finding_kind",
)

# ---------------------------------------------------------------------------
# 夹具源码（确定性常量——两次 _write_fixture 产物必须逐文件字节一致）
# ---------------------------------------------------------------------------

_APP_INIT = ""
_ENTRY = '''"""Entry point for the security eval fixture."""
from __future__ import annotations

from sec_app import admin, pure


def main() -> None:
    admin.run_command("ls -la")
    admin.load_blob(b"blob")
    admin.hash_token("secret")
    print(pure.slugify("Security Eval"))


if __name__ == "__main__":
    main()
'''
_ADMIN = '''"""Admin helpers with deliberate sink calls (eval fixture)."""
from __future__ import annotations

import hashlib
import pickle
import subprocess


def run_command(cmd: str) -> str:
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return result.stdout


def load_blob(data: bytes) -> object:
    return pickle.loads(data)


def hash_token(token: str) -> str:
    return hashlib.md5(token.encode()).hexdigest()
'''
_LEGACY = '''"""Legacy shell-out kept for old integrations (dead code - never called)."""
from __future__ import annotations

import os


def legacy_run(cmd: str) -> int:
    return os.system(cmd)
'''
_PURE = '''"""Pure helpers - no security candidates in this module."""
from __future__ import annotations


def slugify(text: str) -> str:
    keep = [c if c.isalnum() else "-" for c in text.lower()]
    return "".join(keep).strip("-")
'''
_TEST_ADMIN = '''"""Tests for the admin helpers."""
from sec_app import admin


def test_hash_token():
    assert len(admin.hash_token("abc")) == 32
'''
_README = "# sec-app\n\nTiny fixture app for the vrp security MCP usability eval (CC3).\n"
_PYPROJECT = "[tool.pytest.ini_options]\n"
_GITIGNORE = ".vrp/\n__pycache__/\n"

_FIXTURE_FILES_CC3 = (
    ("sec_app/__init__.py", _APP_INIT),
    ("sec_app/entry.py", _ENTRY),
    ("sec_app/admin.py", _ADMIN),
    ("sec_app/legacy.py", _LEGACY),
    ("sec_app/pure.py", _PURE),
    ("tests/test_admin.py", _TEST_ADMIN),
    ("README.md", _README),
    ("pyproject.toml", _PYPROJECT),
    (".gitignore", _GITIGNORE),
)


def _write_fixture(repo: Path) -> None:
    """在传入目录写入确定性迷你项目（纯写文件；git/管道在 build_fixture）。"""
    repo = Path(repo)
    for rel, content in _FIXTURE_FILES_CC3:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def build_fixture(out_dir: Path, print_fn=None) -> Path:
    """建夹具仓（固定名 sec-app）+ git init + 全链管道 + secscan。

    仓名固定：qualified_name 带项目前缀（= 仓名），钉死答案用 sec-app.*
    前缀。安全候选=s2_secscan.scan 直跑（与 'vrp s2' 同 findings 产物，
    source='s2-secscan'）——纯 stdlib，零外部引擎依赖。
    """
    say = print_fn or print
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    repo = out_dir / FIXTURE_NAME_CC3
    if repo.exists():
        mcp_eval._rmtree(repo)
    _write_fixture(repo)
    mcp_eval._git_init(repo)
    say(f"[fixture] written: {repo}")
    analyze.run_pipeline(repo, FIXTURE_NAME_CC3, print_fn=say)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        s2_secscan.scan(con, repo)
    finally:
        con.close()
    say(f"[fixture] s2-secscan findings ingested: {repo / '.vrp' / 'facts.db'}")
    return repo


# ---------------------------------------------------------------------------
# 题集加载与校验（CC2 同款纪律）
# ---------------------------------------------------------------------------

def load_questions() -> dict:
    """读 mcp_eval_cc3_questions.json 并校验与 harness 题序逐 id 对齐。"""
    data = json.loads(QUESTIONS_PATH_CC3.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("mcp_eval_cc3: questions file must be a JSON object")
    if data.get("version") != 1:
        raise SystemExit(f"mcp_eval_cc3: unsupported questions version: {data.get('version')!r}")
    questions = data.get("questions")
    if not isinstance(questions, list):
        raise SystemExit("mcp_eval_cc3: questions must be a list")
    if tuple(q.get("id") for q in questions) != QUESTION_IDS_CC3:
        raise SystemExit(
            "mcp_eval_cc3: questions.json ids must match the harness question order exactly"
        )
    for q in questions:
        missing = [k for k in ("id", "question", "tool_types", "steps", "expected", "kind") if k not in q]
        if missing:
            raise SystemExit(f"mcp_eval_cc3: question {q.get('id')!r} missing fields: {missing}")
        if q["kind"] not in _KINDS:
            raise SystemExit(f"mcp_eval_cc3: question {q['id']!r} bad kind: {q['kind']!r}")
    return data


# ---------------------------------------------------------------------------
# CLI（prepare/check——CC2 同款双命令面）
# ---------------------------------------------------------------------------

def prepare(out_dir: Path) -> int:
    """建夹具 + 跑链 + 打印 9 题（英文）+ 提示 vrp mcp <fixture> 连接答题。"""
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
    print("  python -m vrp.mcp_eval_cc3 check answers.json")
    return 0


def check(answers_path: Path) -> int:
    """离线对答案（对比 questions.json 钉死 expected，不重跑管道）。"""
    answers = json.loads(Path(answers_path).read_text(encoding="utf-8"))
    if not isinstance(answers, dict):
        print("answers file must be a JSON object mapping question ids to answers")
        return 1
    return mcp_eval.grade(answers, load_questions())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vrp.mcp_eval_cc3",
        description="Security MCP usability eval (CC3): prepare the fixture, then check answers.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_prepare = sub.add_parser(
        "prepare", help="build the sec-app fixture repo, run the pipeline + s2-secscan, print the 9 questions"
    )
    p_prepare.add_argument(
        "--out",
        default=str(Path(tempfile.gettempdir()) / "vrp-mcp-eval-cc3"),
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
