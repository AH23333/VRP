"""CC2：MCP 可用性 eval 题集测试。

覆盖：questions.json schema 完整 / 漂移警报（recompute_truth == 钉死值）/
判分器语义（全对 rc0、错缺 rc1、列表乱序、字符串 trim、多答警告）/
夹具确定性（两次 _write_fixture 字节一致）/ prepare 面打印 / 工具类型覆盖。

夹具 module 级共享：一次管道多测试只读复用（conftest 风格约束）。
mcp 包缺失整文件 skip（spec 红线：optional extra 不硬依赖）。
"""

import json
import os
import stat
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from vrp import mcp_eval, mcp_server


@pytest.fixture(scope="module")
def fixture_repo(tmp_path_factory) -> Path:
    """module 级共享夹具：建 todo-app + git init + 全链管道（一次）。"""
    out = tmp_path_factory.mktemp("mcp-eval-fixture")
    return mcp_eval.build_fixture(out)


def _questions() -> list[dict]:
    return mcp_eval.load_questions()["questions"]


def _write_answers(tmp_path: Path, answers: dict) -> Path:
    path = Path(tmp_path) / "answers.json"
    path.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
    return path


def _correct_answers() -> dict:
    return {q["id"]: q["expected"] for q in _questions()}


def test_questions_schema():
    """①恰 10 题 + schema 完整（id 唯一且与 harness 题序对齐/kind 合法/tool_types ⊆ 17 类型）。"""
    data = json.loads(mcp_eval.QUESTIONS_PATH.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["fixture_notes"]
    qs = data["questions"]
    assert len(qs) == 10
    assert [q["id"] for q in qs] == list(mcp_eval.QUESTION_IDS)
    valid_types = set(mcp_server._VRP_QUERY_TYPES)
    for q in qs:
        for field in ("id", "question", "tool_types", "steps", "expected", "kind"):
            assert field in q, f"{q.get('id')} missing {field}"
        assert q["kind"] in ("number", "string", "list")
        assert q["question"] and q["steps"]
        assert q["tool_types"] and set(q["tool_types"]) <= valid_types
    mcp_eval.load_questions()  # harness 侧校验也须通过


def test_tool_type_coverage():
    """⑧每题 tool_types 去重后 ≥8 种 vrp_query 类型（题集复杂度下限）。"""
    union: set[str] = set()
    for q in _questions():
        union |= set(q["tool_types"])
    assert len(union) >= 8


def test_drift_alarm(fixture_repo):
    """②漂移警报：recompute_truth == questions.json 钉死 expected（逐题对比）。

    重算器在 tests/mcp_eval_truth.py（BB5 census：vrp 运行时 asyncio 零使用）。
    变红 = 管道改了答案，须人工重钉 questions.json 并记交接（维护纪律）；
    失败信息含重算值，据此重钉。
    """
    from tests import mcp_eval_truth

    truth = mcp_eval_truth.recompute_truth(fixture_repo)
    for q in _questions():
        assert truth[q["id"]] == q["expected"], (
            f"drift: {q['id']} recomputed {truth[q['id']]!r} != pinned {q['expected']!r}"
        )


def test_check_all_correct_rc0(tmp_path, capsys):
    """③判分器：全对 answers.json 得 10/10 rc=0。"""
    path = _write_answers(tmp_path, _correct_answers())
    rc = mcp_eval.main(["check", str(path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "score: 10/10" in out
    assert out.count("\u2713") == 10


def test_check_wrong_and_missing_rc1(tmp_path, capsys):
    """④判分器：错答与缺答各计 0 分，rc=1（缺答=错）。"""
    answers = _correct_answers()
    answers["q01_symbol_count"] = 999  # 错答
    del answers["q03_dead_code"]  # 缺答
    path = _write_answers(tmp_path, answers)
    rc = mcp_eval.main(["check", str(path)])
    out = capsys.readouterr().out
    assert rc == 1
    assert "score: 8/10" in out
    assert "\u2717 q01_symbol_count: wrong answer" in out
    assert "\u2717 q03_dead_code: missing answer" in out


def test_check_list_order_insensitive_with_trim(tmp_path, capsys):
    """⑤列表 order-insensitive（逐元素 trim）：全部反转 + 元素带空白仍 10/10。"""
    answers = _correct_answers()
    answers["q02_module_list"] = ["  tests  ", ".", "  app "]
    answers["q05_callees_of_run"] = list(reversed(answers["q05_callees_of_run"]))
    answers["q06_path_main_to_models"] = list(reversed(answers["q06_path_main_to_models"]))
    path = _write_answers(tmp_path, answers)
    rc = mcp_eval.main(["check", str(path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "score: 10/10" in out


def test_check_string_trim(tmp_path, capsys):
    """判分语义补充：字符串答案 trim 后精确（大小写敏感，'  app  ' == 'app'）。"""
    answers = _correct_answers()
    answers["q07_partition_of_store"] = "  app  "
    path = _write_answers(tmp_path, answers)
    rc = mcp_eval.main(["check", str(path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "score: 10/10" in out


def test_check_extra_answer_warns_not_scores(tmp_path, capsys):
    """多答=警告不计分：未知 id 出警告行，全对仍 10/10 rc=0。"""
    answers = _correct_answers()
    answers["q99_bogus"] = "noise"
    path = _write_answers(tmp_path, answers)
    rc = mcp_eval.main(["check", str(path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "warning: ignored unknown answer keys: q99_bogus" in out
    assert "score: 10/10" in out


def test_write_fixture_deterministic(tmp_path):
    """⑥夹具确定性：两次 _write_fixture 产物逐文件字节一致。"""
    a = tmp_path / "a" / mcp_eval.FIXTURE_NAME
    b = tmp_path / "b" / mcp_eval.FIXTURE_NAME
    mcp_eval._write_fixture(a)
    mcp_eval._write_fixture(b)
    files_a = sorted(p.relative_to(a).as_posix() for p in a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file())
    assert files_a == files_b
    assert len(files_a) == 12
    for rel in files_a:
        assert (a / rel).read_bytes() == (b / rel).read_bytes(), f"non-deterministic: {rel}"


def test_prepare_prints_all_question_ids(tmp_path, capsys, monkeypatch):
    """⑦prepare 面：输出含全部 10 题与题面 + vrp mcp 连接提示（build_fixture 打桩免跑管道）。"""

    def fake_build(out_dir, print_fn=None) -> Path:
        repo = Path(out_dir) / mcp_eval.FIXTURE_NAME
        repo.mkdir(parents=True, exist_ok=True)
        return repo

    monkeypatch.setattr(mcp_eval, "build_fixture", fake_build)
    rc = mcp_eval.main(["prepare", "--out", str(tmp_path / "prep")])
    out = capsys.readouterr().out
    assert rc == 0
    for q in _questions():
        assert q["id"] in out
        assert q["question"] in out
    assert "vrp mcp" in out
    assert "answers.json" in out


def test_rmtree_removes_readonly_tree(tmp_path):
    """#370 清偿席 0.1175：_rmtree Windows 只读位适配——onexc 清只读位
    再删（git objects 同型场景：裸 rmtree 拒绝访问）。"""
    tree = tmp_path / "rt"
    sub = tree / "objects"
    sub.mkdir(parents=True)
    ro = sub / "pack.dat"
    ro.write_bytes(b"x")
    os.chmod(ro, stat.S_IREAD)
    (tree / "plain.txt").write_text("y", encoding="utf-8")
    mcp_eval._rmtree(tree)
    assert not tree.exists()
