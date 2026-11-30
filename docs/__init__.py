"""U14：docs/ 源目录兼任 wheel 捆绑包——pyproject 以 package-dir 映射 "vrp.docs" -> "docs/".

装机后本文件出现在 site-packages/vrp/docs/__init__.py，`vrp docs` 命令据此定位
捆绑文档（vrp/docs_cmd.py 的 resolve_docs_root 优先 `from . import docs`）。
"""
