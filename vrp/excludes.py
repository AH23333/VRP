"""S2 排除 glob（--exclude）：gitignore 语义子集，仓相对 posix 路径匹配。

触发证据（GMH 外部仓实战，2026-11-30）：docs/ 生成 HTML 占 findings 92%，
risk concentration 被 26% 级假热点污染——生成物不排除，信号面被淹没；
本模块让 `vrp s2 --exclude` 按用户声明裁掉指定文件面。

语义（gitignore 子集，无取反规则；输入=仓相对 posix 路径）：
- 无 "/"：按文件名在任意目录层匹配（*.html 命中所有层的 .html）。
- 有 "/"：锚定仓根相对路径（docs/*.html 仅命中 docs 直下）。
- "**"：零或多层目录——docs/** 命中 docs 下全部文件；**/*.html 等价 *.html；
  docs/**/*.html 命中 docs 下任意层 .html。
- "*" 单星不跨 "/"（锚定模式下只匹配段内）；"?" 单字符。
- 尾 "/" 目录形态（docs/）等价 docs/**（目录排除按全树理解）。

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
        原生兼容。逗号是 jscpd 的列表分隔符，模式含逗号属用户输入错误
        （glob 语法无逗号元字符），不设防。
        """
        if not self.patterns:
            return None
        return ",".join(p if "/" in p else "**/" + p for p in self.patterns)


def compile_excludes(patterns: list[str] | tuple[str, ...] | None) -> ExcludeFilter | None:
    """CLI 面入口：空列表/全空白模式 → None（调用方零过滤零开销零面变化）。"""
    if not patterns:
        return None
    filt = ExcludeFilter(patterns)
    return filt if filt.patterns else None


def _compile(pattern: str) -> re.Pattern[str]:
    """单模式 → 锚定/非锚定 regex（gitignore 子集翻译，见模块 docstring）。"""
    anchored = "/" in pattern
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
        # 连续星合并后按 gitignore 三形态分流
        j = i
        while j < n and pattern[j] == "*":
            j += 1
        if j - i >= 2:
            if j < n and pattern[j] == "/":
                # "**/"：零或多层目录（含零层）
                body.append("(?:[^/]+/)*")
                i = j + 1
            else:
                # 尾部/裸 "**"：余下全部（跨 "/"）
                body.append(".*")
                i = j
        else:
            body.append("[^/]*")
            i = j
    prefix = "^" if anchored else "^(?:.*/)?"
    return re.compile(prefix + "".join(body) + "$")
