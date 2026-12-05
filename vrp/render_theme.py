"""报告样式令牌层 v3（#340「LEDGER/KILN」暖调工程台账，从零构造）。

设计语言（完全替代 #337/#339 的 archify/paper/ember/paper334 四主题
——用户主诉求"从 0 构造报告样式，完全忽略当前样式"）：

- 概念：暖纸台账。象牙暖纸、赭墨正文、朱色 accent；层级靠规则线
  不靠卡片盒；书卷体标题（serif display）+ 等宽数据 + booktabs
  行 hairline 表格；圆角降阶（4/3px 锐利）、去阴影。
- 主题二张：ledger（明·日账：report/tour/session/fusion 默认）与
  kiln（暗·窑火：chain 壳四页）。同名令牌、同一结构、两环境一致。
- 字体三令牌：--font-display（书卷标题）/--font-body（正文 serif）
  /--font-mono（数据等宽）。工具面（chain 源码页/fusion 仪表）允许
  以字面 sans 栈覆写 body——令牌是系统默认，介质可覆写。
- 语义色 good/caution/bad 各带 -soft 底变体（行级语义 wash）；
  四级文字 txt/muted/faint 分层 + axline 强 hairline。

单一权威源：本模块令牌值即观感真值。render.py（_SHELL_STYLE）、
render_chain.py（_THEME_CSS）、render_fusion.py（theme_root_css）、
tour.py/session.py（theme_css_block）全从此取值，测试同源锁防漂移。

复现性：令牌值与序均静态定义，同 facts.db → 字节级同报告不受影响。
"""
from __future__ import annotations

# 令牌序（确定性 CSS 生成用）
TOKEN_ORDER: tuple[str, ...] = (
    "--bg", "--panel", "--card", "--border",
    "--txt", "--muted", "--faint",
    "--accent", "--accent-ink",
    "--code-fg", "--code-bg",
    "--chip-bg", "--chip-bd", "--chip-hover",
    "--tdb", "--hover",
    "--header", "--h3", "--axline", "--split",
    "--good", "--good-soft", "--caution", "--caution-soft",
    "--bad", "--bad-soft", "--shadow", "--bar-ink",
    "--font-display", "--font-body", "--font-mono",
)

THEMES: dict[str, dict[str, str]] = {
    # ledger（明·日账）：象牙暖纸 + 赭墨 + 朱 accent
    "ledger": {
        "--bg": "#f5efe3",
        "--panel": "#ece3d1",
        "--card": "#fdfaf1",
        "--border": "#d9cdb2",
        "--txt": "#251e12",
        "--muted": "#6f6350",
        "--faint": "#9c8f79",
        "--accent": "#b3401d",
        "--accent-ink": "#fdf6ec",
        "--code-fg": "#4a3b21",
        "--code-bg": "#ede3cd",
        "--chip-bg": "#f0e8d6",
        "--chip-bd": "#cfc1a4",
        "--chip-hover": "#e6dbc2",
        "--tdb": "#e0d6bf",
        "--hover": "#f0e8d5",
        "--header": "rgba(245,239,227,.94)",
        "--h3": "#8a3c14",
        "--axline": "#b6a988",
        "--split": "#e7dcc6",
        "--good": "#4d7c0f",
        "--good-soft": "#ecf3d8",
        "--caution": "#a16207",
        "--caution-soft": "#f7ecd2",
        "--bad": "#a51d2d",
        "--bad-soft": "#f9e5e0",
        "--shadow": "0 1px 2px rgb(64 50 28/.06)",
        "--bar-ink": "#fdf6ec",
        "--font-display": "Georgia,'Iowan Old Style','Palatino Linotype','Songti SC',SimSun,serif",
        "--font-body": "Georgia,'Iowan Old Style','Palatino Linotype','Songti SC',SimSun,serif",
        "--font-mono": "ui-monospace,'JetBrains Mono','Cascadia Mono',Consolas,monospace",
    },
    # kiln（暗·窑火）：深赭夜 + 暖象牙文字 + 烧橙 accent
    "kiln": {
        "--bg": "#1a1511",
        "--panel": "#231c15",
        "--card": "#2a2218",
        "--border": "#413729",
        "--txt": "#ece1cd",
        "--muted": "#ab9c85",
        "--faint": "#7d7160",
        "--accent": "#f08a4b",
        "--accent-ink": "#241205",
        "--code-fg": "#f0c896",
        "--code-bg": "#251d14",
        "--chip-bg": "#2d2418",
        "--chip-bd": "#4b3f2e",
        "--chip-hover": "#382c1e",
        "--tdb": "#352b1f",
        "--hover": "#2d2417",
        "--header": "rgba(26,21,17,.94)",
        "--h3": "#f2b184",
        "--axline": "#584b39",
        "--split": "#2d241a",
        "--good": "#a3c47c",
        "--good-soft": "#243019",
        "--caution": "#e0b34d",
        "--caution-soft": "#352a10",
        "--bad": "#ee8a80",
        "--bad-soft": "#3b1e1b",
        "--shadow": "0 1px 2px rgb(0 0 0/.4)",
        "--bar-ink": "#1a1208",
        "--font-display": "Georgia,'Iowan Old Style','Palatino Linotype','Songti SC',SimSun,serif",
        "--font-body": "Georgia,'Iowan Old Style','Palatino Linotype','Songti SC',SimSun,serif",
        "--font-mono": "ui-monospace,'JetBrains Mono','Cascadia Mono',Consolas,monospace",
    },
}

DEFAULT_THEME = "ledger"


def theme_root_css() -> str:
    """全主题 CSS 变量块（:root=默认主题 + [data-theme] 预设）。

    确定性：TOKEN_ORDER 静态序 → 同输出字节。
    """
    parts: list[str] = []
    for name, tokens in THEMES.items():
        body = ";".join(f"{k}:{tokens[k]}" for k in TOKEN_ORDER)
        sel = ":root" if name == DEFAULT_THEME else f'[data-theme="{name}"]'
        parts.append(f"{sel}{{{body}}}")
    return "".join(parts)


def theme_css_block(name: str, color_scheme: str = "light") -> str:
    """单主题 :root 令牌块（静态单主题页壳注入用；暗色主题传
    color_scheme="dark"，如 kiln chain 壳）。

    确定性：TOKEN_ORDER 静态序 → 同输出字节。
    """
    tokens = THEMES[name]
    body = ";".join(f"{k}:{tokens[k]}" for k in TOKEN_ORDER)
    return f":root{{color-scheme:{color_scheme};{body}}}"
