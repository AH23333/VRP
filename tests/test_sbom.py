"""H2（#255）：SBOM+离线漏洞对账（vrp sbom）。

覆盖面：
- 四清单提取：requirements*.txt（PEP 508 行解析：==/range None/extras/环境
  标记/注释/-r 选项行跳过/requirements-dev.txt 分组）/pyproject.toml
  （PEP 621 dependencies+optional-dependencies；poetry 形态诚实跳过）/
  package.json+_collect_package_json（lockfileVersion 3 resolved 版本面
  packages["node_modules/<name>"].version 非根 range 面、v1 回退、npm range
  近似剥离、复合 range/git+/file:/*→None）/go.mod（单行 require+块+注释剥离）；
- SBOM 形状：CycloneDX 1.5 键/bom-ref==purl/version=None 省略键/组件排序/
  字节确定性（同清单两跑全等）；
- 简化版本比较器 _ver_cmp 边界（1.10>1.2/1.0==1.0.0/2.0>2.0b1/
  1.0<1.0.post1/1.0>1.0.0a1/v 前缀剥离）；
- load_osv 三形态（单记录/JSON 数组/目录 rglob）+坏文件计数+缺 id 跳过；
- 匹配面：_match_range introduced/fixed 边界（v==fixed 不命中）/
  last_affected 闭区间/all versions；versions 显式列表；pypi PEP 503 归一
  对齐；version_unresolved（range-only 诚实不猜）；skipped_ecosystems
  （未映射生态计数）；
- CLI 接线：夹具仓四清单 end-to-end（face/rc=0/--osv 命中 rc=1/--json
  字节钉 _dumps 同源）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vrp import sbom as sbom_mod
from vrp import cli


# --------------------------------------------------------------- 名归一与 purl

def test_normalize_pypi():
    """PEP 503：[-_.]+→- 小写；连续分隔符并一。"""
    assert sbom_mod.normalize_pypi("Requests") == "requests"
    assert sbom_mod.normalize_pypi("Django_Foo.Bar") == "django-foo-bar"
    assert sbom_mod.normalize_pypi("zope__.interface") == "zope-interface"
    assert sbom_mod.normalize_pypi("A") == "a"


def test_dep_model_and_purl():
    dep = sbom_mod._dep("pypi", "Flask", "2.3.3", True, "main", "requirements.txt")
    assert dep["name"] == "flask"  # pypi 名归一在建模处发生
    assert sbom_mod.dep_purl(dep) == "pkg:pypi/flask@2.3.3"
    loose = sbom_mod._dep("npm", "left-pad", None, False, "main", "package.json")
    assert sbom_mod.dep_purl(loose) == "pkg:npm/left-pad"  # version=None 省略 @
    go = sbom_mod._dep("golang", "github.com/pkg/errors", "v0.9.1", True, "main", "go.mod")
    assert sbom_mod.dep_purl(go) == "pkg:golang/github.com/pkg/errors@v0.9.1"


# --------------------------------------------------------------- PEP 508 行解析

@pytest.mark.parametrize("line,name,version,exact", [
    ("flask==2.3.3", "flask", "2.3.3", True),
    ("Django_Foo.Bar == 1.2", "Django_Foo.Bar", "1.2", True),  # 空格容忍+名不归一（_dep 面归一）
    ("requests[socks] >= 2.0", "requests", None, False),  # extras+range→不猜
    ("requests[socks]>=2.0; python_version<'3.8'", "requests", None, False),  # 环境标记剥离
    ("django>=3.2,<4.0", "django", None, False),
    ("# full comment", None, None, False),
    ("urllib3>=1.26  # inline comment", "urllib3", None, False),
    ("-r other-requirements.txt", None, None, False),
    ("-e .", None, None, False),
    ("", None, None, False),
])
def test_parse_requirement_line(line, name, version, exact):
    parsed = sbom_mod._parse_requirement_line(line)
    if name is None:
        assert parsed is None
        return
    assert parsed == {"name": name, "version": version, "exact": exact}


def test_collect_requirements_groups(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "flask==2.3.3\n# comment\n-r base.txt\n", encoding="utf-8"
    )
    (tmp_path / "requirements-dev.txt").write_text(
        "pytest==7.4.0\n", encoding="utf-8"
    )
    deps: list[dict] = []
    sbom_mod._collect_requirements(tmp_path, deps)
    by_source = {d["source"]: d for d in deps}
    assert by_source["requirements.txt"]["group"] == "main"
    assert by_source["requirements.txt"]["name"] == "flask"
    assert by_source["requirements-dev.txt"]["group"] == "requirements-dev"
    assert len(deps) == 2  # 注释与 -r 行不计


# --------------------------------------------------------------- pyproject

def test_collect_pyproject_pep621(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\n"
        'name = "app"\n'
        'version = "1.0.0"\n'
        "dependencies = [\n"
        '  "requests==2.31.0",\n'
        '  "urllib3>=1.26",\n'
        "]\n"
        "\n"
        "[project.optional-dependencies]\n"
        'dev = ["pytest==7.4.0"]\n',
        encoding="utf-8",
    )
    deps: list[dict] = []
    sbom_mod._collect_pyproject(tmp_path, deps)
    by_name = {d["name"]: d for d in deps}
    assert by_name["requests"] == {
        "ecosystem": "pypi", "name": "requests", "version": "2.31.0",
        "exact": True, "group": "main", "source": "pyproject.toml",
    }
    assert by_name["urllib3"]["version"] is None  # range 不猜
    assert by_name["pytest"]["group"] == "dev"
    assert len(deps) == 3


def test_collect_pyproject_poetry_skipped(tmp_path):
    """poetry 形态（[tool.poetry] 无 [project]）——诚实跳过零行。"""
    (tmp_path / "pyproject.toml").write_text(
        "[tool.poetry]\nname = \"app\"\n"
        "[tool.poetry.dependencies]\npython = \"^3.11\"\n",
        encoding="utf-8",
    )
    deps: list[dict] = []
    sbom_mod._collect_pyproject(tmp_path, deps)
    assert deps == []


# --------------------------------------------------------------- npm

@pytest.mark.parametrize("spec,expected", [
    ("^1.2.3", "1.2.3"),
    ("~1.2.3", "1.2.3"),
    (">=1.2.3", "1.2.3"),
    ("v1.2.3", "1.2.3"),
    ("1.2.3", "1.2.3"),
    ("^1.2.x", "1.2.x"),  # 近似面诚实保留（非完整 semver）
    ("* ", None),
    ("latest", None),
    ("", None),
    (">=1.2 <2.0", None),  # 复合 range 不猜
    ("git+https://example.com/foo.git", None),
    ("file:../local-pkg", None),
    ("https://example.com/foo.tgz", None),
    ("workspace:*", None),
])
def test_npm_range_version(spec, expected):
    assert sbom_mod._npm_range_version(spec) == expected


def test_collect_package_json_lock_v3_resolved(tmp_path):
    """lockfileVersion 2/3：exact 取 packages["node_modules/<name>"].version
    （resolved 面），不取 packages[""]（根清单 range 面 ^1.3.0）。"""
    (tmp_path / "package.json").write_text(json.dumps({
        "name": "app",
        "dependencies": {"left-pad": "^1.3.0"},
        "devDependencies": {"mocha": "*"},
    }), encoding="utf-8")
    (tmp_path / "package-lock.json").write_text(json.dumps({
        "name": "app", "version": "1.0.0", "lockfileVersion": 3,
        "packages": {
            "": {"name": "app", "version": "1.0.0",
                 "dependencies": {"left-pad": "^1.3.0"}},
            "node_modules/left-pad": {"version": "1.3.2", "resolved": "https://example.invalid/left-pad/-/left-pad-1.3.2.tgz"},
            "node_modules/@scope/util": {"version": "0.1.0"},
            "node_modules/mocha": {"version": "10.2.0"},
        },
    }), encoding="utf-8")
    deps: list[dict] = []
    sbom_mod._collect_package_json(tmp_path, deps)
    by_name = {d["name"]: d for d in deps}
    assert by_name["left-pad"]["version"] == "1.3.2"  # resolved 而非 ^1.3.0
    assert by_name["left-pad"]["exact"] is True
    assert by_name["left-pad"]["group"] == "main"
    assert by_name["mocha"]["version"] == "10.2.0"  # lock 供 dev 面 resolved
    assert by_name["mocha"]["group"] == "dev"
    assert "@scope/util" not in by_name  # package.json 未列——lock-only 不入 SBOM


def test_collect_package_json_lock_v1_fallback(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({
        "dependencies": {"left-pad": "^1.3.0"},
    }), encoding="utf-8")
    (tmp_path / "package-lock.json").write_text(json.dumps({
        "lockfileVersion": 1,
        "dependencies": {"left-pad": {"version": "1.3.0", "resolved": "https://example.invalid/x"}},
    }), encoding="utf-8")
    deps: list[dict] = []
    sbom_mod._collect_package_json(tmp_path, deps)
    assert deps[0]["version"] == "1.3.0"
    assert deps[0]["exact"] is True
    assert deps[0]["source"] == "package-lock.json"


def test_collect_package_json_no_lock_range_only(tmp_path):
    """无 lock：range 近似提取（^1.2.3→1.2.3），*/latest→None 不猜。"""
    (tmp_path / "package.json").write_text(json.dumps({
        "dependencies": {"left-pad": "^1.3.0", "anything": "*"},
    }), encoding="utf-8")
    deps: list[dict] = []
    sbom_mod._collect_package_json(tmp_path, deps)
    by_name = {d["name"]: d for d in deps}
    assert by_name["left-pad"]["version"] == "1.3.0"
    assert by_name["left-pad"]["exact"] is True  # 单前缀 range 剥离后近 exact
    assert by_name["anything"]["version"] is None
    assert by_name["anything"]["exact"] is False


# --------------------------------------------------------------- go.mod

def test_collect_go_mod(tmp_path):
    (tmp_path / "go.mod").write_text(
        "module example.com/app\n"
        "\n"
        "go 1.21\n"
        "\n"
        "require (\n"
        "\tgithub.com/pkg/errors v0.9.1 // indirect\n"
        "\tgithub.com/stretchr/testify v1.8.0\n"
        ")\n"
        "\n"
        "require github.com/google/uuid v1.3.0\n",
        encoding="utf-8",
    )
    deps: list[dict] = []
    sbom_mod._collect_go_mod(tmp_path, deps)
    by_name = {d["name"]: d for d in deps}
    assert set(by_name) == {
        "github.com/pkg/errors", "github.com/stretchr/testify", "github.com/google/uuid"
    }
    assert by_name["github.com/pkg/errors"]["version"] == "v0.9.1"  # "// indirect" 剥离
    assert by_name["github.com/google/uuid"]["version"] == "v1.3.0"
    assert all(d["exact"] is True for d in deps)


def test_collect_dependencies_sorted(tmp_path):
    """四清单合并排序 (ecosystem, name, version)——确定性。"""
    (tmp_path / "requirements.txt").write_text("zlib==1.0\nalpha==0.1\n", encoding="utf-8")
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"b-pkg": "1.0.0"}}), encoding="utf-8"
    )
    deps = sbom_mod.collect_dependencies(tmp_path)
    keys = [(d["ecosystem"], d["name"]) for d in deps]
    assert keys == [("npm", "b-pkg"), ("pypi", "alpha"), ("pypi", "zlib")]


# --------------------------------------------------------------- CycloneDX SBOM

def test_build_sbom_shape_and_determinism():
    deps = [
        sbom_mod._dep("pypi", "zlib", "1.0", True, "main", "requirements.txt"),
        sbom_mod._dep("npm", "b-pkg", None, False, "main", "package.json"),
        sbom_mod._dep("pypi", "alpha", "0.1", True, "main", "requirements.txt"),
    ]
    sbom = sbom_mod.build_sbom(deps, "demo")
    assert sbom["bomFormat"] == "CycloneDX"
    assert sbom["specVersion"] == "1.5"
    assert sbom["version"] == 1
    assert sbom["metadata"]["component"] == {"type": "application", "name": "demo"}
    assert "timestamp" not in json.dumps(sbom)  # 字节确定性：可选字段缺席
    assert "serialNumber" not in json.dumps(sbom)
    names = [c["name"] for c in sbom["components"]]
    assert names == ["b-pkg", "alpha", "zlib"]  # 输入已序（collect 排序面）
    alpha = sbom["components"][1]
    assert alpha["bom-ref"] == alpha["purl"] == "pkg:pypi/alpha@0.1"
    assert alpha["version"] == "0.1"
    loose = sbom["components"][0]
    assert "version" not in loose  # version=None 省略键
    assert loose["purl"] == "pkg:npm/b-pkg"
    again = sbom_mod.build_sbom(deps, "demo")
    assert json.dumps(sbom, sort_keys=False) == json.dumps(again, sort_keys=False)


def test_run_sbom_deterministic_bytes(tmp_path):
    (tmp_path / "requirements.txt").write_text("flask==2.3.3\n", encoding="utf-8")
    first = sbom_mod.run_sbom(tmp_path)
    raw1 = (tmp_path / ".vrp" / "sbom.json").read_bytes()
    sbom_mod.run_sbom(tmp_path)
    raw2 = (tmp_path / ".vrp" / "sbom.json").read_bytes()
    assert raw1 == raw2  # 同清单两跑字节全等（三红线：静态产物确定性）
    assert first["components"] == 1
    assert first["by_ecosystem"] == {"pypi": 1}
    assert first["unresolved"] == 0
    assert first["osv"] is None
    assert first["matches"] == []


# --------------------------------------------------------------- _ver_cmp 边界

@pytest.mark.parametrize("a,b", [
    ("1.10", "1.2"),          # 数字段数值比（非字典序）
    ("1.0.1", "1.0"),
    ("2.0", "2.0b1"),         # prerelease 词 rank < release
    ("1.0", "1.0.0a1"),
    ("1.0", "1.0.dev1"),      # dev < a < rc < release
    ("1.0rc2", "1.0rc1"),
    ("1.0.post1", "1.0"),     # post rank > release
    ("1.0-r2", "1.0-r1"),     # r/rev=post 语义
    ("v1.2.3", "1.2.2"),      # go 惯例 v 前缀剥离
])
def test_ver_cmp_greater(a, b):
    assert sbom_mod._ver_cmp(a, b) == 1
    assert sbom_mod._ver_cmp(b, a) == -1


@pytest.mark.parametrize("a,b", [
    ("1.0", "1.0.0"),         # 缺位补零
    ("v1.0", "1.0"),
    ("2.0", "2.0.0"),
])
def test_ver_cmp_equal(a, b):
    assert sbom_mod._ver_cmp(a, b) == 0
    assert sbom_mod._ver_cmp(b, a) == 0


# --------------------------------------------------------------- load_osv

def _advisory(aid: str = "GHSA-test-0001", eco: str = "PyPI",
              name: str = "flask") -> dict:
    return {
        "id": aid,
        "summary": "test advisory",
        "affected": [{
            "package": {"ecosystem": eco, "name": name},
            "ranges": [{"type": "ECOSYSTEM",
                        "events": [{"introduced": "0"}]}],
        }],
    }


def test_load_osv_single_file(tmp_path):
    f = tmp_path / "osv.json"
    f.write_text(json.dumps(_advisory()), encoding="utf-8")
    loaded = sbom_mod.load_osv(f)
    assert loaded["advisories"][0]["id"] == "GHSA-test-0001"
    assert loaded["bad_files"] == 0
    assert loaded["files_seen"] == 1


def test_load_osv_json_array(tmp_path):
    f = tmp_path / "batch.json"
    f.write_text(json.dumps([_advisory("A-1"), _advisory("A-2")]), encoding="utf-8")
    loaded = sbom_mod.load_osv(f)
    assert [a["id"] for a in loaded["advisories"]] == ["A-1", "A-2"]


def test_load_osv_directory(tmp_path):
    """osv.dev 导出解压目录形态：rglob 全文件，坏文件计数跳过不崩。"""
    d = tmp_path / "osv-export"
    (d / "nested").mkdir(parents=True)
    (d / "nested" / "GHSA-1.json").write_text(json.dumps(_advisory("GHSA-1")), encoding="utf-8")
    (d / "GHSA-2.json").write_text(json.dumps([_advisory("GHSA-2")]), encoding="utf-8")
    (d / "README.txt").write_text("not json at all", encoding="utf-8")
    (d / "no-id.json").write_text(json.dumps({"summary": "missing id"}), encoding="utf-8")
    loaded = sbom_mod.load_osv(d)
    ids = {a["id"] for a in loaded["advisories"]}
    assert ids == {"GHSA-1", "GHSA-2"}
    assert loaded["bad_files"] == 2  # 坏 JSON+缺 id
    assert loaded["files_seen"] == 4


# --------------------------------------------------------------- 匹配面

def test_match_range_boundaries():
    rng = {"type": "ECOSYSTEM",
           "events": [{"introduced": "1.0"}, {"fixed": "1.5"}]}
    assert sbom_mod._match_range("1.2", rng) == "introduced 1.0, fixed 1.5"
    assert sbom_mod._match_range("0.9", rng) is None  # < introduced
    assert sbom_mod._match_range("1.5", rng) is None  # v==fixed 不命中（开区间）
    rng_all = {"events": [{"introduced": "0"}]}
    assert sbom_mod._match_range("9.9", rng_all) == "all versions"
    rng_last = {"events": [{"introduced": "1.0"}, {"last_affected": "1.4"}]}
    assert sbom_mod._match_range("1.4", rng_last) == "introduced 1.0, last_affected 1.4"
    assert sbom_mod._match_range("1.4.1", rng_last) is None  # > last_affected


def test_match_range_multi_interval():
    """多 introduced 交替配对：任一区间命中即中。"""
    rng = {"events": [
        {"introduced": "1.0"}, {"fixed": "1.2"},
        {"introduced": "1.4"}, {"fixed": "1.6"},
    ]}
    assert sbom_mod._match_range("1.1", rng) == "introduced 1.0, fixed 1.2"
    assert sbom_mod._match_range("1.5", rng) == "introduced 1.4, fixed 1.6"
    assert sbom_mod._match_range("1.3", rng) is None  # 两区间之间


def test_match_affected_versions_list():
    affected = {"versions": ["1.2.3", "1.3.0"]}
    dep = sbom_mod._dep("pypi", "x", "1.3.0", True, "main", "requirements.txt")
    assert sbom_mod._match_affected(dep, affected) == "versions list"
    dep2 = sbom_mod._dep("pypi", "x", "1.4.0", True, "main", "requirements.txt")
    assert sbom_mod._match_affected(dep2, affected) is None


def test_match_dependencies_pypi_normalize_and_unresolved():
    """pypi PEP 503 归一对齐（advisory 名 Flask → flask）+range-only 诚实分账。"""
    deps = [
        sbom_mod._dep("pypi", "flask", "2.2.0", True, "main", "requirements.txt"),
        sbom_mod._dep("pypi", "flask", None, False, "main", "requirements.txt"),
        sbom_mod._dep("pypi", "django", "4.0", True, "main", "requirements.txt"),
    ]
    advisory = {
        "id": "GHSA-flask-1",
        "summary": "bad flask",
        "affected": [{
            "package": {"ecosystem": "PyPI", "name": "Flask"},
            "ranges": [{"type": "ECOSYSTEM",
                        "events": [{"introduced": "2.0"}, {"fixed": "2.3"}]}],
        }],
    }
    out = sbom_mod.match_dependencies(deps, [advisory])
    assert len(out["matches"]) == 1
    m = out["matches"][0]
    assert m["advisory"] == "GHSA-flask-1"
    assert m["purl"] == "pkg:pypi/flask@2.2.0"
    assert m["evidence"] == "introduced 2.0, fixed 2.3"
    assert out["version_unresolved"] == [{"advisory": "GHSA-flask-1",
                                          "purl": "pkg:pypi/flask"}]
    assert out["skipped_ecosystems"] == {}


def test_match_dependencies_skipped_ecosystems():
    """未映射生态（Alpine/Debian）计数不匹配；package 缺席同面。"""
    deps = [sbom_mod._dep("pypi", "flask", "2.2.0", True, "main", "requirements.txt")]
    advisories = [
        {"id": "ALP-1", "affected": [{
            "package": {"ecosystem": "Alpine:v3.16", "name": "flask"},
            "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}],
        }]},
        {"id": "MISS-1", "affected": [{"ranges": []}]},  # package 缺席 → (missing)
    ]
    out = sbom_mod.match_dependencies(deps, advisories)
    assert out["matches"] == []
    assert out["skipped_ecosystems"] == {"Alpine:v3.16": 1, "(missing)": 1}


def test_match_dependencies_git_ranges_skipped():
    deps = [sbom_mod._dep("golang", "github.com/x/y", "v1.0.0", True, "main", "go.mod")]
    advisory = {"id": "G-1", "affected": [{
        "package": {"ecosystem": "Go", "name": "github.com/x/y"},
        "ranges": [{"type": "GIT",
                    "events": [{"introduced": "0"}]}],
    }]}
    out = sbom_mod.match_dependencies(deps, [advisory])
    assert out["matches"] == []  # GIT ranges 不比 commit——离线面跳过


def test_match_dependencies_semver_range_go():
    """Go 生态 SEMVER range 命中（v 前缀剥离面）。"""
    deps = [sbom_mod._dep("golang", "github.com/x/y", "v1.1.0", True, "main", "go.mod")]
    advisory = {"id": "GO-1", "affected": [{
        "package": {"ecosystem": "Go", "name": "github.com/x/y"},
        "ranges": [{"type": "SEMVER",
                    "events": [{"introduced": "1.0.0"}, {"fixed": "1.2.0"}]}],
    }]}
    out = sbom_mod.match_dependencies(deps, [advisory])
    assert len(out["matches"]) == 1
    assert out["matches"][0]["evidence"] == "introduced 1.0.0, fixed 1.2.0"


# --------------------------------------------------------------- rc 与人读面

def test_sbom_rc():
    assert sbom_mod.sbom_rc({"matches": []}) == 0
    assert sbom_mod.sbom_rc({"matches": [{"advisory": "x"}]}) == 1
    assert sbom_mod.sbom_rc({}) == 0  # 纯 SBOM 生成（无 osv 键）恒 0


def test_render_text_ascii_and_sections(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "flask==2.2.0\nrequests>=2.0\n", encoding="utf-8"
    )
    osv_dir = tmp_path / "osv"
    osv_dir.mkdir()
    (osv_dir / "a.json").write_text(json.dumps(_advisory()), encoding="utf-8")
    # 第二 advisory 名中 requests——range-only 依赖有 advisory 对账不猜版本
    (osv_dir / "b.json").write_text(
        json.dumps(_advisory(aid="GHSA-req-1", name="requests")), encoding="utf-8"
    )
    result = sbom_mod.run_sbom(tmp_path, osv_path=osv_dir)
    text = sbom_mod.render_text(result)
    assert text.isascii()
    assert text.splitlines()[0] == f"vrp sbom - {tmp_path}"
    assert "(CycloneDX 1.5)" in text
    assert "components : 2 (pypi 2)" in text
    assert "unresolved : 1 range-only deps" in text
    assert "osv        :" in text and "2 advisories" in text
    assert "[GHSA-test-0001] pkg:pypi/flask@2.2.0  all versions" in text
    assert "version-unresolved advisories: 1" in text
    assert "no bundled database, no network" in text


def test_render_text_no_osv_hint():
    result = {
        "repo": "r", "sbom": ".vrp/sbom.json", "components": 0,
        "by_ecosystem": {}, "unresolved": 0, "osv": None,
        "matches": [], "version_unresolved": [],
    }
    text = sbom_mod.render_text(result)
    assert text.isascii()
    assert "osv        : not provided - SBOM generated only" in text
    assert "use --osv <file-or-dir> to match offline" in text
    assert "unresolved" not in text  # 零 unresolved 不出面


# --------------------------------------------------------------- CLI 接线

def _fixture_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text(
        "flask==2.2.0\nrequests[socks]>=2.0\n", encoding="utf-8"
    )
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "repo"\ndependencies = ["tomli==2.0.1"]\n',
        encoding="utf-8",
    )
    (repo / "package.json").write_text(
        json.dumps({"dependencies": {"left-pad": "^1.3.0"}}), encoding="utf-8"
    )
    (repo / "package-lock.json").write_text(json.dumps({
        "lockfileVersion": 3,
        "packages": {
            "": {"dependencies": {"left-pad": "^1.3.0"}},
            "node_modules/left-pad": {"version": "1.3.2"},
        },
    }), encoding="utf-8")
    (repo / "go.mod").write_text(
        "require github.com/pkg/errors v0.9.1\n", encoding="utf-8"
    )
    return repo


def test_cli_sbom_end_to_end(tmp_path, capsys):
    repo = _fixture_repo(tmp_path)
    assert cli.main(["sbom", str(repo)]) == 0
    face = capsys.readouterr().out
    assert face.startswith(f"vrp sbom - ")
    assert "components : 5 (golang 1, npm 1, pypi 3)" in face
    assert "unresolved : 1 range-only deps" in face
    assert "osv        : not provided - SBOM generated only" in face
    sbom_file = repo / ".vrp" / "sbom.json"
    assert sbom_file.is_file()
    sbom = json.loads(sbom_file.read_text(encoding="utf-8"))
    assert sbom["bomFormat"] == "CycloneDX" and sbom["specVersion"] == "1.5"
    purls = {c["purl"] for c in sbom["components"]}
    assert "pkg:npm/left-pad@1.3.2" in purls
    assert "pkg:pypi/flask@2.2.0" in purls
    assert "pkg:golang/github.com/pkg/errors@v0.9.1" in purls
    assert "pkg:pypi/requests" in purls  # range-only 也在列（清单语义）无 @


def test_cli_sbom_osv_match_rc(tmp_path, capsys):
    repo = _fixture_repo(tmp_path)
    osv_dir = tmp_path / "osv-export"
    osv_dir.mkdir()
    (osv_dir / "GHSA-flask.json").write_text(json.dumps(_advisory()), encoding="utf-8")
    assert cli.main(["sbom", str(repo), "--osv", str(osv_dir)]) == 1  # 命中 rc=1
    face = capsys.readouterr().out
    assert "matches    : 1 vulnerabilities affecting 1 dependencies" in face
    assert "[GHSA-test-0001] pkg:pypi/flask@2.2.0" in face


def test_cli_sbom_json_byte_pin(tmp_path, capsys):
    repo = _fixture_repo(tmp_path)
    assert cli.main(["sbom", str(repo), "--json"]) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert out == cli._dumps(payload) + "\n"  # 机读面字节钉（_dumps 同源）
    assert payload["components"] == 5
    assert payload["by_ecosystem"] == {"golang": 1, "npm": 1, "pypi": 3}
    assert payload["osv"] is None


def test_cli_sbom_not_a_directory(tmp_path):
    with pytest.raises(SystemExit, match="not a directory"):
        cli.main(["sbom", str(tmp_path / "nope")])
