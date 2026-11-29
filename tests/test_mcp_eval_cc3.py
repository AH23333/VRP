"""CC3：安全面 MCP 可用性 eval 题集测试（EE5，构想v14）。

覆盖：questions.json schema 完整（含诚实空集探针在场）/ 工具类型覆盖
（sinks+taint_candidates 必在）/ 漂移警报（recompute_truth == 钉死值）/
判分（全对 rc0、错缺 rc1）/ 夹具确定性（两次 _write_fixture 字节一致）/
prepare 面打印。

夹具 module 级共享：一次管道+secscan 多测试只读复用（conftest 风格
约束）。mcp 包缺失整文件 skip（spec 红线：optional extra 不硬依赖）。
"""

import json
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from vrp import mcp_eval_cc3, mcp_server


@pytest.fixture(scope="module")
def fixture_repo(tmp_path_factory) -> Path:
    """module 级共享夹具：建 sec-app + git init + 全链管道 + secscan（一次）。"""
    out = tmp_path_factory.mktemp("mcp-eval-cc3-fixture")
    return mcp_eval_cc3.build_fixture(out)


def _questions() -> list[dict]:
    return mcp_eval_cc3.load_questions()["questions"]


def _write_answers(tmp_path: Path, answers: dict) -> Path:
    path = Path(tmp_path) / "answers.json"
    path.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
    return path


def _correct_answers() -> dict:
    return {q["id"]: q["expected"] for q in _questions()}


def test_questions_schema():
    """①恰 9 题 + schema 完整（id 唯一且与 harness 题序对齐/kind 合法/tool_types ⊆ 19 类型）。"""
    data = json.loads(mcp_eval_cc3.QUESTIONS_PATH_CC3.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["fixture_notes"]
    qs = data["questions"]
    assert len(qs) == 9
    assert [q["id"] for q in qs] == list(mcp_eval_cc3.QUESTION_IDS_CC3)
    valid_types = set(mcp_server._VRP_QUERY_TYPES)
    for q in qs:
        for field in ("id", "question", "tool_types", "steps", "expected", "kind"):
            assert field in q, f"{q.get('id')} missing {field}"
        assert q["kind"] in ("number", "string", "list")
        assert q["question"] and q["steps"]
        assert q["tool_types"] and set(q["tool_types"]) <= valid_types
    mcp_eval_cc3.load_questions()  # harness 侧校验也须通过


def test_honest_empty_probe_pinned():
    """②诚实空集探针在场：c06 干净模块钉 expected=0（'无发现'必须如实呈现）。"""
    probes = [q for q in _questions() if q["id"] == "c06_clean_module_sinks"]
    assert len(probes) == 1
    assert probes[0]["expected"] == 0
    assert probes[0]["kind"] == "number"


def test_tool_type_coverage():
    """③每题工具并集覆盖 sinks+taint_candidates（EE5 消费面题集下限）。"""
    union: set[str] = set()
    for q in _questions():
        union |= set(q["tool_types"])
    assert {"sinks", "taint_candidates"} <= union
    assert len(union) >= 3


def test_drift_alarm(fixture_repo):
    """④漂移警报：recompute_truth == questions.json 钉死 expected（逐题对比）。

    重算器在 tests/mcp_eval_cc3_truth.py（防侧信道：真实 MCP 工具面）。
    变红 = 管道改了答案，须人工重钉 questions.json 并记交接（维护纪律）；
    失败信息含重算值，据此重钉。
    """
    from tests import mcp_eval_cc3_truth

    truth = mcp_eval_cc3_truth.recompute_truth(fixture_repo)
    for q in _questions():
        assert truth[q["id"]] == q["expected"], (
            f"drift: {q['id']} recomputed {truth[q['id']]!r} != pinned {q['expected']!r}"
        )


def test_check_all_correct_rc0(tmp_path, capsys):
    """⑤判分器：全对 answers.json 得 9/9 rc=0。"""
    path = _write_answers(tmp_path, _correct_answers())
    rc = mcp_eval_cc3.main(["check", str(path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "score: 9/9" in out
    assert out.count("\u2713") == 9


def test_check_wrong_and_missing_rc1(tmp_path, capsys):
    """⑥判分器：错答与缺答各计 0 分，rc=1（缺答=错）。"""
    answers = _correct_answers()
    answers["c01_total_sinks"] = 999  # 错答
    del answers["c08_dead_code_sink"]  # 缺答
    path = _write_answers(tmp_path, answers)
    rc = mcp_eval_cc3.main(["check", str(path)])
    out = capsys.readouterr().out
    assert rc == 1
    assert "score: 7/9" in out
    assert "\u2717 c01_total_sinks: wrong answer" in out
    assert "\u2717 c08_dead_code_sink: missing answer" in out


def test_write_fixture_deterministic(tmp_path):
    """⑦夹具确定性：两次 _write_fixture 产物逐文件字节一致。"""
    a = tmp_path / "a" / mcp_eval_cc3.FIXTURE_NAME_CC3
    b = tmp_path / "b" / mcp_eval_cc3.FIXTURE_NAME_CC3
    mcp_eval_cc3._write_fixture(a)
    mcp_eval_cc3._write_fixture(b)
    files_a = sorted(p.relative_to(a).as_posix() for p in a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file())
    assert files_a == files_b
    assert len(files_a) == 9
    for rel in files_a:
        assert (a / rel).read_bytes() == (b / rel).read_bytes(), f"non-deterministic: {rel}"


def test_prepare_prints_all_question_ids(tmp_path, capsys, monkeypatch):
    """⑧prepare 面：输出含全部 9 题与题面 + vrp mcp 连接提示（build_fixture 打桩免跑管道）。"""

    def fake_build(out_dir, print_fn=None) -> Path:
        repo = Path(out_dir) / mcp_eval_cc3.FIXTURE_NAME_CC3
        repo.mkdir(parents=True, exist_ok=True)
        return repo

    monkeypatch.setattr(mcp_eval_cc3, "build_fixture", fake_build)
    rc = mcp_eval_cc3.main(["prepare", "--out", str(tmp_path / "prep")])
    out = capsys.readouterr().out
    assert rc == 0
    for q in _questions():
        assert q["id"] in out
        assert q["question"] in out
    assert "vrp mcp" in out
    assert "answers.json" in out
