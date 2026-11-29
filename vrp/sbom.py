"""H2（#255，构想v11）：SBOM+离线漏洞对账——供应链面（零 CBM/ETL/facts.db 依赖）。

三红线下的差异化：漏洞库不内置（联网拉取/分发数据库违反离线与零第三方），
用户自备 OSV JSON（osv.dev 导出解压目录/单文件/JSON 数组三形态）导入后
纯 stdlib 离线匹配。CycloneDX 1.5 JSON 生成（purl 坐标，osv-scanner 学形）；
匹配语义学 OSV schema（affected[].ranges 事件区间/versions 显式列表）。

清单提取（osv-scanner 同面）：requirements*.txt（PEP 508）/pyproject.toml
（PEP 621 [project]，tomllib=3.11 stdlib）/package.json（npm range 近似
提取）+package-lock.json（exact 覆盖）/go.mod（require 块）。

诚实边界（face/文档同步声明）：
- 版本比较器是简化语义比较（数字段数值比+prerelease 词表 rank+缺位补零
  对齐：1.0==1.0.0、2.0>2.0b1、1.0<1.0.post1），非完整 PEP 440/semver
  ——epoch（1!2.0）回退字典序，罕见形态可能偏差；
- manifest range（requirements >=/~=、npm 复合 range）无精确版本——
  component 照列（SBOM 清单语义），匹配面标 version_unresolved 不猜；
- OSV GIT ranges 跳过；未映射生态（Alpine:/Debian:/crates.io 等）计数
  skipped_ecosystems 不匹配；
- pypi 名归一（PEP 503：[-_.]+→-，小写）后比；npm/golang 原样。

确定性：SBOM 无 timestamp/serialNumber（CycloneDX 可选字段）——同清单
两次生成字节全等（三红线：静态产物确定性）；matches 排序 (advisory, name)。

rc 语义（secrets/gitleaks 同型）：--osv 匹配命中 rc=1（CI 可用）；
无 --osv（纯 SBOM 生成）恒 rc=0；version_unresolved 不影响 rc（中性诚实）。
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

# 内部生态键（OSV ecosystem 字段归一目标；purl 前缀同键——Go→golang 特映射）
PURL_PREFIX = {"pypi": "pypi", "npm": "npm", "golang": "golang"}
_OSV_ECOSYSTEMS = {"pypi": "pypi", "npm": "npm", "go": "golang"}

# prerelease/post 词表 rank（PEP 440 序：dev < a/b < rc < release < post）
_PRE_RANK = {
    "dev": 0, "a": 1, "alpha": 1, "b": 2, "beta": 2, "c": 3, "rc": 3,
    "pre": 3, "preview": 3, "post": 5, "r": 5, "rev": 5,
}
_RELEASE_RANK = 4  # 缺位词段（release 语义）


# --------------------------------------------------------------- 依赖模型与名归一


def normalize_pypi(name: str) -> str:
    """PEP 503 归一：[-_.]+ → -，小写（requests[_socks]==Requests 全归一同名）。"""
    out = []
    prev_sep = False
    for ch in name:
        if ch in "-_.":
            prev_sep = True
        else:
            if prev_sep and out:
                out.append("-")
            prev_sep = False
            out.append(ch.lower())
    return "".join(out)


def _dep(ecosystem: str, name: str, version: str | None, exact: bool,
         group: str, source: str) -> dict:
    if ecosystem == "pypi":
        name = normalize_pypi(name)
    return {
        "ecosystem": ecosystem,
        "name": name,
        "version": version,
        "exact": exact,
        "group": group,
        "source": source,
    }


def dep_purl(dep: dict) -> str:
    """purl 坐标（bom-ref 同值，osv-scanner 同法）；version=None 省略 @ 段。"""
    prefix = PURL_PREFIX[dep["ecosystem"]]
    if dep["version"] is None:
        return f"pkg:{prefix}/{dep['name']}"
    return f"pkg:{prefix}/{dep['name']}@{dep['version']}"


# --------------------------------------------------------------- 清单提取器


def _parse_requirement_line(line: str) -> dict | None:
    """PEP 508 单行解析（requirements.txt 与 pyproject dependencies 共用）：
    name==ver 精确；extras/环境标记剥离；range 形态 version=None（不猜）。"""
    line = line.split("#", 1)[0].strip()
    if not line or line.startswith(("-r", "-e", "-f", "--")):
        return None
    line = line.split(";", 1)[0].strip()  # 环境标记剥离
    if not line:
        return None
    # name[[extras]] 后接 ==/===/>=/~=/!=/</>/裸名
    i = 0
    while i < len(line) and (line[i].isalnum() or line[i] in "._-"):
        i += 1
    name = line[:i]
    if not name or not name[0].isalnum():
        return None
    rest = line[i:].lstrip()
    if rest.startswith("["):  # extras 剥离
        rest = rest.split("]", 1)[-1].lstrip()
    if rest.startswith("=="):
        version = rest[2:].strip()
        if version:
            return {"name": name, "version": version, "exact": True}
    return {"name": name, "version": None, "exact": False}


def _collect_requirements(repo: Path, out: list[dict]) -> None:
    for path in sorted(repo.glob("requirements*.txt")):
        group = "main" if path.name == "requirements.txt" else path.stem
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            parsed = _parse_requirement_line(raw)
            if parsed is None:
                continue
            out.append(_dep(
                "pypi", parsed["name"], parsed["version"], parsed["exact"],
                group, path.relative_to(repo).as_posix(),
            ))


def _collect_pyproject(repo: Path, out: list[dict]) -> None:
    path = repo / "pyproject.toml"
    if not path.is_file():
        return
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (tomllib.TOMLDecodeError, OSError):
        return
    project = data.get("project")
    if not isinstance(project, dict):
        return  # PEP 621 缺席（poetry/setup.cfg 形态）——诚实跳过
    deps = project.get("dependencies")
    source = "pyproject.toml"
    if isinstance(deps, list):
        for raw in deps:
            if not isinstance(raw, str):
                continue
            parsed = _parse_requirement_line(raw)
            if parsed is not None:
                out.append(_dep("pypi", parsed["name"], parsed["version"],
                                parsed["exact"], "main", source))
    optional = project.get("optional-dependencies")
    if isinstance(optional, dict):
        for group, items in sorted(optional.items()):
            if not isinstance(items, list):
                continue
            for raw in items:
                if not isinstance(raw, str):
                    continue
                parsed = _parse_requirement_line(raw)
                if parsed is not None:
                    out.append(_dep("pypi", parsed["name"], parsed["version"],
                                    parsed["exact"], group, source))


def _npm_range_version(spec: str) -> str | None:
    """npm range 近似提取：^1.2.3/~1.2.3/>=1.2.3/1.2.3 → 1.2.3（approx 由
    调用方标）；复合 range（含空格）/* /latest /git+/file:/URL → None。"""
    spec = spec.strip()
    if not spec or " " in spec or spec in ("*", "latest") or any(
        spec.startswith(p) for p in ("git+", "git://", "file:", "http:", "https:", "workspace:", "link:")
    ):
        return None
    while spec[:1] in ("^", "~", ">", "=", "v"):
        spec = spec[1:]
    parts = spec.split(".")
    if not parts[0].isdigit():
        return None
    return spec


def _collect_package_json(repo: Path, out: list[dict]) -> None:
    lock_path = repo / "package-lock.json"
    exact_versions: dict[str, str] = {}
    if lock_path.is_file():
        try:
            lock = json.loads(lock_path.read_text(encoding="utf-8", errors="replace"))
        except (json.JSONDecodeError, OSError):
            lock = None
        if isinstance(lock, dict):
            packages = lock.get("packages")
            if isinstance(packages, dict):
                # lockfileVersion 2/3：解析后精确版本在
                # packages["node_modules/<name>"].version；packages[""] 是根
                # 清单 range 面（^1.2.3 形态），不是 resolved 版本——不取。
                # 顶层条目优先于嵌套 node_modules 重复解析（a/b 同名异版时
                # 取顶层安装面）；scoped 名 "@scope/foo" 同法（rfind 段）。
                for key, entry in packages.items():
                    if not key or not isinstance(entry, dict):
                        continue
                    idx = key.rfind("node_modules/")
                    if idx < 0:
                        continue
                    name = key[idx + len("node_modules/"):]
                    version = entry.get("version")
                    if not name or not isinstance(version, str):
                        continue
                    if idx == 0 or name not in exact_versions:
                        exact_versions[name] = version
            else:
                top = lock.get("dependencies")  # lockfileVersion 1 形态
                if isinstance(top, dict):
                    for name, entry in top.items():
                        if isinstance(entry, dict) and isinstance(entry.get("version"), str):
                            exact_versions[name] = entry["version"]
    path = repo / "package.json"
    if not path.is_file():
        return
    try:
        manifest = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (json.JSONDecodeError, OSError):
        return
    if not isinstance(manifest, dict):
        return
    for section, group in (("dependencies", "main"), ("devDependencies", "dev")):
        entries = manifest.get(section)
        if not isinstance(entries, dict):
            continue
        for name, spec in entries.items():
            if not isinstance(name, str) or not isinstance(spec, str):
                continue
            if name in exact_versions:
                out.append(_dep("npm", name, exact_versions[name], True,
                                group, "package-lock.json"))
                continue
            version = _npm_range_version(spec)
            out.append(_dep("npm", name, version, version is not None,
                            group, "package.json"))


def _collect_go_mod(repo: Path, out: list[dict]) -> None:
    path = repo / "go.mod"
    if not path.is_file():
        return
    in_block = False
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        if in_block:
            if line == ")":
                in_block = False
                continue
            parts = line.split()
            if len(parts) >= 2:
                out.append(_dep("golang", parts[0], parts[1], True,
                                "main", "go.mod"))
            continue
        if line.startswith("require ("):
            in_block = True
            continue
        if line.startswith("require "):
            parts = line.split()
            if len(parts) >= 3:
                out.append(_dep("golang", parts[1], parts[2], True,
                                "main", "go.mod"))


def collect_dependencies(repo: Path) -> list[dict]:
    """四清单提取合并；排序 (ecosystem, name, version) 保确定性。"""
    deps: list[dict] = []
    _collect_requirements(repo, deps)
    _collect_pyproject(repo, deps)
    _collect_package_json(repo, deps)
    _collect_go_mod(repo, deps)
    deps.sort(key=lambda d: (d["ecosystem"], d["name"], d["version"] or ""))
    return deps


# --------------------------------------------------------------- CycloneDX SBOM


def build_sbom(deps: list[dict], repo_name: str) -> dict:
    """CycloneDX 1.5 JSON（无 timestamp/serialNumber——字节确定性红线）；
    components 就地排序 (ecosystem, name, version)——确定性不依赖调用方。"""
    ordered = sorted(
        deps, key=lambda d: (d["ecosystem"], d["name"], d["version"] or "")
    )
    components = []
    for dep in ordered:
        purl = dep_purl(dep)
        component: dict = {
            "type": "library",
            "bom-ref": purl,
            "name": dep["name"],
            "purl": purl,
        }
        if dep["version"] is not None:
            component["version"] = dep["version"]
        components.append(component)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {"component": {"type": "application", "name": repo_name}},
        "components": components,
    }


# --------------------------------------------------------------- 简化语义版本比较


def _ver_segments(version: str) -> list[str]:
    """版本串→数字/词段序列（分隔符只作边界，段首尾分隔符剥离——".dev1"
    情形词段是 ".dev" 会打空 _PRE_RANK 词表；前导 v 剥离——go 惯例）。"""
    v = version.strip()
    if len(v) > 1 and v[0] in ("v", "V") and v[1].isdigit():
        v = v[1:]
    segs: list[str] = []
    buf = ""
    cur_digit: bool | None = None
    for ch in v:
        d = ch.isdigit()
        if cur_digit is None or d == cur_digit:
            buf += ch
        else:
            segs.append(buf)
            buf = ch
        cur_digit = d
    if buf:
        segs.append(buf)
    out: list[str] = []
    for seg in segs:
        token = seg.strip("._-+")  # 词段剥离前导分隔符；"!" 保留（epoch 回退面）
        if token:
            out.append(token)
    return out


def _seg_rank(seg: str) -> int | None:
    """prerelease/post 词表 rank；空段=release 语义；非表词 None（字典序回退）。"""
    if seg == "":
        return _RELEASE_RANK
    return _PRE_RANK.get(seg.lower())


def _ver_cmp(a: str, b: str) -> int:
    """简化语义版本比较：-1/0/1。数字段数值比；1.0==1.0.0（缺位补零）；
    2.0>2.0b1 / 1.0>1.0.0a1（prerelease 词 rank<release）；1.0<1.0.post1
    （post rank>release）；非表词字典序回退（epoch "!" 段同面）。"""
    sa, sb = _ver_segments(a), _ver_segments(b)
    n = max(len(sa), len(sb))
    for i in range(n):
        xa = sa[i] if i < len(sa) else None
        xb = sb[i] if i < len(sb) else None
        if xa == xb:  # 含双方 None（同长度收尾）
            continue
        if xa is None:
            xa = "0" if (xb is not None and xb.isdigit()) else ""
        if xb is None:
            xb = "0" if xa.isdigit() else ""
        da, db = xa.isdigit(), xb.isdigit()
        if da and db:
            ia, ib = int(xa), int(xb)
            if ia != ib:
                return -1 if ia < ib else 1
            continue
        if not da and not db:
            ra, rb = _seg_rank(xa), _seg_rank(xb)
            if ra is not None and rb is not None:
                if ra != rb:
                    return -1 if ra < rb else 1
                continue
            if xa != xb:
                return -1 if xa < xb else 1
            continue
        # 数字段 vs 词段：prerelease 词（rank≤3）→ 数字侧大；post（rank≥5）→
        # 词侧大；非表词→数字侧大（semver 数字段优先惯例）
        word = xb if da else xa
        sign = 1 if da else -1
        rank = _seg_rank(word)
        if rank is None or rank <= _PRE_RANK["rc"]:
            return sign
        return -sign
    return 0


# --------------------------------------------------------------- OSV 导入


def load_osv(path: Path) -> dict:
    """用户自备 OSV JSON 导入：单文件（单记录或 JSON 数组）或目录（osv.dev
    导出解压形态——全部常规文件逐个尝试解析，坏文件计数跳过不崩）。"""
    path = Path(path)
    advisories: list[dict] = []
    bad_files = 0
    files: list[Path]
    if path.is_dir():
        files = sorted(p for p in path.rglob("*") if p.is_file())
    else:
        files = [path]
    for file in files:
        try:
            data = json.loads(file.read_text(encoding="utf-8", errors="replace"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            bad_files += 1
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                bad_files += 1
                continue
            if not isinstance(item.get("id"), str) or not item["id"]:
                bad_files += 1
                continue
            advisories.append(item)
    return {
        "path": str(path),
        "advisories": advisories,
        "bad_files": bad_files,
        "files_seen": len(files),
    }


def _osv_ecosystem(affected: dict) -> str | None:
    """OSV affected[].package.ecosystem → 内部键（未映射生态 None）。"""
    package = affected.get("package")
    if not isinstance(package, dict):
        return None
    eco = package.get("ecosystem")
    if not isinstance(eco, str):
        return None
    key = eco.split(":", 1)[0].strip().lower()  # "Alpine:v3.16" 后缀剥离
    return _OSV_ECOSYSTEMS.get(key)


def _match_range(version: str, rng: dict) -> str | None:
    """OSV range 事件区间判定：introduced（缺省 0）≤ v < fixed；
    last_affected：v ≤ last_affected；多 introduced 交替配对任一区间命中即中。
    返回证据文案（face 呈现），未命中 None。"""
    events = rng.get("events")
    if not isinstance(events, list) or not events:
        return None
    intervals: list[tuple[str, str | None, str | None]] = []
    intro, fixed, last = "0", None, None
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if isinstance(ev.get("introduced"), str):
            if fixed is not None or last is not None:
                intervals.append((intro, fixed, last))
            intro, fixed, last = ev["introduced"], None, None
        elif isinstance(ev.get("fixed"), str):
            fixed = ev["fixed"]
        elif isinstance(ev.get("last_affected"), str):
            last = ev["last_affected"]
    intervals.append((intro, fixed, last))
    for intro, fixed, last in intervals:
        if _ver_cmp(version, intro) < 0:
            continue
        if fixed is not None and _ver_cmp(version, fixed) >= 0:
            continue
        if last is not None and _ver_cmp(version, last) > 0:
            continue
        parts = []
        if intro != "0":
            parts.append(f"introduced {intro}")
        if fixed is not None:
            parts.append(f"fixed {fixed}")
        if last is not None:
            parts.append(f"last_affected {last}")
        return ", ".join(parts) if parts else "all versions"
    return None


def _match_affected(dep: dict, affected: dict) -> str | None:
    """单 affected 条目匹配：versions 显式列表（语义相等）或 ranges 区间。"""
    version = dep["version"]
    if version is None:
        return None
    versions = affected.get("versions")
    if isinstance(versions, list):
        for v in versions:
            if isinstance(v, str) and _ver_cmp(version, v) == 0:
                return "versions list"
    ranges = affected.get("ranges")
    if isinstance(ranges, list):
        for rng in ranges:
            if not isinstance(rng, dict):
                continue
            if rng.get("type") not in ("ECOSYSTEM", "SEMVER"):
                continue  # GIT ranges 跳过（供应链离线面不比 commit）
            evidence = _match_range(version, rng)
            if evidence is not None:
                return evidence
    return None


def match_dependencies(deps: list[dict], advisories: list[dict]) -> dict:
    """离线匹配编排：命中/版本不可判/跳过生态三面诚实分账。"""
    matches: list[dict] = []
    unresolved: list[dict] = []
    skipped_ecosystems: dict[str, int] = {}
    for advisory in advisories:
        affected_items = advisory.get("affected")
        if not isinstance(affected_items, list):
            continue
        for affected in affected_items:
            if not isinstance(affected, dict):
                continue
            eco = _osv_ecosystem(affected)
            if eco is None:
                raw = affected.get("package")
                if isinstance(raw, dict):
                    raw_eco = raw.get("ecosystem")
                else:
                    raw_eco = None  # package 缺席——str(None) 会成 "None" 键，禁面
                key = raw_eco if isinstance(raw_eco, str) and raw_eco else "(missing)"
                skipped_ecosystems[key] = skipped_ecosystems.get(key, 0) + 1
                continue
            package = affected.get("package") or {}
            adv_name = package.get("name") if isinstance(package, dict) else None
            if not isinstance(adv_name, str):
                continue
            if eco == "pypi":
                adv_name = normalize_pypi(adv_name)
            for dep in deps:
                if dep["ecosystem"] != eco or dep["name"] != adv_name:
                    continue
                evidence = _match_affected(dep, affected)
                if evidence is not None:
                    matches.append({
                        "advisory": advisory["id"],
                        "summary": advisory.get("summary"),
                        "purl": dep_purl(dep),
                        "ecosystem": eco,
                        "name": dep["name"],
                        "version": dep["version"],
                        "evidence": evidence,
                    })
                elif dep["version"] is None:
                    unresolved.append({
                        "advisory": advisory["id"],
                        "purl": dep_purl(dep),
                    })
    matches.sort(key=lambda m: (m["advisory"], m["name"], m["version"] or ""))
    unresolved.sort(key=lambda u: (u["advisory"], u["purl"]))
    return {
        "matches": matches,
        "version_unresolved": unresolved,
        "skipped_ecosystems": skipped_ecosystems,
    }


# --------------------------------------------------------------- 编排与面


def run_sbom(repo: Path, out: Path | None = None, osv_path: Path | None = None) -> dict:
    """编排：提取 → SBOM 工件落盘（.vrp gitignored 产物面惯例）→ OSV 离线匹配。"""
    repo = Path(repo)
    deps = collect_dependencies(repo)
    sbom = build_sbom(deps, repo.name)
    out_path = Path(out) if out else repo / ".vrp" / "sbom.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(sbom, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    by_ecosystem: dict[str, int] = {}
    for dep in deps:
        by_ecosystem[dep["ecosystem"]] = by_ecosystem.get(dep["ecosystem"], 0) + 1
    result: dict = {
        "repo": str(repo),
        "sbom": str(out_path),
        "components": len(deps),
        "by_ecosystem": dict(sorted(by_ecosystem.items())),
        "unresolved": sum(1 for d in deps if d["version"] is None),
        "osv": None,
        "matches": [],
        "version_unresolved": [],
    }
    if osv_path is not None:
        loaded = load_osv(osv_path)
        matched = match_dependencies(deps, loaded["advisories"])
        result["osv"] = {
            "path": loaded["path"],
            "advisories": len(loaded["advisories"]),
            "bad_files": loaded["bad_files"],
            "files_seen": loaded["files_seen"],
        }
        result["matches"] = matched["matches"]
        result["version_unresolved"] = matched["version_unresolved"]
        result["skipped_ecosystems"] = matched["skipped_ecosystems"]
    return result


def sbom_rc(result: dict) -> int:
    """命中 rc=1（secrets/gitleaks 同型，CI 可用）；纯 SBOM 生成恒 0。"""
    return 1 if result.get("matches") else 0


def render_text(result: dict) -> str:
    """人读面（ASCII 英文；语言裁决：CLI stdout 人读面统一英文）。"""
    lines = [f"vrp sbom - {result['repo']}"]
    lines.append(f"  sbom       : {result['sbom']} (CycloneDX 1.5)")
    eco = ", ".join(f"{k} {v}" for k, v in result["by_ecosystem"].items())
    lines.append(
        f"  components : {result['components']}"
        + (f" ({eco})" if eco else "")
    )
    if result["unresolved"]:
        lines.append(
            f"  unresolved : {result['unresolved']} range-only deps (no exact version)"
        )
    osv = result.get("osv")
    if osv is None:
        lines.append(
            "  osv        : not provided - SBOM generated only"
            " (use --osv <file-or-dir> to match offline)"
        )
    else:
        lines.append(
            f"  osv        : {osv['path']} - {osv['advisories']} advisories"
            + (f" ({osv['bad_files']} bad files skipped)" if osv["bad_files"] else "")
        )
        matches = result["matches"]
        affected_deps = {m["purl"] for m in matches}
        lines.append(
            f"  matches    : {len(matches)} vulnerabilities"
            f" affecting {len(affected_deps)} dependencies"
        )
        for m in matches:
            summary = f"  {m['summary']}" if m.get("summary") else ""
            lines.append(
                f"    [{m['advisory']}] {m['purl']}  {m['evidence']}{summary[:120]}"
            )
        if result["version_unresolved"]:
            lines.append(
                f"  version-unresolved advisories: {len(result['version_unresolved'])}"
                " (range-only dep, version cannot be judged)"
            )
        skipped = result.get("skipped_ecosystems") or {}
        if skipped:
            detail = ", ".join(f"{k} x{v}" for k, v in sorted(skipped.items()))
            lines.append(f"  skipped ecosystems: {detail}")
    lines.append(
        "  reading guide: offline match against user-supplied OSV data;"
        " no bundled database, no network."
    )
    return "\n".join(lines)
