"""#366：bootstrap.py 环境自举专测——testdebt 消费闭环补测试。

根因实录：bootstrap.py 零测试零引用（安装脚本独立入口，testdebt
bootstrap 面 11 席全登 top12——#365 排除伪符号后真债面干净浮现）；
本批清偿=11 席函数全覆盖（纯逻辑直测+subprocess/网络面 monkeypatch
smoke——真实安装动作不触发，环境副作用零）。
"""

from __future__ import annotations

import io
import json
import zipfile
from types import SimpleNamespace

import pytest

import bootstrap


def _fake_run(calls, rc=0):
    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return rc
    return run


# ---- _run / _npm_bin（75/80）----


def test_run_prints_command_and_returns_rc(capsys, monkeypatch):
    """_run 契约：命令行打印（$ 前缀人读面）+ returncode 透传。"""
    monkeypatch.setattr(
        bootstrap.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=7)
    )
    assert bootstrap._run(["npm", "install", "--x=1"]) == 7
    out = capsys.readouterr().out
    assert "$ npm install --x=1" in out


def test_npm_bin_missing_exits(monkeypatch):
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit, match="npm not found"):
        bootstrap._npm_bin()


def test_npm_bin_found(monkeypatch):
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: "C:/npm.cmd" if name == "npm" else None)
    assert bootstrap._npm_bin() == "C:/npm.cmd"


# ---- install_npm_sandboxes（87）----


def test_install_npm_sandboxes_writes_manifests(tmp_path, capsys, monkeypatch):
    """六沙箱 manifest 契约：name/private/version/dependencies 钉结构。"""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(bootstrap, "WORK", work)
    monkeypatch.setattr(bootstrap, "_npm_bin", lambda: "npm")
    calls: list = []
    monkeypatch.setattr(bootstrap, "_run", _fake_run(calls, rc=0))
    bootstrap.install_npm_sandboxes()
    assert len(calls) == len(bootstrap.NPM_SANDBOXES)
    for name, deps in bootstrap.NPM_SANDBOXES:
        manifest = work / name / "package.json"
        assert manifest.is_file(), name
        data = json.loads(manifest.read_text(encoding="utf-8"))
        assert data["name"] == f"vrp-sandbox-{name}"
        assert data["private"] is True
        assert data["dependencies"] == deps
        assert calls and calls[0][0][0] == "npm"  # npm install 面真命令
    assert "[npm] stryker" in capsys.readouterr().out


def test_install_npm_sandboxes_failure_exits(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(bootstrap, "WORK", work)
    monkeypatch.setattr(bootstrap, "_npm_bin", lambda: "npm")
    monkeypatch.setattr(bootstrap, "_run", _fake_run([], rc=1))
    with pytest.raises(SystemExit, match="npm install failed for sandbox astgrep"):
        bootstrap.install_npm_sandboxes()


# ---- install_difftastic（101）----


def test_install_difftastic_non_windows_skips(capsys, monkeypatch):
    monkeypatch.setattr(bootstrap.platform, "system", lambda: "Linux")
    bootstrap.install_difftastic()  # 无网络面——非 Windows 早退
    assert "non-Windows host" in capsys.readouterr().out


def test_install_difftastic_present_skips(tmp_path, capsys, monkeypatch):
    exe = tmp_path / "difft.exe"
    exe.write_bytes(b"x")
    monkeypatch.setattr(bootstrap, "DIFFT_EXE", exe)
    bootstrap.install_difftastic()  # 已存在早退——不触下载
    assert "already present - skip" in capsys.readouterr().out


def test_install_difftastic_downloads_and_installs(tmp_path, capsys, monkeypatch):
    """下载安装全链 smoke：内存 zip（urlopen 假件）→解包 exe→archive 清理。"""
    exe_dir = tmp_path / "difftastic"
    exe = exe_dir / "difft.exe"
    monkeypatch.setattr(bootstrap, "DIFFT_EXE", exe)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("difft-0.72.0/difft.exe", b"MZfake")
    payload = buf.getvalue()

    class _FakeResp:
        """urlopen 假件：read(n) 按 offset 切块——copyfileobj 空读终止契约
        （首版 read 忽略 n 永返全量 payload -> copyfileobj 死循环写盘 1.2GB
        至 D 盘满，磁盘事故实录；块语义=流终止语义，假件必须诚实）。"""

        def __init__(self, data):
            self._data = data
            self._pos = 0

        def read(self, n=-1):
            size = len(self._data) if not n or n < 0 else n
            chunk = self._data[self._pos : self._pos + size]
            self._pos += len(chunk)
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(
        bootstrap.urllib.request, "urlopen", lambda url, timeout=0: _FakeResp(payload)
    )
    bootstrap.install_difftastic()
    assert exe.read_bytes() == b"MZfake"
    assert not (exe_dir / f"difft-{bootstrap.DIFFT_VERSION}.zip").exists()  # archive 清理
    assert "installed" in capsys.readouterr().out


# ---- install_pip（120）/ install_cargo_mutants（128）----


def test_install_pip_success_and_failure(monkeypatch):
    calls: list = []
    monkeypatch.setattr(bootstrap, "_run", _fake_run(calls, rc=0))
    bootstrap.install_pip()
    assert calls[0][0][0].endswith("python") or calls[0][0][0] == bootstrap.sys.executable
    monkeypatch.setattr(bootstrap, "_run", _fake_run([], rc=3))
    with pytest.raises(SystemExit, match=r"pip install failed \(rc=3\)"):
        bootstrap.install_pip()


def test_install_cargo_mutants_no_cargo_returns(capsys, monkeypatch):
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: None)
    bootstrap.install_cargo_mutants()  # cargo 缺席诚实提示非崩
    assert "cargo not found" in capsys.readouterr().out


