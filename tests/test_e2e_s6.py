"""work/e2e_s6.py 四函数单测 + import 安全性（#372 批）。

e2e_s6.py 是 S6 事务全链手工 e2e 脚本（tx-001~tx-007+transact-batch，
真跑约 1-2 分钟），历史上不可 import——模块级直接执行 rmtree+全链。
#372 重构把主体包进 `if __name__ == "__main__"` 守卫：import 安全、
手工跑行为不变、零新符号。本文件锁定这三条性质：

- test_import_is_safe：import 无副作用（不触碰 tx-e2e 沙箱与 CBM 缓存），
  守卫缺失时 import 即跑全链+删沙箱——回归立即暴露；
- run/git：expect_rc 收口（不符 print FAIL + SystemExit 1）；
- write_tx：JSON 落盘往返（ensure_ascii=False）；
- transact：status/failed_gate/code 三断言分支 + --confirm 透传，
  以假 run stub + 预构造 verdict 隔离（不跑真 transact）。
"""

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"
SCRATCH_REAL = WORK / "tx-e2e"
CACHE_DB_REAL = Path(r"D:\cbm-cache") / "tx-e2e.db"


def _import_e2e_s6():
    sys.path.insert(0, str(WORK))
    try:
        return importlib.import_module("e2e_s6")
    finally:
        sys.path.remove(str(WORK))


@pytest.fixture
def e2e():
    mod = sys.modules.get("e2e_s6")
    if mod is None:
        mod = _import_e2e_s6()
    return mod


def test_import_is_safe():
    """import 只执行常量+def：不删/建 tx-e2e 沙箱，不动 CBM 缓存。"""
    sys.modules.pop("e2e_s6", None)
    scratch_before = SCRATCH_REAL.exists()
    cache_before = CACHE_DB_REAL.exists()
    mod = _import_e2e_s6()
    assert SCRATCH_REAL.exists() == scratch_before
    assert CACHE_DB_REAL.exists() == cache_before
    assert mod.ROOT == ROOT
    assert mod.SCRATCH == SCRATCH_REAL
    for name in ("run", "git", "write_tx", "transact"):
        assert callable(getattr(mod, name)), name


def test_run_help(e2e):
    out = e2e.run(["--help"])
    assert out.startswith("usage: vrp")


def test_run_expect_rc_mismatch_exits(e2e, capsys):
    with pytest.raises(SystemExit) as ei:
        e2e.run(["--help"], expect_rc=99)
    assert ei.value.code == 1
    assert "FAIL rc=" in capsys.readouterr().out


def test_git_version(e2e, monkeypatch, tmp_path):
    monkeypatch.setattr(e2e, "SCRATCH", tmp_path)
    out = e2e.git("--version")
    assert out.startswith("git version")


def test_git_expect_rc_mismatch_exits(e2e, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(e2e, "SCRATCH", tmp_path)
    with pytest.raises(SystemExit) as ei:
        e2e.git("--version", expect_rc=99)
    assert ei.value.code == 1
    assert "FAIL git rc=" in capsys.readouterr().out


def test_write_tx_roundtrip(e2e, monkeypatch, tmp_path):
    monkeypatch.setattr(e2e, "SCRATCH", tmp_path)
    tx = {"id": "tx-t", "type": "T4", "summary": "中文摘要", "edits": []}
    p = e2e.write_tx("tx-t.json", tx)
    assert p == str(tmp_path / ".vrp" / "tx-t.json")
    assert json.loads(Path(p).read_text(encoding="utf-8")) == tx


def _make_verdict(verdir, name, **over):
    vdir = Path(verdir) / ".vrp" / "verdicts"
    vdir.mkdir(parents=True, exist_ok=True)
    verdict = {
        "tid": "tx-t",
        "status": "committed",
        "failed_gate": None,
        "gates": [{"gate": "G4", "status": "pass", "detail": {}}],
        "confidence": "high",
    }
    verdict.update(over)
    (vdir / name).write_text(json.dumps(verdict, ensure_ascii=False), encoding="utf-8")
    return verdict


@pytest.fixture
def fake_run(e2e, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(e2e, "SCRATCH", tmp_path)

    def _run(args, expect_rc=0):
        calls.append({"args": list(args), "expect_rc": expect_rc})
        return ""

    monkeypatch.setattr(e2e, "run", _run)
    return calls


def test_transact_pass(e2e, fake_run, tmp_path):
    expected = _make_verdict(tmp_path, "tx-t.json")
    tx_file = tmp_path / "tx-t.json"
    out = e2e.transact(str(tx_file), "committed")
    assert out == expected
    call = fake_run[0]
    assert call["args"][:2] == ["transact", str(tmp_path)]
    assert call["args"][2] == str(tx_file)
    assert call["expect_rc"] == 0


def test_transact_confirm_forwarded(e2e, fake_run, tmp_path):
    _make_verdict(tmp_path, "tx-c.json")
    e2e.transact(str(tmp_path / "tx-c.json"), "committed", expect_rc=1, confirm=True)
    call = fake_run[0]
    assert call["args"][-1] == "--confirm"
    assert call["expect_rc"] == 1


def test_transact_status_mismatch_exits(e2e, fake_run, tmp_path, capsys):
    _make_verdict(tmp_path, "tx-t.json", status="committed")
    with pytest.raises(SystemExit) as ei:
        e2e.transact(str(tmp_path / "tx-t.json"), "rolled_back")
    assert ei.value.code == 1
    assert "FAIL verdict committed != rolled_back" in capsys.readouterr().out


def test_transact_failed_gate_and_code(e2e, fake_run, tmp_path, capsys):
    _make_verdict(
        tmp_path,
        "tx-f.json",
        status="rolled_back",
        failed_gate="G4",
        gates=[
            {
                "gate": "G4",
                "status": "fail",
                "detail": {"reason": "edge-mismatch", "code": "gate/G4/edge-mismatch"},
            }
        ],
    )
    out = e2e.transact(
        str(tmp_path / "tx-f.json"),
        "rolled_back",
        expect_rc=1,
        expect_failed_gate="G4",
        expect_code="gate/G4/edge-mismatch",
    )
    assert out["failed_gate"] == "G4"

    _make_verdict(
        tmp_path,
        "tx-g.json",
        status="rolled_back",
        failed_gate="G4",
        gates=[
            {"gate": "G5", "status": "fail", "detail": {"reason": "dead-code-increase"}}
        ],
    )
    with pytest.raises(SystemExit) as ei:
        e2e.transact(
            str(tmp_path / "tx-g.json"),
            "rolled_back",
            expect_failed_gate="G5",
        )
    assert ei.value.code == 1
    assert "FAIL failed_gate G4 != G5" in capsys.readouterr().out


def test_transact_code_mismatch_exits(e2e, fake_run, tmp_path, capsys):
    _make_verdict(
        tmp_path,
        "tx-h.json",
        status="rolled_back",
        failed_gate="G4",
        gates=[{"gate": "G4", "status": "fail", "detail": {"code": "gate/G4/edge-mismatch"}}],
    )
    with pytest.raises(SystemExit) as ei:
        e2e.transact(
            str(tmp_path / "tx-h.json"),
            "rolled_back",
            expect_failed_gate="G4",
            expect_code="gate/G4/structural-change",
        )
    assert ei.value.code == 1
    assert "FAIL rule code" in capsys.readouterr().out
