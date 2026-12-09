"""CLI 薄派发壳 smoke（#362）：#361 覆盖刷新后 top50 measured-untested 残余
定界的壳层穿透——cli.main([...]) 全链派发（argparse→cmd_* 壳→模块函数）。

模块逻辑各已有专测（test_assess/test_s2_mutate_run/test_auto_curate/
test_fixpropose/test_chat）；此处只测壳契约：旗标→参数转递、
ValueError→SystemExit 转译、rc 透传、输出面。mcp main 与 s2a_overview
残余席分别在 test_mcp_server.py / test_render_fusion.py。
"""

import sqlite3
from pathlib import Path

import pytest

from vrp import cli

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"


def _mkrepo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    return repo


def _mk_facts_db(repo: Path) -> None:
    """落盘最小 facts.db：schema+meta.git_head=''（tmp 非 git 仓，
    current_git_head=='' → freshness 守卫通过）。"""
    (repo / ".vrp").mkdir(exist_ok=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")
        con.commit()
    finally:
        con.close()


def test_cmd_assess_dispatch(tmp_path, capsys):
    repo = _mkrepo(tmp_path)
    assert cli.main(["assess", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "vrp assess - " in out


def test_cmd_mutate_run_dispatch(tmp_path, monkeypatch, capsys):
    repo = _mkrepo(tmp_path)
    _mk_facts_db(repo)
    seen = {}

    def fake_run(repo_arg, con_arg, budget, timeout):
        seen["budget"] = budget
        seen["timeout"] = timeout
        return {"status": "no-targets"}

    monkeypatch.setattr(cli.s2_mutate_run, "run", fake_run)
    rc = cli.main(["mutate-run", str(repo), "--budget", "3", "--timeout", "77"])
    assert rc == 0
    assert seen == {"budget": 3, "timeout": 77}
    out = capsys.readouterr().out
    assert "no mutation targets" in out


def test_cmd_auto_curate_dispatch(tmp_path, monkeypatch, capsys):
    repo = _mkrepo(tmp_path)
    seen = {}

    def fake_run(repo_arg, task, budget, model_override):
        seen.update(task=task, budget=budget, model_override=model_override)
        return {
            "run_id": "r1",
            "task": task,
            "model": model_override or "m",
            "slices": 2,
            "structure": "ok",
            "enforce": "ok",
            "rc": 7,
        }

    monkeypatch.setattr(cli.auto_curate, "run_auto_curate", fake_run)
    rc = cli.main(
        ["curate-auto", str(repo), "--task", "T1", "--budget", "99", "--model", "my-model"]
    )
    assert rc == 7  # rc 透传（非零也是成功路径契约）
    assert seen == {"task": "T1", "budget": 99, "model_override": "my-model"}
    out = capsys.readouterr().out
    assert "== auto-curate ==" in out


def test_cmd_auto_curate_config_missing_systemexit(tmp_path):
    repo = _mkrepo(tmp_path)
    with pytest.raises(SystemExit, match="config missing"):
        cli.main(["curate-auto", str(repo)])


def test_cmd_fixpropose_dispatch(tmp_path, monkeypatch, capsys):
    repo = _mkrepo(tmp_path)
    seen = {}

    def fake_run(repo_arg, finding_id, model_override, force):
        seen.update(finding_id=finding_id, model_override=model_override, force=force)
        return {
            "run_id": "r2",
            "finding_id": finding_id,
            "model": model_override or "m",
            "status": "drafted",
            "attempts": 1,
            "proposal": "p.json",
            "rc": 3,
        }

    monkeypatch.setattr(cli.fixpropose_mod, "run_fixpropose", fake_run)
    rc = cli.main(["fixpropose", str(repo), "42", "--model", "m2", "--force"])
    assert rc == 3  # rc 透传
    assert seen == {"finding_id": 42, "model_override": "m2", "force": True}
    out = capsys.readouterr().out
    assert "== fixpropose ==" in out


def test_cmd_fixpropose_config_missing_systemexit(tmp_path):
    repo = _mkrepo(tmp_path)
    with pytest.raises(SystemExit, match="config missing"):
        cli.main(["fixpropose", str(repo), "1"])


def test_cmd_chat_tty_guard_systemexit(tmp_path):
    repo = _mkrepo(tmp_path)
    # pytest 捕获下面 stdin 非 TTY → run_chat 诚实拒（pipe mode is not supported）
    with pytest.raises(SystemExit, match="interactive terminal"):
        cli.main(["chat", str(repo)])