def test_install_cargo_mutants_failure_exits(monkeypatch):
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: "cargo" if name == "cargo" else None)
    monkeypatch.setattr(bootstrap, "_run", _fake_run([], rc=1))
    with pytest.raises(SystemExit, match="cargo install cargo-mutants failed"):
        bootstrap.install_cargo_mutants()


# ---- install_archify（140）----


def _patch_archify_paths(monkeypatch, tmp_path):
    root = tmp_path / "root"
    (root / "work").mkdir(parents=True)
    monkeypatch.setattr(bootstrap, "ROOT", root)
    monkeypatch.setattr(bootstrap, "WORK", root / "work")
    mjs = root / "work" / "archify" / "archify" / "bin" / "archify.mjs"
    monkeypatch.setattr(bootstrap, "ARCHIFY_MJS", mjs)
    return root, mjs


def test_install_archify_present_skips(capsys, monkeypatch, tmp_path):
    _, mjs = _patch_archify_paths(monkeypatch, tmp_path)
    mjs.parent.mkdir(parents=True)
    mjs.write_text("// ok", encoding="utf-8")
    bootstrap.install_archify()
    assert "already present - skip" in capsys.readouterr().out


def test_install_archify_sibling_copy(capsys, monkeypatch, tmp_path):
    """同级项目优先复制契约：sibling checkout 在→copytree 零 git 触达。"""
    _root, mjs = _patch_archify_paths(monkeypatch, tmp_path)
    sibling = tmp_path / "archify" / "archify"  # ROOT.parent/archify/archify
    (sibling / "bin").mkdir(parents=True)
    (sibling / "bin" / "archify.mjs").write_text("// sibling", encoding="utf-8")
    calls: list = []
    monkeypatch.setattr(bootstrap, "_run", _fake_run(calls, rc=0))
    bootstrap.install_archify()
    assert mjs.is_file()
    assert mjs.read_text(encoding="utf-8") == "// sibling"
    assert calls == []  # 复制路径零 git 调用
    assert "copied" in capsys.readouterr().out


def test_install_archify_clone_fallback(capsys, monkeypatch, tmp_path):
    """clone 兜底契约：sibling 缺席→git clone 钉 commit→ARCHIFY_MJS 验证。"""
    _root, mjs = _patch_archify_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: "git" if name == "git" else None)
    calls: list = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["git", "clone"]:
            mjs.parent.mkdir(parents=True, exist_ok=True)
            mjs.write_text("// cloned", encoding="utf-8")
        return 0

    monkeypatch.setattr(bootstrap, "_run", fake_run)
    bootstrap.install_archify()
    assert mjs.is_file()
    assert calls[0][:2] == ["git", "clone"]  # clone 在前
    assert calls[1][:2] == ["git", "-C"] and calls[1][3] == "checkout"  # checkout 钉 commit 在后
    assert calls[1][4] == bootstrap.ARCHIFY_COMMIT
    assert "cloning" in capsys.readouterr().out


