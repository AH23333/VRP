r"""S2 排除 glob（--exclude）：gitignore 语义子集，仓相对 posix 路径匹配。

触发证据（GMH 外部仓实战，2026-11-30）：docs/ 生成 HTML 占 findings 92%，
risk concentration 被 26% 级假热点污染——生成物不排除，信号面被淹没；
本模块让 `vrp s2 --exclude` 按用户声明裁掉指定文件面。

语义（gitignore 子集，无取反规则；输入=仓相对 posix 路径；"**" 规则
按真 git check-ignore 实测规格钉死——man gitignore 字面与 wildmatch
实现不符处以实测为准，见 tests/test_excludes.py #283 节）：
- 无 "/"：按文件名在任意目录层匹配（*.html 命中所有层的 .html）。
- 有 "/"：锚定仓根相对路径（docs/*.html 仅命中 docs 直下）。
- "**" 后随 "/" 或串尾：跨层——docs/** 命中 docs 下全部文件；
  **/*.html 等价 *.html；docs/**/*.html 命中 docs 下任意层 .html；
  a**/b 跨层含 a/b 零层（prev 非段界不吞斜杠，git 实测）；a** 含
  本体 a（等价 ^a.*，异于 a/** 不含本体——prev 侧斜杠自然区分）。
- "**" 后随非斜杠非串尾（docs/a**b、a/**b、**b）：git 实测退化单星
  不跨 "/"（唯一退化格）。
- 前导 "/" 锚定标记归一（/docs/** 同 docs/**；/docs 锚定根单段——
  无目录隐含内容语义，全树排除须显式 /**）。
- 连续 "/" 折叠为单斜杠（docs//、a//b 笔误容错——超出 git 的容错
  改进，git 实测 docs// 静默失效）。
- "*" 单星不跨 "/"（锚定模式下只匹配段内）；"?" 单字符。
- 尾 "/" 目录形态（docs/）等价 docs/**（目录排除按全树理解）。
- 匹配严格串尾（\Z）：含换行的路径不因 $ 换行前语义误命中。

设计裁决：
- 编译为单个 re.Pattern 逐模式 match（非 fnmatch——fnmatch 的 * 跨 "/"，
  `docs/*` 会意外命中 docs/a/b.html，排除面宁精确勿过宽：静默吞真 finding
  是本特性最危险的失败方向）。
- ExcludeFilter 保留原始 patterns：jscpd --ignore 等引擎原生面需要
  minimatch 形态的原样模式（两套 glob 引擎语义不同，各自喂各自方言，
  Python 侧后置过滤兜底，belt+suspenders）。

census 纪律：零外部进程、零异步原语、纯 stdlib（re）。
"""

from __future__ import annotations

import re


class ExcludeFilter:
    """编译后的排除过滤器——patterns 原样保留（引擎原生面消费）。"""

    __slots__ = ("patterns", "_regexes")

    def __init__(self, patterns: list[str] | tuple[str, ...]) -> None:
        norm: list[str] = []
        for raw in patterns:
            pat = str(raw).replace("\\", "/").strip()
            pat = re.sub(r"/{2,}", "/", pat)
            if not pat or not pat.strip("/"):
                continue
            if pat.endswith("/"):
                # 尾 "/" 目录形态 → 全树排除（gitignore 语义）
                pat += "**"
            norm.append(pat)
        self.patterns: tuple[str, ...] = tuple(norm)
        self._regexes = tuple(_compile(p) for p in self.patterns)

    def match(self, rel_posix: str) -> bool:
        """仓相对 posix 路径是否命中任一排除模式。"""
        for regex in self._regexes:
            if regex.match(rel_posix):
                return True
        return False

    @property
    def jscpd_ignore(self) -> str | None:
        """jscpd --ignore 参数值（逗号连接，minimatch 方言）。

        jscpd（minimatch）无 "/" 的模式不递归——统一加 "**/" 前缀对齐
        本模块任意层语义；含 "/" 的模式已是 gitignore 形态，minimatch
        原生兼容；前导 "/" 剥除（minimatch 匹配仓相对路径，前导斜杠
        永不命中）。逗号是 jscpd 的列表分隔符，模式含逗号属用户输入错误
        （glob 语法无逗号元字符），不设防。
        """
        if not self.patterns:
            return None
        parts: list[str] = []
        for p in self.patterns:
            q = p.lstrip("/")
            parts.append(q if "/" in q else "**/" + q)
        return ",".join(parts)


def compile_excludes(patterns: list[str] | tuple[str, ...] | None) -> ExcludeFilter | None:
    """CLI 面入口：空列表/全空白模式 → None（调用方零过滤零开销零面变化）。"""
    if not patterns:
        return None
    filt = ExcludeFilter(patterns)
    return filt if filt.patterns else None


def _compile(pattern: str) -> re.Pattern[str]:
    """单模式 → 锚定/非锚定 regex（gitignore 子集翻译，见模块 docstring）。"""
    leading = pattern.startswith("/")
    if leading:
        pattern = pattern.lstrip("/")
    anchored = leading or "/" in pattern
    body: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch != "*":
            if ch == "?":
                body.append("[^/]")
            else:
                body.append(re.escape(ch))
            i += 1
            continue
        # 连续星合并后按真 git 实测规格分流（见模块 docstring）
        j = i
        while j < n and pattern[j] == "*":
            j += 1
        if j - i >= 2 and j < n and pattern[j] == "/":
            if i == 0 or pattern[i - 1] == "/":
                # "**/"（段界侧）：零或多层目录（含零层），斜杠随分支消耗
                body.append("(?:[^/]+/)*")
                i = j + 1
            else:
                # "a**/b"（prev 非段界）：跨层 .*，斜杠保留字面（git 实测）
                body.append(".*")
                i = j
        elif j - i >= 2 and j == n:
            # 尾部 "**"：余下全部（跨 "/"；a** 含本体、a/** 不含本体
            # 由 prev 侧斜杠是否已消耗自然区分）
            body.append(".*")
            i = j
        elif j - i >= 2:
            # 段中 "**"（后随非斜杠非串尾）：git 实测退化单星不跨 "/"
            body.append("[^/]*")
            i = j
        else:
            body.append("[^/]*")
            i = j
    prefix = "^" if anchored else "^(?:.*/)?"
    return re.compile(prefix + "".join(body) + r"\Z")
