"""Y25 vrp notebook：静态 .ipynb 导出——确定性字节+schema 面+单元可执行。

夹具形态：executescript facts_schema.sql 建 facts.db（repair/xrepo 测试
同模式）。单元执行面=monkeypatch.chdir(repo) 后逐 code 单元 exec——
消费者路径的诚实冒烟：预置单元 SQL 对真 schema 全绿（不依赖 Jupyter
前端）。确定性面：两仓两导出字节相等 + 工件不含机器本地路径（M17
同纪律）。
"""

import json
import sqlite3
from pathlib import Path

from vrp import cli

SCHEMA = (Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql").read_text(encoding="utf-8")


def _mk_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        con.executescript(SCHEMA)
        con.commit()
    finally:
        con.close()
    return repo


def test_notebook_deterministic_bytes(tmp_path):
    """同构两仓两导出：字节一致（无时间戳/无仓名内嵌/无本地路径）。"""
    repo_a = _mk_repo(tmp_path, "repo-a")
    repo_b = _mk_repo(tmp_path, "repo-b")
    cli.main(["notebook", str(repo_a)])
    cli.main(["notebook", str(repo_b)])
    a = (repo_a / ".vrp" / "notebook.ipynb").read_bytes()
    b = (repo_b / ".vrp" / "notebook.ipynb").read_bytes()
    assert a == b
    assert a.endswith(b"\n")


def test_notebook_schema_and_portability(tmp_path):
    """nbformat 4 结构面 + 工件不含机器本地绝对路径。"""
    repo = _mk_repo(tmp_path)
    assert cli.main(["notebook", str(repo)]) == 0
    nb = json.loads((repo / ".vrp" / "notebook.ipynb").read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    cells = nb["cells"]
    assert len(cells) >= 6
    assert any(c["cell_type"] == "markdown" for c in cells)
    for cell in cells:
        assert cell["metadata"] == {}
        assert isinstance(cell["source"], list)
        if cell["cell_type"] == "code":
            assert cell["execution_count"] is None
            assert cell["outputs"] == []
    flat = "".join("".join(cell["source"]) for cell in cells)
    assert str(tmp_path) not in flat
    assert ":\\" not in flat  # 无盘符式机器本地路径（file:.vrp 相对 URI 不中弹）


def test_notebook_cells_execute_against_facts(tmp_path, monkeypatch):
    """消费者路径冒烟：逐 code 单元 exec 全绿（cwd=repo 的相对 URI 达库）。"""
    repo = _mk_repo(tmp_path)
    cli.main(["notebook", str(repo)])
    nb = json.loads((repo / ".vrp" / "notebook.ipynb").read_text(encoding="utf-8"))
    monkeypatch.chdir(repo)
    env: dict = {}
    for cell in nb["cells"]:
        if cell["cell_type"] != "code":
            continue
        exec(compile("".join(cell["source"]), "<cell>", "exec"), env)  # noqa: S102 - 被测面本身（notebook 单元执行验证）
    assert isinstance(env["con"], sqlite3.Connection)
    assert env["tables"]  # overview 单元产出表清单
    assert env["con"].execute("SELECT 1").fetchone() == (1,)
    env["con"].close()


def test_notebook_out_flag_and_json_face(tmp_path, capsys):
    """--out 改道 + --json 机读面（cells 计数与 build_notebook 对账）。"""
    repo = _mk_repo(tmp_path)
    out = tmp_path / "nb.ipynb"
    assert cli.main(["notebook", str(repo), "--out", str(out), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["notebook"].endswith("nb.ipynb")
    assert payload["code_cells"] == 6
    assert payload["markdown_cells"] == 2
    assert out.exists()


def test_notebook_render_text_face(tmp_path, capsys):
    """人读面：ASCII 头 + cells 计数（stdout 经 _print_text 出口）。"""
    repo = _mk_repo(tmp_path)
    assert cli.main(["notebook", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "== vrp notebook ==" in out
    assert "cells    : 8 (6 code + 2 markdown)" in out
    assert "read-only" in out
