#!/usr/bin/env python3
"""読取専用レビュー担当のBash許可リストhookと、frontmatterへの埋め込みを検証します。"""
import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load("read_only_bash_gate")
sync = load("sync_read_only_gate")

ALLOWED = (
    "git diff --stat main...HEAD", "git diff --cached", "git diff HEAD~1", "git diff \"HEAD^\"", "gh pr view 1 -c", "git log --oneline -n 5", "git log -p -- src/a.ts",
    "git show HEAD:README.md", "git status --porcelain", "git rev-parse --show-toplevel", "git merge-base main HEAD",
    "git ls-files -- \"*.ts\"", "git blame -L1,3 README.md", "git cat-file -p HEAD", "git branch", "git branch -a -v",
    "git branch --show-current", "git branch --list \"feat*\"", "git branch --contains abc123",
    "git log -- \"設計.md\"", "git diff --no-textconv", "git log --oneline --name-only", "git diff --name-status",
    # 検索: git grep / grep / rg / find(引用符付きpatternは許可、pipeは拒否のまま)
    "git grep -n \"foo\" -- src", "git grep -n -e foo --cached", "git grep -i -l foo -- \"*.ts\"", "git grep -c foo",
    "grep -rn \"foo\" src", "grep -rn foo src", "grep -rnE \"foo|bar\" src", "grep -rnE 'foo|bar' src",
    "grep -rn --include=\"*.ts\" foo .", "grep -rn --include \"*.ts\" foo .", "grep -rnw foo -A3 -B 2 -C2 src",
    "grep -m 5 -e foo f", "grep -e \"-foo\" f", "grep -rl --exclude-dir=node_modules foo .", "grep -5 foo f", "grep -- -foo f",
    "rg foo", "rg -n \"foo\" src", "rg -n -g \"*.ts\" foo", "rg --files -g \"*.md\"", "rg -e \"-x\" src",
    "rg -t ts foo", "rg --max-depth 2 foo", "rg --color never foo", "rg -nC3 foo", "rg -g \"!*.test.ts\" foo",
    "find . -name \"*.ts\"", "find src -type f -name \"*.ts\" -o -name \"*.tsx\"", "find . -maxdepth 2 -type d",
    "find . -size -1k", "find . -mtime -1 -type f", "find . -newer a -print", "find . -path \"./a/*\" -prune -o -print",
    # 引用符内のpattern文字: 単引用符は全て、二重引用符は$・`・\\以外
    "grep -rn 'a|b$' src", "grep -rn 'a\\.b\\(c\\)' src", "grep -rn \"a|b(c)^[x]*?{1}\" src", "rg 'fn\\s+\\w+\\(' src",
    # operand filter: patternは対象外(秘密らしい語・親ディレクトリ語を含んでも通る)、pathだけを検査する
    "grep -rn \"secret\" src", "grep -rn credential src", "grep -rn '.env' src", "rg \"password|secret\" src", "rg -e \"../x\" src",
    "git grep -n secret", "git grep -e \"/etc/passwd\" -- src", "grep -rn foo ./src", "grep -rn foo src/a.ts src/b.ts",
    "rg --files src", "rg --files -g \"*.ts\" .", "git grep -n foo HEAD~1 -- src", "find . -name \"*.env\"", "find . -regex \".*secret.*\"",
    # --以降はoption検査せず、patternとpath operandになる(path operandは検査される)
    "rg -- --pre=cat src", "grep -- -z f", "grep -rn -- -foo src", "git grep -n -- -foo -- src",
    "find src -mtime -1 -size -10k -maxdepth 3", "find . -newer package.json",
    "gh pr view 12 --json title --jq \".a|b\"", "gh pr diff 12", "gh pr list", "ls -la", "pwd",
)
# 変更・書込・実行・検証runner・シェル迂回の拒否ケース。unquoted globは、--output=...という名前のファイルがoptionとして展開される経路を断つため拒否する
DENIED = (
    "git push", "git commit -m x", "git checkout main", "git reset --hard", "git stash", "git fetch", "git config a b",
    "git remote add x y", "git add .", "git rebase main", "git branch -D x", "git branch newb", "git branch -m a b",
    "git branch --contains", "git -c core.fsmonitor=x status", "git -C /tmp status", "git --exec-path=/x status",
    "git diff --output=out.txt", "git log --output=out.txt", "git diff --ext-diff", "git diff --no-index a b",
    "git cat-file --textconv HEAD:a", "git cat-file --textc HEAD:a", "git cat-file --filt HEAD:a", "git diff --no-ind a b",
    "git diff --outp=out.txt", "git diff --ext-d", "git blame --textc a", "git log --exec=x",
    "gh pr merge 1", "gh pr checkout 1", "gh pr view 1 --web", "gh pr close 1", "gh pr comment 1 -b x",
    "gh api repos/o/r -X DELETE", "gh issue list",
    "git status; rm -rf x", "git status && git push", "git status || git push", "git diff | tee out", "git diff > out",
    "git log >> out", "git diff < in", "git status & git push", "git diff $(id)", "git diff `id`", "git diff \"$HOME\"",
    "git status\nrm x", "git diff *", "git diff ?", "git diff [a]", "git diff {a,b}", "git status (x)",
    "git diff 'unterminated", "git diff \\--output=x",
    "echo hi", "rm x", "touch x", "tee x", "sed -i s/a/b/ x", "sed s/a/b/ x", "cat .env", "python3 -c 1",
    "node a.js", "npm test", "pnpm lint", "pnpm typecheck", "npx tsc --noEmit", "yarn build", "make test",
    "pytest", "jest", "vitest run", "playwright test", "bash -c ls", "sh -c ls", "eval ls", "xargs ls", "find . -delete",
    "X=1 git status", "/usr/bin/git status", "./git status", "env git status", "command git status", "",
    "   ",
    # git grep: -O(pagerを実行)・省略形・束ねた短縮形・--no-index・--ext-grep・--textconv
    "git grep -Otrue foo", "git grep -nOtrue foo", "git grep -iO foo", "git grep --open-files-in-pager=true foo",
    "git grep --open-f=true foo", "git grep --op=x foo", "git grep --no-index foo", "git grep --no-ind foo",
    "git grep --ext-grep foo", "git grep --textconv foo", "git grep --textc foo",
    # grep(GNU/ugrep/BSDの差を吸収するため、許可list外のoptionは全て拒否): 実行・書込・設定読込・pager・解凍
    "grep --filter=x foo f", "grep --filt=x foo f", "grep --save-config foo", "grep --config=x foo", "grep --pager foo",
    "grep --view foo", "grep -Q foo", "grep -z foo f", "grep -Z foo f", "grep -P foo f", "grep -f pats f", "grep --file=p f",
    "grep -rn --color=always foo", "grep --exclude-from=x foo", "grep -rnX foo", "grep --colo foo", "grep --reg foo f",
    "grep -A -z foo", "grep --include -z foo", "grep -rn foo > x", "grep -rn *.ts",
    "grep -rn foo src | head", "grep -rn \"$HOME\" src", "grep -rn \"`id`\" src", "grep -rn \"a\\b\" src", "grep -rn a|b src",
    "grep -rn a\\|b src", "grep -rn (a) src", "grep -rn ^a src", "grep -rn $x src", "grep -rn 'a'\"$HOME\" src",
    # rg: --pre/--pre-glob/-z/--search-zip/--hostname-bin/--generate(実行・解凍)と、未許可optionの省略形
    "rg --pre=cat foo", "rg --pre cat foo", "rg --pr=x foo", "rg --pre-glob=x foo", "rg --pre-gl x foo", "rg -z foo", "rg -nz foo",
    "rg --search-zip foo", "rg --search-z foo", "rg --hostname-bin=x foo", "rg --hostname-b=x foo", "rg --generate=man",
    "rg --gener man", "rg -r X foo", "rg --replace X foo", "rg --ignore-file x foo", "rg --type-add x foo", "rg --debug foo",
    "rg --files-with-m foo", "rg --color -z foo", "rg --pre-glob foo", "rg --hostname-bin foo", "rg --search-zip --files", "grep --filter foo f",
    "grep --recursive=x foo", "rg --hidden=x foo",
    # find: 実行・削除・ファイル書込述語(単独・値の位置・数値風の紛れ込み)
    "find . -exec rm x +", "find . -exec 'rm' x", "find . -execdir ls x", "find . -ok ls x", "find . -okdir ls x", "find . -delete",
    "find . -fprint x", "find . -fprint0 x", "find . -fprintf x y", "find . -fls x", "find . -name x -delete", "find . -name -delete",
    "find . -files0-from x", "find . -regextype x", "find . -D x", "find . -newer -delete", "find . -printf x", "find . -ls",
    "find . -type f | xargs rm", "find . -name *.ts", "grep -rn x src; ls",
    # SEC-F1: 秘密・作業ツリー外のpath operand(引用符・大文字小文字・相対表記・--後の迂回を含む)
    "grep -n \"\" .env", "grep -n x ./.env", "grep -n x sub/../.env", "grep -n x .ENV", "grep -n x '.env'", "grep -n x \".Env.local\"",
    "grep -n x s'ec'ret", "grep -rn x secrets", "grep -rn x config/credentials.yml", "grep -n x id_rsa.pem", "grep -n x a.key",
    "grep -rn x .ssh", "grep -rn x .aws", "grep -rn x home/.AWS/config", "grep -rn x sub/proc/self/environ", "rg x a/proc/1", "grep -rn x .aws/credentials", "grep -rn x ~", "grep -rn x ~/.bashrc", "grep -rn x ..", "grep -rn x ../other",
    "grep -rn x a/../b", "grep -a x /proc/self/environ", "grep -rn x /etc", "grep -rn x /", "grep -rn x C:/Users", "grep -rn x D:\\x",
    "grep -rn x 'a\\..\\b'", "grep -rn x '\\\\server\\share'", "grep -rn x -- .env", "grep -rn -- x .env", "grep -rn -e x .env",
    "grep -rn -e x -- .env", "grep -rn x src .env", "grep -rn x --include=.env .", "grep -rn x --include \".env*\" .",
    "grep -rn x --exclude-dir=secrets .", "grep -rn x --include=\"../x\" .",
    "rg x .env", "rg x ./.env", "rg x sub/../.env", "rg x .ENV", "rg x ~", "rg x /etc", "rg x -- .env", "rg -e x .env", "rg --regexp x .env",
    "rg --files .env", "rg --files -- .ssh", "rg --type-list .env", "rg x -g .env", "rg x -g \"../x\" .", "rg x --glob=.env .", "rg x --iglob secrets .",
    "rg --hidden x .", "rg --no-ignore x .", "rg --no-ignore-vcs x .", "rg --no-ignore-parent x .", "rg --no-ignore-dot x .",
    "rg -u x .", "rg -uu x .", "rg -uuu x .", "rg -nu x .", "rg -unl x .", "rg --unrestricted x .", "rg -L x .", "rg --follow x .", "rg -nL x .",
    "git grep -n \"\" .env", "git grep -n x -- .env", "git grep -n x HEAD:.env", "git grep -e x -- ../x", "git grep -n x /etc",
    "git grep --untracked x", "git grep --untr x", "git grep --unt x", "git grep --no-exclude-standard x", "git grep --no-exclude x",
    "git grep --untracked --no-exclude-standard \"\"", "git grep --exclude-standard --untracked x", "git grep -f pats x", "git grep --output=x foo",
    "git grep x -- --output=y", "git grep -n x HEAD -- secrets", "git grep -c x ~",
    # grepの-R(symlink追従)とfindのsymlink追従
    "grep -R x .", "grep --dereference-recursive x .", "grep -nR x .", "find . -L", "find -L . -name x", "find -H . -name x",
    # find: path operand・-newer値・数値風の紛れ込み・--
    "find /", "find / -name x", "find ~ -name x", "find .. -name x", "find sub/../.env", "find .env", "find . .env", "find secrets -type f",
    "find . -newer /etc/passwd", "find . -newer ../x", "find . -newer .env", "find . -newer -delete", "find . -name x ../y",
    "find . -size -1xyz", "find . -size -1kk", "find . -mtime -1xyz", "find . -mtime -", "find . -1", "find . -1xyz",
    "find . -- -name x", "find -- .", "find . -name -x", "find . -type -f", "find . -size", "find . -newer",
    # 全角(curly)引用符、zsh globの^と#、ghの短縮flag群に含まれるw
    "git diff \u2018HEAD\u2019", "git log \u201cx\u201d", "git log \u201f", "git diff HEAD^", "git diff ^HEAD", "git log #x",
    "gh pr view 1 -w", "gh pr view 1 -cw", "gh pr view 1 -wc", "gh pr list -w", "gh pr diff 1 --web",
)