# ---- _exists / _glob_exists（178/207）----


def test_exists_and_glob_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "ROOT", tmp_path)
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("y", encoding="utf-8")
    assert bootstrap._exists("a.txt") is True
    assert bootstrap._exists("missing.txt") is False
    assert bootstrap._glob_exists("sub/*.txt") is True
    assert bootstrap._glob_exists("sub/*.md") is False


# ---- report（182）----


def test_report_all_ok(capsys, monkeypatch):
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: f"C:/{name}.exe")
    monkeypatch.setattr(bootstrap, "_glob_exists", lambda pattern: True)
    monkeypatch.setattr(bootstrap, "_exists", lambda rel: True)
    monkeypatch.setattr(bootstrap, "DIFFT_EXE", SimpleNamespace(is_file=lambda: True))
    monkeypatch.setattr(bootstrap, "ARCHIFY_MJS", SimpleNamespace(is_file=lambda: True))
    assert bootstrap.report() == 0
    out = capsys.readouterr().out
    assert "MISS" not in out  # 13 项全 OK
    assert "CBM 未安装" not in out
    assert out.count("OK  ") == 13


def test_report_missing_cbm_hint(capsys, monkeypatch):
    """CBM 缺席专用提示（S1 索引核心不可替代——安装指路不误人）。"""
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: None)
    monkeypatch.setattr(bootstrap, "_glob_exists", lambda pattern: False)
    monkeypatch.setattr(bootstrap, "_exists", lambda rel: False)
    monkeypatch.setattr(bootstrap, "DIFFT_EXE", SimpleNamespace(is_file=lambda: False))
    monkeypatch.setattr(bootstrap, "ARCHIFY_MJS", SimpleNamespace(is_file=lambda: False))
    assert bootstrap.report() == 0
    out = capsys.readouterr().out
    assert "CBM 未安装" in out
    assert bootstrap.CBM_URL in out
    assert bootstrap.CBM_VERSION in out


# ---- main（211）----


def test_main_skip_all_only_reports(monkeypatch, capsys, tmp_path):
    """全 skip 契约：安装动作零触发，就绪报告仍出（read-only 面可达）。"""
    calls: list = []
    for fn in ("install_pip", "install_npm_sandboxes", "install_difftastic",
               "install_cargo_mutants", "install_archify"):
        monkeypatch.setattr(bootstrap, fn, lambda name=fn: calls.append(name))
    monkeypatch.setattr(bootstrap, "report", lambda: calls.append("report") or 0)
    monkeypatch.setattr(bootstrap, "WORK", tmp_path)
    monkeypatch.setattr("sys.argv", ["bootstrap.py", "--skip-npm", "--skip-pip", "--skip-difft"])
    bootstrap.main()
    assert calls == ["report"]  # 安装全跳


def test_main_runs_installers_in_order(monkeypatch, tmp_path):
    """默认+with 面：pip→npm→difft→（cargo-mutants/archify 可选）→report 序。"""
    calls: list = []
    for fn in ("install_pip", "install_npm_sandboxes", "install_difftastic",
               "install_cargo_mutants", "install_archify"):
        monkeypatch.setattr(bootstrap, fn, lambda name=fn: calls.append(name))
    monkeypatch.setattr(bootstrap, "report", lambda: calls.append("report") or 0)
    monkeypatch.setattr(bootstrap, "WORK", tmp_path)  # mkdir(exist_ok=True) 面
    monkeypatch.setattr(
        "sys.argv",
        ["bootstrap.py", "--with-cargo-mutants", "--with-archify"],
    )
    bootstrap.main()
    assert calls == [
        "install_pip",
        "install_npm_sandboxes",
        "install_difftastic",
        "install_cargo_mutants",
        "install_archify",
        "report",
    ]
