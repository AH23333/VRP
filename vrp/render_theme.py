"""报告链公共主题令牌层（V-2，构想v9 §10；#337 扩展自 v3.3.4）。

单一权威源：archify 预设的 21 个设计令牌抽取自 render_chain chain/ 页
CSS（#020617 底/#1e293b 边/#22d3ee accent/ui-monospace 标题/胶囊圆角）。
chain 页 CSS 本身即参考实现（历史硬编码色不回改——127 处，重构风险大于
收益）；fusion（render_fusion）三主题与后续报告链主题化均从本模块取值，
测试锁"archify 令牌值 == chain 页实际用色"作同源验证。

#337 扩展（v3.3.4 视觉系统学习）：
- 令牌 21→29：+--faint（四级文字）+语义色 soft 变体
  （--good/--good-soft/--caution/--caution-soft/--bad/--bad-soft，v3.3.4
  "softened semantic fills"）+--shadow（极轻双层阴影）。三主题旧 21 值
  **不变**（同源锁兼容）；新 8 值按各主题色系推导。
- 新增主题 paper334：archify v3.3.4 reader.css light 纸面观感（纸灰
  #f4f5f7 底/白卡片/蓝 #2457d6 accent/语义色带 soft）——render.py 页壳
  （report.html + module/symbol 页）的默认观感；theme_css_block() 供
  静态单主题页注入。
- v3.3.4 设计哲学（reader.css 开篇）："Clear cards on a quiet page. The
  conclusion leads; structure carries the explanation; colour only
  means something."

复现性：令牌值与序均静态定义，同 facts.db → 字节级同报告不受影响。
"""
from __future__ import annotations

# 令牌序（确定性 CSS 生成用）；#337 追加 8 令牌于尾（旧序不变）
TOKEN_ORDER: tuple[str, ...] = (
    "--bg", "--panel", "--card", "--border", "--txt", "--muted",
    "--accent", "--accent-ink", "--code-fg", "--code-bg",
    "--chip-bg", "--chip-bd", "--chip-hover",
    "--tdb", "--hover", "--header", "--h3", "--axline", "--split",
    "--h1font", "--bar-ink",
    # #337（v3.3.4）：四级文字 + 语义色 soft 变体 + 阴影
    "--faint", "--good", "--good-soft",
    "--caution", "--caution-soft", "--bad", "--bad-soft", "--shadow",
)

