"""GG3 渲染层回归验收测试（#344）：解析/发现/对比纯逻辑+Edge 真实截图冒烟。

- 视口解析：合法/非法/非正数
- find_edge：VRP_EDGE_BIN 覆写优先；无覆写返回已知路径/PATH/None（类型面）
- compare_manifests：identical/diff/missing_in_base/missing_in_current 四分类
- capture_png 真实 Edge 冒烟（无浏览器 skip）：字节数/sha256 落盘一致
- run_visualcheck e2e（无浏览器 skip）：捕获→基线复制→identical→改内容→diff
- parser：子命令注册+参数解析

字节稳定性探针实证（2026-12-06，D:/vrtmp/gg3_probe）：同内容双截图同
sha256（budget 与否皆稳）；内容变更即变——identical 断言建立在实证上。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vrp import cli, visualcheck

PAGE = "<html><body><h1>vrp gg3</h1><p>probe page</p></body></html>"


def test_parse_viewports_valid_and_invalid():
    assert visualcheck.parse_viewports("1440x900, 2048x1320") == [(1440, 900), (2048, 1320)]
    assert visualcheck.parse_viewports("320x240") == [(320, 240)]
    with pytest.raises(ValueError):
        visualcheck.parse_viewports("1440")
    with pytest.raises(ValueError):
        visualcheck.parse_viewports("1440x")
    with pytest.raises(ValueError):
        visualcheck.parse_viewports("0x900")
    with pytest.raises(ValueError):
        visualcheck.parse_viewports("")


def test_find_edge_env_override(monkeypatch):
    monkeypatch.setenv("VRP_EDGE_BIN", r"C:\some\browser.exe")
    assert visualcheck.find_edge() == r"C:\some\browser.exe"
    monkeypatch.delenv("VRP_EDGE_BIN")
    found = visualcheck.find_edge()
    assert found is None or isinstance(found, str)


def _man(pairs):
    """构造 manifest：(page, viewport, sha256) 三元组列表 → manifest dict。"""
    pages: dict = {}
    for page, vp, sha in pairs:
        pages.setdefault(page, []).append({"viewport": vp, "sha256": sha})
    return {
        "pages": [
            {"page": page, "captures": caps} for page, caps in pages.items()
        ]
    }


def test_compare_manifests_four_way():
    base = _man(
        [
            ("report.html", "1440x900", "aa"),
            ("report.html", "2048x1320", "bb"),
            ("fusion.html", "1440x900", "cc"),
        ]
    )
    same = _man(
        [
            ("report.html", "2048x1320", "bb"),
            ("fusion.html", "1440x900", "cc"),
            ("report.html", "1440x900", "aa"),
        ]
    )
    assert visualcheck.compare_manifests(same, base) == {
        "status": "identical",
        "identical": [
            {"page": "fusion.html", "viewport": "1440x900"},
            {"page": "report.html", "viewport": "1440x900"},
            {"page": "report.html", "viewport": "2048x1320"},
        ],
        "diff": [],
        "missing_in_base": [],
        "missing_in_current": [],
    }

    changed = _man(
        [
            ("report.html", "1440x900", "zz"),
            ("report.html", "2048x1320", "bb"),
            ("fusion.html", "1440x900", "cc"),
        ]
    )
    result = visualcheck.compare_manifests(changed, base)
    assert result["status"] == "diff"
    assert result["diff"] == [{"page": "report.html", "viewport": "1440x900"}]

    gained = _man(
        [
            ("report.html", "1440x900", "aa"),
            ("report.html", "2048x1320", "bb"),
            ("fusion.html", "1440x900", "cc"),
            ("tour.html", "1440x900", "dd"),
        ]
    )
    result = visualcheck.compare_manifests(gained, base)
    assert result["missing_in_base"] == [{"page": "tour.html", "viewport": "1440x900"}]

    lost = _man([("report.html", "1440x900", "aa")])
    result = visualcheck.compare_manifests(lost, base)
    assert result["status"] == "diff"
    assert result["missing_in_current"] == [
        {"page": "fusion.html", "viewport": "1440x900"},
        {"page": "report.html", "viewport": "2048x1320"},
    ]


@pytest.mark.skipif(visualcheck.find_edge() is None, reason="edge browser not available")
def test_capture_png_real_edge(tmp_path):
    page = tmp_path / "page.html"
    page.write_text(PAGE, encoding="utf-8")
    out_png = tmp_path / "out" / "page.320x240.png"
    cap = visualcheck.capture_png(visualcheck.find_edge(), page, out_png, (320, 240), timeout_s=90)
    assert out_png.is_file()
    assert cap["png"] == "page.320x240.png"
    assert cap["bytes"] == out_png.stat().st_size
    assert len(cap["sha256"]) == 64


@pytest.mark.skipif(visualcheck.find_edge() is None, reason="edge browser not available")
def test_run_visualcheck_capture_and_base_compare(tmp_path):
    repo = tmp_path / "repo"
    report_dir = repo / ".vrp" / "report"
    report_dir.mkdir(parents=True)
    (report_dir / "report.html").write_text(PAGE, encoding="utf-8")

    first = visualcheck.run_visualcheck(repo, viewports="320x240")
    assert first["status"] == "ok"
    assert first["captured"] == 1
    out_dir = Path(first["out_dir"])
    manifest_path = out_dir / visualcheck.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["pages"][0]["page"] == "report.html"
    assert manifest["viewports"] == ["320x240"]

    base_dir = tmp_path / "baseline"
    base_dir.mkdir()
    manifest_path.replace(base_dir / visualcheck.MANIFEST_NAME)
    (out_dir / "report.320x240.png").replace(base_dir / "report.320x240.png")

    second = visualcheck.run_visualcheck(repo, viewports="320x240", base_dir=base_dir)
    assert second["status"] == "ok"
    assert second["comparison"]["status"] == "identical"
    assert second["comparison"]["identical"] == [
        {"page": "report.html", "viewport": "320x240"}
    ]

    (report_dir / "report.html").write_text(
        "<html><body><h1>vrp changed</h1><p>probe page</p></body></html>", encoding="utf-8"
    )
    third = visualcheck.run_visualcheck(repo, viewports="320x240", base_dir=base_dir)
    assert third["status"] == "diff"
    assert third["comparison"]["diff"] == [{"page": "report.html", "viewport": "320x240"}]

    with pytest.raises(ValueError):
        visualcheck.run_visualcheck(
            repo, viewports="320x240", base_dir=out_dir, out_dir=out_dir
        )


def test_cli_parser_has_visualcheck():
    parser = cli.build_parser()
    args = parser.parse_args(["visualcheck", "some-repo", "--base", "b", "--viewports", "800x600"])
    assert args.command == "visualcheck"
    assert args.base == "b"
    assert args.viewports == "800x600"