def run_gate(raw):
    return subprocess.run([sys.executable, "-I", "-B", str(ROOT / "tools/read_only_bash_gate.py")],
                          input=raw, capture_output=True, text=True)


def event(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


def embedded_command(path):
    """frontmatterのcommand block scalarを、YAMLパーサーなしで取り出します。"""
    front = path.read_text(encoding="utf-8").split("---", 2)[1]
    block = front.split("          command: |\n", 1)[1]
    lines = []
    for line in block.splitlines():
        if line and not line.startswith("            "):
            break
        lines.append(line[12:] if line else "")
    return "\n".join(lines) + "\n"


class GateDecisionTests(unittest.TestCase):
    def test_allowed_read_only_commands_pass(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(gate.check(command))
                result = run_gate(event(command))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_writes_redirects_chains_runners_and_bypass_forms_are_denied(self):
        for command in DENIED:
            with self.subTest(command=command):
                self.assertIsNotNone(gate.check(command))
                result = run_gate(event(command))
                self.assertEqual(result.returncode, 2)
                self.assertIn("実装担当へ返してください", result.stderr)

    def test_regex_metacharacters_by_quote_context(self):
        # patternに使う文字が、単引用符・二重引用符・引用符なしのどこで通るかを固定する
        single_ok = "|$\\()^[]*?{}.+;&<>#!~%"
        double_ok = "|()^[]*?{}.+;&<>#!~%"
        double_bad = "$`\\"
        unquoted_ok = ".+-_=%,:@/~!"
        unquoted_bad = ";&|<>(){}$`\\*?[]^#"
        for ch in single_ok:
            with self.subTest(context="single", char=ch):
                self.assertIsNone(gate.check("grep -rn 'a" + ch + "b' src"))
        for ch in double_ok:
            with self.subTest(context="double", char=ch):
                self.assertIsNone(gate.check("grep -rn \"a" + ch + "b\" src"))
        for ch in double_bad:
            with self.subTest(context="double-denied", char=ch):
                self.assertIsNotNone(gate.check("grep -rn \"a" + ch + "b\" src"))
        for ch in unquoted_ok:
            with self.subTest(context="unquoted", char=ch):
                self.assertIsNone(gate.check("grep -rn a" + ch + "b src"))
        for ch in unquoted_bad:
            with self.subTest(context="unquoted-denied", char=ch):
                self.assertIsNotNone(gate.check("grep -rn a" + ch + "b src"))
        for ch in "\n\r\u2018\u201c\u201f":
            for quote in ("'", '"'):
                with self.subTest(context="always-denied", char=repr(ch), quote=quote):
                    self.assertIsNotNone(gate.check("grep -rn " + quote + "a" + ch + "b" + quote + " src"))

    def test_malformed_input_fails_closed(self):
        for label, raw in (("not json", "not json"), ("empty", ""), ("array", "[]"), ("null", "null"),
                           ("no tool_input", json.dumps({"tool_name": "Bash"})),
                           ("no command", json.dumps({"tool_input": {}})),
                           ("non-string command", json.dumps({"tool_input": {"command": 5}})),
                           ("list command", json.dumps({"tool_input": {"command": ["git", "status"]}})),
                           ("null command", json.dumps({"tool_input": {"command": None}}))):
            with self.subTest(case=label):
                self.assertEqual(run_gate(raw).returncode, 2)


class EmbeddedHookTests(unittest.TestCase):
    def test_every_target_embeds_the_current_gate_in_both_profiles(self):
        self.assertEqual(sync.sync(ROOT, write=False), [])
        for profile in sync.PROFILES:
            for role in sync.ROLES:
                with self.subTest(profile=profile, role=role):
                    self.assertEqual(embedded_command(ROOT / profile / "agents" / f"{role}.md"), sync.hook_command())

    def test_profiles_are_identical_for_targets(self):
        for role in sync.ROLES:
            with self.subTest(role=role):
                self.assertEqual((ROOT / ".claude/agents" / f"{role}.md").read_bytes(),
                                 (ROOT / ".claude-company/agents" / f"{role}.md").read_bytes())

    def test_embedded_source_has_no_frontmatter_breaking_text(self):
        # 既存の構文(split("---")・単一引用符のshell quoting)を壊さないための制約
        body = sync.gate_source()
        self.assertNotIn("'", body)
        self.assertNotIn("---", body)
        for profile in sync.PROFILES:
            for role in sync.ROLES:
                with self.subTest(profile=profile, role=role):
                    text = (ROOT / profile / "agents" / f"{role}.md").read_text(encoding="utf-8")
                    self.assertTrue(text.startswith("---\nname: " + role + "\n"))
                    self.assertEqual(len(text.split("---", 2)), 3)
                    self.assertIn("\nskills:\n  - engineering-review-core\n", text.split("---", 2)[1])

    def test_yaml_parses_to_the_same_command_when_pyyaml_is_available(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML未導入のため、YAML構造の検証のみ未実行(文字列抽出での同一性は別テストで検証済み)")
        for profile in sync.PROFILES:
            for role in sync.ROLES:
                with self.subTest(profile=profile, role=role):
                    header = yaml.safe_load((ROOT / profile / "agents" / f"{role}.md").read_text(encoding="utf-8").split("---", 2)[1])
                    entry = header["hooks"]["PreToolUse"]
                    self.assertEqual(len(entry), 1)
                    self.assertEqual(entry[0]["matcher"], sync.MATCHER)
                    self.assertEqual(entry[0]["hooks"], [{"type": "command", "command": sync.hook_command()}])
                    self.assertEqual(header["disallowedTools"], "Edit, Write, NotebookEdit")

    @unittest.skipUnless(os.name == "posix" and shutil.which("sh"), "hookのshell実行はPOSIX shellが必要")
    def test_embedded_command_runs_through_sh_and_blocks_by_exit_code_2(self):
        command = sync.hook_command()
        for text, expected in (("git status", 0), ("git diff --stat", 0), ("git push", 2), ("npm test", 2), ("git diff > x", 2)):
            with self.subTest(command=text):
                result = subprocess.run(["sh", "-c", command], input=event(text), capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
        for raw in ("not json", ""):
            with self.subTest(raw=raw):
                self.assertEqual(subprocess.run(["sh", "-c", command], input=raw, capture_output=True, text=True).returncode, 2)

    @unittest.skipUnless(os.name == "posix" and shutil.which("sh"), "hookのshell実行はPOSIX shellが必要")
    def test_missing_python_fails_closed_instead_of_allowing(self):
        # python3が無い環境で127(非ブロック)になりBashが素通りするのを防ぐ
        with tempfile.TemporaryDirectory() as empty:
            result = subprocess.run([shutil.which("sh"), "-c", sync.hook_command()], input=event("git status"),
                                    capture_output=True, text=True, env={"PATH": empty})
            self.assertEqual(result.returncode, 2)


class ToolAllowlistTests(unittest.TestCase):
    """全toolを継承するとAgent/SendMessage/書込MCP等がhookを迂回するため、明示allowlistで固定する。"""

    def tools(self, profile, role):
        front = (ROOT / profile / "agents" / f"{role}.md").read_text(encoding="utf-8").split("---", 2)[1]
        line = next(line for line in front.splitlines() if line.startswith("tools: "))
        return [name.strip() for name in line[len("tools: "):].split(",")]

    def test_review_consultants_have_only_read_search_and_gated_bash(self):
        for profile in sync.PROFILES:
            for role in ("sec-arch", "data-platform", "nestjs-backend", "react-ui-flow", "reviewer"):
                with self.subTest(profile=profile, role=role):
                    self.assertEqual(self.tools(profile, role), ["Read", "Grep", "Glob", "Bash"])

    @staticmethod
    def launcher_constants():
        """launcherはimport時にfcntl等を実行するため、実行せずASTから定数だけ取り出す。"""
        tree = ast.parse((ROOT / "tools/start_md_review.py").read_text(encoding="utf-8"))
        found = {node.targets[0].id: ast.literal_eval(node.value) for node in tree.body
                 if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                 and node.targets[0].id in ("MD_TOOLS", "BACKLOG_READ")}
        assert set(found) == {"MD_TOOLS", "BACKLOG_READ"}, found
        return found

    def launcher_mcp_names(self):
        constants = self.launcher_constants()
        return (["mcp__md_review__" + name for name in constants["MD_TOOLS"]]
                + ["mcp__backlog__" + name for name in constants["BACKLOG_READ"]])

    def test_adviser_and_cr_add_only_the_fixed_git_and_backlog_read_mcp_tools(self):
        expected = ["Read", "Grep", "Glob", "Bash"] + self.launcher_mcp_names()
        for profile in sync.PROFILES:
            for role in ("adviser", "code-quality-reviewer"):
                with self.subTest(profile=profile, role=role):
                    self.assertEqual(self.tools(profile, role), expected)

    def test_no_target_role_exposes_delegation_write_or_command_tools(self):
        forbidden = ("Agent", "Task", "SendMessage", "Edit", "Write", "NotebookEdit", "PowerShell", "Monitor", "Artifact",
                     "EnterWorktree", "Skill", "WebFetch", "WebSearch")
        for profile in sync.PROFILES:
            for role in sync.ROLES:
                with self.subTest(profile=profile, role=role):
                    names = self.tools(profile, role)
                    self.assertFalse(set(names) & set(forbidden), names)
                    self.assertIn("Bash", names)
                    # MCP toolはlauncher由来の完全一致allowlistだけ。将来のget_*を黙って通さない
                    for name in names:
                        if name.startswith("mcp__"):
                            self.assertIn(name, self.launcher_mcp_names())

    def test_adviser_obtains_consultations_through_the_coordinator_handshake(self):
        for profile in sync.PROFILES:
            text = (ROOT / profile / "agents" / "adviser.md").read_text(encoding="utf-8")
            with self.subTest(profile=profile):
                self.assertIn("This role has no Agent tool: obtain every consultation through the coordinator.", text)
                self.assertIn("SPECIALIST_REQUEST", text)
                self.assertIn("Specialist Usage", text)
                self.assertNotIn("Use actual permitted Agent calls", text)
                self.assertNotIn("Read/Glob/Grep/Agent", text)


if __name__ == "__main__":
    unittest.main()