THEMES: dict[str, dict[str, str]] = {
    # archify（默认）：与 chain/ 细节层视觉一致——总览/细节跨层体验统一
    "archify": {
        "--bg": "#020617",
        "--panel": "#0f172a",
        "--card": "#0b1226",
        "--border": "#1e293b",
        "--txt": "#e2e8f0",
        "--muted": "#94a3b8",
        "--accent": "#22d3ee",
        "--accent-ink": "#04121f",
        "--code-fg": "#7dd3fc",
        "--code-bg": "#0c1a2e",
        "--chip-bg": "#0c2233",
        "--chip-bd": "#164e63",
        "--chip-hover": "#083344",
        "--tdb": "#111c2e",
        "--hover": "#0e1730",
        "--header": "rgba(2,6,23,.92)",
        "--h3": "#7dd3fc",
        "--axline": "#334155",
        "--split": "#141d31",
        "--h1font": "ui-monospace,'JetBrains Mono',Consolas,monospace",
        "--bar-ink": "#020617",
        # #337 追加（暗色系推导：语义色亮调+soft 深底）
        "--faint": "#64748b",
        "--good": "#34d399",
        "--good-soft": "#052e26",
        "--caution": "#fbbf24",
        "--caution-soft": "#2a2111",
        "--bad": "#f87171",
        "--bad-soft": "#2b1216",
        "--shadow": "0 1px 2px rgb(0 0 0/.35)",
    },
    # 纸面：浅色（打印/明环境）
    "paper": {
        "--bg": "#f8fafc",
        "--panel": "#f1f5f9",
        "--card": "#ffffff",
        "--border": "#e2e8f0",
        "--txt": "#0f172a",
        "--muted": "#64748b",
        "--accent": "#0891b2",
        "--accent-ink": "#ffffff",
        "--code-fg": "#0e7490",
        "--code-bg": "#e0f2fe",
        "--chip-bg": "#ecfeff",
        "--chip-bd": "#a5f3fc",
        "--chip-hover": "#cffafe",
        "--tdb": "#e9eef5",
        "--hover": "#f1f5f9",
        "--header": "rgba(248,250,252,.94)",
        "--h3": "#0369a1",
        "--axline": "#cbd5e1",
        "--split": "#e9eef5",
        "--h1font": "system-ui,-apple-system,'Segoe UI',sans-serif",
        "--bar-ink": "#ffffff",
        # #337 追加
        "--faint": "#94a3b8",
        "--good": "#059669",
        "--good-soft": "#d1fae5",
        "--caution": "#d97706",
        "--caution-soft": "#fef3c7",
        "--bad": "#dc2626",
        "--bad-soft": "#fee2e2",
        "--shadow": "0 1px 2px rgb(16 24 40/.04),0 1px 3px rgb(16 24 40/.03)",
    },
    # ember：琥珀暗色（archify warn 色系）
    "ember": {
        "--bg": "#0f0b08",
        "--panel": "#1a1410",
        "--card": "#16110c",
        "--border": "#33291f",
        "--txt": "#e7e5e4",
        "--muted": "#a8a29e",
        "--accent": "#fb923c",
        "--accent-ink": "#1c0f05",
        "--code-fg": "#fdba74",
        "--code-bg": "#241a10",
        "--chip-bg": "#2a1d10",
        "--chip-bd": "#5a3a1a",
        "--chip-hover": "#3a2814",
        "--tdb": "#241c14",
        "--hover": "#241a12",
        "--header": "rgba(15,11,8,.92)",
        "--h3": "#fdba74",
        "--axline": "#44403c",
        "--split": "#241c14",
        "--h1font": "ui-monospace,'JetBrains Mono',Consolas,monospace",
        "--bar-ink": "#020617",
        # #337 追加
        "--faint": "#78716c",
        "--good": "#4ade80",
        "--good-soft": "#0d2b1c",
        "--caution": "#fbbf24",
        "--caution-soft": "#2e2412",
        "--bad": "#f87171",
        "--bad-soft": "#331a17",
        "--shadow": "0 1px 2px rgb(0 0 0/.35)",
    },
    # paper334（#337）：archify v3.3.4 reader.css light 纸面——render.py 页壳默认观感
    "paper334": {
        "--bg": "#f4f5f7",
        "--panel": "#ffffff",
        "--card": "#ffffff",
        "--border": "#e5e7eb",
        "--txt": "#111318",
        "--muted": "#6a707c",
        "--accent": "#2457d6",
        "--accent-ink": "#1b46b4",
        "--code-fg": "#111318",
        "--code-bg": "#f6f7f9",
        "--chip-bg": "#f6f7f9",
        "--chip-bd": "#d3d7dd",
        "--chip-hover": "#eef0f3",
        "--tdb": "#f8f9fa",
        "--hover": "#f6f7f9",
        "--header": "rgba(244,245,247,.94)",
        "--h3": "#111318",
        "--axline": "#e5e7eb",
        "--split": "#f6f7f9",
        "--h1font": "-apple-system,BlinkMacSystemFont,'PingFang SC','Segoe UI',Roboto,sans-serif",
        "--bar-ink": "#ffffff",
        # v3.3.4 light 语义色（good/caution/bad + soft）与四级文字
        "--faint": "#9aa0aa",
        "--good": "#13834b",
        "--good-soft": "#e8f5ee",
        "--caution": "#b26a00",
        "--caution-soft": "#fdf3e2",
        "--bad": "#c4321f",
        "--bad-soft": "#fcebe8",
        "--shadow": "0 1px 2px rgb(16 24 40/.04),0 1px 3px rgb(16 24 40/.03)",
    },
}

DEFAULT_THEME = "archify"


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
    """单主题 :root 令牌块（#337：静态单主题页壳注入用，如 paper334；
    #339 color_scheme 参数：暗色主题注入传 "dark"，如 archify chain 壳）。

    确定性：TOKEN_ORDER 静态序 → 同输出字节。
    """
    tokens = THEMES[name]
    body = ";".join(f"{k}:{tokens[k]}" for k in TOKEN_ORDER)
    return f":root{{color-scheme:{color_scheme};{body}}}"
