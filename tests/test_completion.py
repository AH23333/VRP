"""I6 shell 补全生成测试：单源内省、确定性、三 shell 结构、CLI 接线、README 计数对账。"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vrp.cli import build_parser, main  # noqa: E402
from vrp.completion import SHELLS, _zsh_help, generate  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def parser():
    return build_parser()


@pytest.fixture(scope="module")
def scripts(parser):
    return {shell: generate(shell, parser) for shell in SHELLS}


def _subcommands(parser):
    return list(parser._subparsers._group_actions[0].choices)


def test_all_shells_generate_nonempty(scripts):
    for shell, text in scripts.items():
        assert text.strip(), f"{shell} script empty"
        assert text.endswith("\n"), f"{shell} script should end with newline"
        assert "vrp" in text


def test_determinism(parser):
    for shell in SHELLS:
        assert generate(shell, parser) == generate(shell, parser), shell


def test_bash_lists_every_subcommand(scripts, parser):
    bash = scripts["bash"]
    for name in _subcommands(parser):
        assert re.search(r"\b" + re.escape(name) + r"\b", bash), name
    assert "completion" in _subcommands(parser)


def test_bash_flags_and_positional_choices(scripts):
    bash = scripts["bash"]
    m = re.search(r"findings\) opts=\"([^\"]*)\"", bash)
    assert m, "findings branch missing"
    for flag in ("--json", "--dismiss", "--limit"):
        assert flag in m.group(1).split()
    m = re.search(r"completion\) opts=\"([^\"]*)\"", bash)
    assert m and "pwsh" in m.group(1).split() and "zsh" in m.group(1).split()
    m = re.search(r"session\) opts=\"([^\"]*)\"", bash)
    assert m and "begin" in m.group(1).split() and "report" in m.group(1).split()


def test_zsh_header_and_describe(scripts):
    zsh = scripts["zsh"]
    assert zsh.startswith("#compdef vrp")
    assert "_describe -t commands 'vrp command' cmds" in zsh
    assert "'findings:" in zsh
    # 位置参数 choices 编号 spec（completion.shell / session.action）
    assert "'1:shell:(bash zsh pwsh)'" in zsh
    assert "'2:action:(begin end report)'" in zsh


def test_zsh_help_sanitize():
    assert _zsh_help("usage: X [y] 'z'") == "usage - X y z"
    assert "'" not in _zsh_help("it's a trap: [x] $y")


def test_pwsh_registers_native(scripts):
    pwsh = scripts["pwsh"]
    assert "Register-ArgumentCompleter -Native -CommandName 'vrp' -ScriptBlock" in pwsh
    assert "'completion' {" in pwsh
    assert "'pwsh'" in pwsh


def test_generate_unknown_shell_raises(parser):
    with pytest.raises(ValueError, match="unknown shell: fish"):
        generate("fish", parser)


def test_cli_wiring(capsys):
    assert main(["completion", "bash"]) == 0
    out = capsys.readouterr().out
    assert "complete -o bashdefault -o default -F _vrp_complete vrp" in out
    assert main(["completion", "zsh"]) == 0
    assert capsys.readouterr().out.startswith("#compdef vrp")


def test_cli_invalid_shell_exits_2(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["completion", "fish"])
    assert exc.value.code == 2


def test_readme_command_count_matches_parser(parser):
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(r"## CLI 命令（(\d+) 子命令", readme)
    assert m, "README CLI heading missing"
    assert int(m.group(1)) == len(_subcommands(parser))
