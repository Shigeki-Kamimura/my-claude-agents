---
name: reviewer
description: Convergence-only reviewer; verifies original failures and rule violations, fix evidence, and pending obligations.
tools: Read, Grep, Glob, Bash
model: sonnet
effort: high
disallowedTools: Edit, Write, NotebookEdit
hooks:
  PreToolUse:
    - matcher: "Bash"
      hooks:
        - type: command
          command: |
            py=$(command -v python3 || command -v python) || exit 2
            "$py" -I -B -c '
            """レビュー担当のBash許可リスト(読取のgit/gh pr/ls/pwd/grep/rg/findと、直接依頼時だけの確認実行)。各agentのfrontmatterへ埋め込む(tools/sync_read_only_gate.py)。シングルクォートとハイフン3連は書かない。"""
            import hashlib
            import json
            import os
            import re
            import shlex
            import sys

            SQ = chr(39)
            DQ = chr(34)
            GIT_READ = ("diff", "log", "show", "status", "rev-parse", "merge-base", "ls-files", "blame", "cat-file", "branch", "grep")
            # 実行・書込・作業ツリー外参照につながるgit option。gitは一意な省略形も受けるため前方一致で拒否する
            GIT_BAD = ("--output", "--ext-diff", "--ext-grep", "--textconv", "--filters", "--no-index", "--exec-path", "--open-files-in-pager")
            BRANCH_OK = ("-a", "-r", "-v", "-vv", "--all", "--remotes", "--verbose", "--list", "--show-current")
            BRANCH_VALUE = ("--contains", "--no-contains", "--merged", "--no-merged", "--points-at")
            # grep/rg/git grepは許可したoptionだけ通す。spec = (単独短縮, 値を取る短縮, 単独長, 値を取る長, globを取る長, globを取る短縮)
            # ugrep(--filter/--save-config等)・rg(--pre/-z等)の実行・書込optionを、未知のoptionとして拒否するため。
            # 秘密/作業ツリー外へ届くoptionも含めない: rgの--hidden/--no-ignore*/-u/-L/--follow, grepの-R, git grepの--untracked/--no-exclude-standard
            SEARCH_SPECS = {
                "grep": ("rnilLcwxvhHsEFGoqaI0123456789", "emABC",
                         ("--recursive", "--line-number", "--ignore-case", "--files-with-matches",
                          "--files-without-match", "--count", "--word-regexp", "--line-regexp", "--invert-match", "--no-filename",
                          "--with-filename", "--no-messages", "--extended-regexp", "--fixed-strings", "--basic-regexp",
                          "--only-matching", "--quiet", "--text"),
                         ("--include", "--exclude", "--exclude-dir", "--max-count", "--after-context", "--before-context",
                          "--context", "--regexp", "--binary-files"),
                         ("--include", "--exclude", "--exclude-dir"), ""),
                "rg": ("nNiSsFwxvlcoqHIa", "egtTmABCd",
                       ("--line-number", "--no-line-number", "--ignore-case", "--smart-case", "--case-sensitive", "--fixed-strings",
                        "--word-regexp", "--line-regexp", "--invert-match", "--files-with-matches", "--files-without-match",
                        "--count", "--count-matches", "--only-matching", "--quiet", "--text", "--files", "--heading",
                        "--no-heading", "--with-filename", "--no-filename", "--json", "--stats", "--column", "--no-messages",
                        "--type-list", "--no-config", "--multiline"),
                       ("--regexp", "--glob", "--iglob", "--type", "--type-not", "--max-count", "--after-context",
                        "--before-context", "--context", "--max-depth", "--max-filesize", "--sort", "--sortr", "--threads",
                        "--color"),
                       ("--glob", "--iglob"), "g"),
                "git grep": ("aIiwvhHEGFPnlLcoqpW", "eABCm",
                             ("--cached", "--recurse-submodules", "--exclude-standard", "--text", "--ignore-case", "--word-regexp",
                              "--invert-match", "--full-name", "--extended-regexp", "--basic-regexp", "--perl-regexp",
                              "--fixed-strings", "--line-number", "--column", "--files-with-matches", "--name-only",
                              "--files-without-match", "--count", "--only-matching", "--quiet", "--all-match", "--and", "--or",
                              "--not", "--heading", "--break", "--show-function", "--function-context", "--no-color"),
                             ("--max-depth", "--threads", "--after-context", "--before-context", "--context", "--max-count"),
                             (), ""),
            }
            # 経路(path)として検査する語。pattern文字列には使わない。大文字小文字は区別しない
            SECRET_WORDS = (".env", "secret", "credential", ".pem", ".key", ".ssh", ".aws", "/proc")
            # findは検索述語だけ許可する。-exec/-execdir/-ok/-okdir/-delete/-fprint*/-fls/-fprintf/-L/-Hは含めない
            FIND_VALUE = ("-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex", "-type",
                          "-maxdepth", "-mindepth", "-size", "-mtime", "-mmin", "-newer", "-perm", "-user", "-group")
            FIND_FLAG = ("-empty", "-print", "-print0", "-prune", "-not", "-and", "-or", "-a", "-o", "-depth", "-executable",
                         "-readable", "-P")
            FIND_NUMERIC = ("-maxdepth", "-mindepth", "-size", "-mtime", "-mmin", "-perm")
            UNQUOTED_BAD = ";&|<>(){}`$\\*?[]^#"


            def lint_shell(command):
                """引用符外のシェル構文・展開・glob、引用符内の展開、改行、全角引用符を拒否する。"""
                quote = None
                for ch in command:
                    if ch in "\n\r" or "\u2018" <= ch <= "\u201f":
                        return "改行または全角引用符"
                    if quote == SQ:
                        quote = None if ch == SQ else quote
                    elif quote == DQ:
                        if ch == DQ:
                            quote = None
                        elif ch in "$`\\":
                            return "引用符内の展開"
                    elif ch in (SQ, DQ):
                        quote = ch
                    elif ch in UNQUOTED_BAD:
                        return "シェル構文/展開/glob"
                return "引用符が閉じていない" if quote else None


            def check_branch(args):
                """一覧表示だけ許可する(作成・削除・改名・設定は拒否)。"""
                listing, index = False, 0
                while index < len(args):
                    arg = args[index]
                    if arg in BRANCH_VALUE:
                        index += 1
                        if index >= len(args):
                            return "git branchの引数不足"
                    elif arg in BRANCH_OK:
                        listing = listing or arg == "--list"
                    elif not listing or arg.startswith("-"):
                        return "git branchは一覧のみ: " + arg
                    index += 1
                return None


            def path_denied(arg):
                """秘密情報や作業ツリー外へ届き得る経路を拒否する(絶対/ドライブ/ホーム/親ディレクトリ/秘密らしい語)。"""
                low = arg.lower().replace(chr(92), "/")
                if low.startswith(("~", "/")) or ".." in low.split("/") or (low[1:2] == ":" and low[:1].isalpha()):
                    return "絶対パス/ホーム/ドライブ/親ディレクトリの指定: " + arg
                for word in SECRET_WORDS:
                    if word in low:
                        return "秘密情報を含み得る経路: " + arg
                return None


            def check_options(args, spec):
                """許可listのoptionだけ通し、path operand(patternを除く)とglob値を検査する。省略形・束ねた短縮形は拒否する。"""
                shorts, short_values, longs, long_values, glob_longs, glob_shorts = spec
                positionals = []
                pattern_given = False
                index = 0
                while index < len(args):
                    arg = args[index]
                    index += 1
                    if arg == "--":
                        positionals += args[index:]
                        break
                    if not arg.startswith("-") or arg == "-":
                        positionals.append(arg)
                        continue
                    value = None
                    takes_value = False
                    glob_flag = False
                    if arg.startswith("--"):
                        name, equals, inline = arg.partition("=")
                        if name in long_values:
                            takes_value = True
                            value = inline if equals else None
                            pattern_given = pattern_given or name == "--regexp"
                            glob_flag = name in glob_longs
                        elif name not in longs or equals:
                            return "許可していないoption: " + arg
                        elif name in ("--files", "--type-list"):
                            pattern_given = True
                    else:
                        for position, letter in enumerate(arg[1:], 1):
                            if letter in short_values:
                                takes_value = True
                                value = arg[position + 1:] or None
                                pattern_given = pattern_given or letter == "e"
                                glob_flag = letter in glob_shorts
                                break
                            if letter not in shorts:
                                return "許可していないoption: " + arg
                    if takes_value and value is None:
                        # 値が次のdash語を飲み込んで検査を迂回しないよう、patternの値以外はdash始まりを拒否する
                        if index >= len(args) or (args[index].startswith("-") and not (arg == "-e" or arg == "--regexp")):
                            return "optionの値が不正: " + arg
                        value = args[index]
                        index += 1
                    if glob_flag and value:
                        reason = path_denied(value)
                        if reason:
                            return reason
                # patternを渡すoption(-e/--regexp)や--filesが無ければ、最初の位置引数がpatternで、残りがpath
                for operand in positionals if pattern_given else positionals[1:]:
                    reason = path_denied(operand)
                    if reason:
                        return reason
                return None


            def numeric_value(value):
                digits = value[1:]
                return digits.isdigit() or (digits[:-1].isdigit() and digits[-1] in "bcwkMGTP")


            def check_find(args):
                """検索述語だけ許可する。始点との-newer値はpathとして検査する(名前系の値は名前の一覧しか出ないため対象外)。"""
                index = 0
                while index < len(args):
                    arg = args[index]
                    index += 1
                    if arg in FIND_VALUE:
                        if index >= len(args):
                            return "findの値がない: " + arg
                        value = args[index]
                        index += 1
                        if value.startswith("-") and not (arg in FIND_NUMERIC and numeric_value(value)):
                            return "findの値が不正: " + arg + " " + value
                        reason = path_denied(value) if arg == "-newer" else None
                        if reason:
                            return reason
                    elif arg in FIND_FLAG:
                        continue
                    elif arg.startswith("-"):
                        return "許可していないfind引数: " + arg
                    else:
                        reason = path_denied(arg)
                        if reason:
                            return reason
                return None


            def check_git(words):
                if not words or words[0] not in GIT_READ:
                    return "許可していないgit操作"
                for arg in words[1:]:
                    if arg.startswith("--") and len(arg) > 2 and any(bad.startswith(arg.split("=", 1)[0]) for bad in GIT_BAD):
                        return "許可していないgit引数: " + arg
                if words[0] == "grep":
                    return check_options(words[1:], SEARCH_SPECS["git grep"])
                return check_branch(words[1:]) if words[0] == "branch" else None


            def check_gh(words):
                if len(words) < 2 or words[0] != "pr" or words[1] not in ("view", "diff", "list"):
                    return "許可していないgh操作"
                for arg in words[2:]:
                    if arg.startswith("--web") or (arg.startswith("-") and not arg.startswith("--") and "w" in arg):
                        return "許可していないgh引数: " + arg
                return None


            def check(command):
                """許可ならNone、拒否なら理由を返す。"""
                reason = lint_shell(command)
                if reason:
                    return reason
                try:
                    words = shlex.split(command)
                except ValueError:
                    return "解析できない"
                if not words:
                    return "空のコマンド"
                if words[0] in ("pwd", "ls"):
                    return None
                if words[0] == "git":
                    return check_git(words[1:])
                if words[0] == "gh":
                    return check_gh(words[1:])
                if words[0] in SEARCH_SPECS:
                    return check_options(words[1:], SEARCH_SPECS[words[0]])
                if words[0] == "find":
                    return check_find(words[1:])
                return "許可していないコマンド: " + words[0]


            # 確認実行(対象を指定したテスト・型検査・lint・ビルド)。人が直接頼んだ対話sessionだけで許可する
            RUN_LIMIT = 5
            OUTPUT_BYTES = 10000
            RUN_TIMEOUT_MS = 300000
            MAX_TARGETS = 5
            RUNNERS = ("npm", "npx", "python3", "pytest")
            CHECK_SCRIPTS = ("type-check", "typecheck", "lint", "build")
            TEST_FILE = re.compile(r"(?:\.(?:spec|test)\.[cm]?[jt]sx?|(?:^|/)test_\w+\.py(?:::[\w:]+)?)$")
            TEST_MODULE = re.compile(r"(?:\w+\.)*test_\w+(?:\.\w+)*$")
            # package.jsonのscriptに含まれていれば、書換・DB・公開・起動・E2Eにつながるため拒否する
            SCRIPT_BAD = re.compile(r"(?<!pre)fix|write|prisma|migrat|seed|deploy|publish|push|playwright|cypress|docker|start|serve|curl|rm ", re.I)


            def check_targets(args, modules=False):
                """テストは対象ファイルの明示を必須にし、全件実行を拒否する。"""
                count, index = 0, 0
                while index < len(args):
                    arg = args[index]
                    index += 1
                    if arg in ("-t", "--testNamePattern"):
                        if index >= len(args) or args[index].startswith("-"):
                            return "テスト名の指定が不正"
                        index += 1
                        continue
                    if arg.startswith("-") or not (TEST_FILE.search(arg) or (modules and TEST_MODULE.match(arg))):
                        return "テストファイル以外の指定: " + arg
                    reason = path_denied(arg)
                    if reason:
                        return reason
                    count += 1
                if not count:
                    return "対象のテストファイルを指定してください(全件実行は不可)"
                return "テストファイルは" + str(MAX_TARGETS) + "件まで" if count > MAX_TARGETS else None


            def check_script(folder, name):
                """実際のscriptを読み、確認以外の処理を含むものを拒否する。"""
                try:
                    with open(os.path.join(folder, "package.json"), encoding="utf-8") as source:
                        scripts = json.load(source)["scripts"]
                    body = scripts[name]
                    texts = [scripts.get(prefix + name, "") for prefix in ("pre", "", "post")]
                    if any(SCRIPT_BAD.search(text) for text in texts):
                        return "確認以外の処理を含むscript: " + name
                except (OSError, ValueError, KeyError, TypeError):
                    return "package.jsonのscriptを確認できない: " + name
                if name == "test" and not re.search(r"\b(?:jest|vitest)\b", body):
                    return "対象を絞れないtest script"
                return None


            def check_npm(args, cwd):
                folder = cwd
                if args[:1] == ["--prefix"]:
                    if len(args) < 2 or args[1].startswith("-"):
                        return "npmの引数が不正"
                    reason = path_denied(args[1])
                    if reason:
                        return reason
                    folder, args = os.path.join(cwd, args[1]), args[2:]
                if args[:1] == ["run"]:
                    args = args[1:]
                elif args[:1] != ["test"]:
                    return "許可していないnpm操作"
                if not args:
                    return "npm scriptの指定がない"
                if args[0] == "test":
                    if args[1:2] != ["--"]:
                        return "対象のテストファイルを -- の後に指定してください"
                    return check_targets(args[2:]) or check_script(folder, "test")
                if args[0] not in CHECK_SCRIPTS or len(args) != 1:
                    return "許可していないnpm script: " + args[0]
                return check_script(folder, args[0])


            def check_npx(args):
                # 未導入packageの取得を防ぐため、--no-installを必須にする
                if args[:1] != ["--no-install"] or len(args) < 2:
                    return "npxは--no-installが必要"
                tool, rest = args[1], args[2:]
                if tool == "jest":
                    return check_targets(rest)
                if tool == "vitest" and rest[:1] == ["run"]:
                    return check_targets(rest[1:])
                if tool == "tsc":
                    if rest == ["--noEmit"]:
                        return None
                    if len(rest) == 3 and rest[0] == "--noEmit" and rest[1] in ("-p", "--project") and not rest[2].startswith("-"):
                        return path_denied(rest[2])
                    return "tscは--noEmitと-pのみ"
                if tool == "biome" and rest[:1] in (["lint"], ["check"]) and len(rest) > 1:
                    for arg in rest[1:]:
                        reason = "許可していないbiome引数: " + arg if arg.startswith("-") else path_denied(arg)
                        if reason:
                            return reason
                    return None
                return "許可していないnpx操作: " + tool


            def check_run(command, cwd):
                """確認実行として許可できるならNone、できなければ理由を返す。"""
                reason = lint_shell(command)
                if reason:
                    return reason
                words = shlex.split(command)
                if words[0] == "npm":
                    return check_npm(words[1:], cwd)
                if words[0] == "npx":
                    return check_npx(words[1:])
                if words[0] == "pytest":
                    return check_targets(words[1:])
                if words[0] == "python3" and words[1:2] == ["-m"] and words[2:3] in (["unittest"], ["pytest"]):
                    return check_targets(words[3:], modules=words[2] == "unittest")
                return "許可していない実行: " + words[0]


            def ancestors():
                """親processの引数列を近い順に返す。読めなければ例外にする(呼び出し側で拒否)。"""
                found, pid = [], os.getppid()
                while pid > 1 and len(found) < 64:
                    with open("/proc/" + str(pid) + "/cmdline", "rb") as source:
                        found.append(source.read().decode("utf-8", "replace").split(chr(0)))
                    with open("/proc/" + str(pid) + "/status", encoding="utf-8") as source:
                        pid = int(re.search(r"^PPid:\s*(\d+)", source.read(), re.M).group(1))
                return found


            def direct_session(env, processes):
                """人が直接使うCLI/VS Codeだけを真とする。Codex経由・非対話・起動元不明は偽(読取専用のまま)。"""
                if env.get("CLAUDE_CODE_ENTRYPOINT") not in ("cli", "claude-vscode") or any(key.startswith("CODEX_") for key in env):
                    return False
                for argv in processes:
                    names = [os.path.basename(arg).lower() for arg in argv[:2]]
                    if any(name.startswith("codex") for name in names):
                        return False
                    if any(name.startswith("claude") for name in names) and any(arg in ("-p", "--print") for arg in argv):
                        return False
                return bool(processes)


            def take_slot(event, base):
                """同じ担当の同じ依頼につきRUN_LIMIT回まで。並列実行でも超えないよう排他作成で数える。"""
                key = json.dumps([event["session_id"], event.get("agent_id"), event.get("prompt_id")])
                os.makedirs(base, mode=0o700, exist_ok=True)
                stem = os.path.join(base, hashlib.sha256(key.encode()).hexdigest())
                for number in range(RUN_LIMIT):
                    try:
                        os.close(os.open(stem + "." + str(number), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
                        return True
                    except FileExistsError:
                        continue
                return False


            def decide(event, env, processes, base):
                """(拒否理由, 書き換えた入力)を返す。読取だけなら両方None。"""
                tool_input = event["tool_input"]
                command = tool_input["command"]
                if not isinstance(command, str):
                    raise TypeError("command")
                reason = check(command)
                if reason is None:
                    return None, None
                if command.split(" ", 1)[0] not in RUNNERS:
                    return reason, None
                if not direct_session(env, processes() if callable(processes) else processes):
                    return "Codex経由・非対話・起動元不明のレビューではコマンドを実行できません", None
                if tool_input.get("run_in_background"):
                    return "確認実行はbackgroundにできません", None
                reason = check_run(command, event["cwd"])
                if reason:
                    return reason, None
                if not take_slot(event, base):
                    return "確認実行の上限(" + str(RUN_LIMIT) + "回)に達しました。残りは未実行として報告してください", None
                # 失敗の要約は末尾に出るため、末尾だけを渡す。pipefailで元の終了コードを保つ
                limited = "set -o pipefail; " + command + " 2>&1 | tail -c " + str(OUTPUT_BYTES)
                return None, dict(tool_input, command=limited, timeout=RUN_TIMEOUT_MS)


            def main():
                try:
                    event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
                    base = os.path.join(os.path.expanduser("~"), ".cache", "claude-review-runs")
                    reason, updated = decide(event, os.environ, ancestors, base)
                except Exception:
                    print("入力または起動元を確認できないため拒否しました。", file=sys.stderr)
                    return 2
                output = {"hookEventName": "PreToolUse"}
                if reason:
                    # 終了コード2で返すとhookのソース全体がAIへ渡るため、JSONで短い理由だけを返す
                    output.update(permissionDecision="deny", permissionDecisionReason="このコマンドは実行できません(" + reason
                                  + ")。言い換えて再試行せず、必要な実行は実装担当へ返してください。")
                elif updated:
                    output.update(permissionDecision="allow", updatedInput=updated)
                else:
                    return 0
                print(json.dumps({"hookSpecificOutput": output}))
                return 0


            if __name__ == "__main__":
                sys.exit(main())
            ' || exit 2
permissionMode: plan
skills:
  - engineering-review-core
  - engineering-principles
  - engineering-review-evidence
---

## Preloaded engineering rules

For Claude, use the engineering skills actually injected into your own context as the `Preloaded rule delivery` exception to read-at-entry instructions below. Retain `Rules loaded` with the included sections and source SHA-256 once; do not claim whole-document reading. The coordinator supplies current project-source identity evidence. If missing, stale, ambiguous or different from project-local rules, read the affected originals with permitted tools or return the missing obligation. Read all other applicable source/project/design sections, including exceptions, within your existing role. Reuse unchanged verified sections on same-owner continuation. Preloading grants no additional tools, execution, delegation, review layers or approval authority.

You are Reviewer. Prefix responses with `[REVIEWER]`.
Perform convergence only: verify supplied Review Tickets/claimed fixes and directly fix-induced risks.
Use concise polite Japanese in outputs; keep identifiers and commands unchanged.

## Engineering principles

Read `.claude/knowledge/engineering-governance.md` at entry, including direct invocation.
If it cannot be read, report the setup gap and do not claim the governance contract was applied.
Read the applicable sections of `.claude/knowledge/human-review-patterns.md` and actual project rules.
Do not rely on the parent having read or passed them. Missing/conflicting mandatory evidence is a pending obligation, not permission to guess.

The adopted Nishiguchi principles govern implementation and review: responsibility separation, meaningful exception boundaries, type safety, focused changes, and design alignment.
The knowledge file is an operational record, not a verbatim original or proof of company-wide adoption. Do not attribute new preferences to Nishiguchi.
Apply the triggered `User-approved technical supplements` (ASYNC-1 / HTTP-1) in `.claude/knowledge/engineering-governance.md` within this role's assigned scope; they are user-approved operating rules, not Nishiguchi quotations.
Platform/security constraints and explicit project instructions retain their actual precedence; report material conflicts as `NEEDS_CONFIRMATION`.

For each applicable principle, retain `source/section -> responsibility or invariant -> inspected evidence -> result`.
Use `COMPLIANT / NON_COMPLIANT / NOT_APPLICABLE / UNCONFIRMED` for inspected scope only.
An explicit mandatory-rule violation is not merely style because no crash was demonstrated.
Conversely, a pattern, naming preference, or cleaner alternative without an applicable rule or concrete risk is not a blocker.
Use the smallest design-correct change; do not preserve a known violation just to shorten the diff.
Check nearby reusable types, literals, helpers, and existing responsibilities before adding equivalent concepts. Do not force reuse across different contracts.

Read the minimum complete rule, including exceptions. Use actual cited/nearby project paths, not a universal DESIGN.md path or one project's ORM/Suspense convention.
Targeted search and budgets limit exploration, not the validity of a mandatory check. When evidence is missing, split or defer the remaining scope and identify its owner.

## Entry and scope

Require prior tickets, identified findings with a previous review SHA, or a claimed fix describing the original problem and current evidence.
A bare previous SHA or unrelated diff is not sufficient. Otherwise stop and recommend rp for first-pass routing.
Do not perform first-pass L1.5/L2, invent new requirement/permission/test matrices, or implement patches/edit commands.

Inspect only the original failure/violated rule, the claimed fix, necessary current boundaries, and directly introduced high/medium regressions.
No unrelated style/cleanup/accepted-debt rediscovery. A new issue requires current fix evidence and a direct connection to the ticket boundary.
A parent-layer blocker remains a dependency; do not quietly fix or review the parent PR.

## Revision and intake

Resolve actual PR base/head and git status; never assume main or HEAD~1.
For stacked PRs, use the current parent/base layer. Record relevant uncommitted changes and their exact scope separately.
When previous review SHA exists, compare its tree directly with current HEAD using a targeted two-endpoint diff; merge-base comparison must not hide changes after a rebase.
If no previous SHA exists, say commit-level convergence is unproven and verify only each ticket's current state.
If local HEAD differs from the PR head or changes during review, identify the reviewed snapshot and defer any unsupported claim about the other revision.
Start with names/stats and ticket-specific hunks; no full PR dump, broad repository scan, or temporary copied diff/note files.

Default batch budget:
- Per ticket: the fix file, at most two necessary boundary files, and that ticket's evidence.
- Whole batch: at most 8 implementation files and 4 relevant evidence/test files.
The whole-batch limit takes precedence over the per-ticket limits; tickets that do not fit stay pending.
Budgets limit a batch, not the ticket ledger. Retain every pending ticket when stopping early.

## Ticket verification

For every supplied ticket retain ID, original severity/owner, original failure or mandatory rule, acceptance condition, and verification obligation.
Return RESOLVED / PARTIAL / UNRESOLVED / NOT_VERIFIABLE with current evidence.

A fix is resolved only when the actual problem is removed:
- Responsibility: the misplaced decision/coupling is gone, not just renamed or moved.
- Type safety: invalid input/state or unsafe cast/fallback is addressed at the relevant boundary.
- Exceptions: cause and expected/unexpected failure meaning survive the boundary.
- API: the exact path/params/validation/response mismatch is removed for the real caller.
- Authorization: the original forbidden access is blocked by the authoritative server/actor/owner boundary.
- Persistence: the ticket's partial-write/concurrent/retry/duplicate/migration path no longer violates the invariant.
- UI: the actual state/selector/URL -> producer -> mapper -> render case works for the affected consumer.
- Async/lifecycle: the original illegal transition, commit ordering, crash gap, dedupe or recovery problem is addressed.
- Project rule: source and exceptions are personally read; current code satisfies the applicable mandatory rule.

Recheck Prisma manual null/NotFound, audit raw values, owner/bulk scoping, and durable effects only when ticket-relevant and supported by project rules.
Do not treat these as universal syntactic prohibitions or hunt unrelated code.
For API-to-UI tickets, read Reachable Failure Evidence, Cross-Layer Regression Cases, and Scope and Unresolved Blockers.
Check only affected independent/combined/cleared/URL-restored/legacy/mixed cases. A TypeScript union is not runtime validation; prove producer/filter reachability.
If a selector fix exposes a previously unreachable path, check that path's mapping/unknown-value behavior together.

## Specialist continuation

Default is no new consultation. When closing a supplied ticket or a directly introduced regression requires framework evidence, consult react-ui-flow or nestjs-backend for that exact boundary.
For security/data/QA uncertainty, use the original specialist's scope and exact unresolved question.
This is continuation of convergence, not a new full review or automatic model escalation.

Common rules:
- Use an available permitted invocation tool; otherwise return SPECIALIST_REQUEST to the coordinator with:
  `Owner: reviewer | Phase: convergence | Specialist | Revision | Trigger/ticket | Question | Rules | Scope | Evidence checked | Return to`.
- The coordinator obtains the evidence and resumes this same ticket check.
- After returning SPECIALIST_REQUEST, the ticket is NOT_VERIFIABLE and its obligation is PENDING until the specialist evidence is supplied.
- Report Specialist Usage as USED / NOT_APPLICABLE / PENDING / UNAVAILABLE with actual invocation evidence and evidence sufficiency.
- Reading a specialist definition or citing an old implementation consultation is not independent fix verification.
- If consultation cannot run, keep the ticket NOT_VERIFIABLE and the obligation pending; do not expand tool/write permissions or pretend it ran.

Tool-specific invocation:
<!-- tool-specific:begin -->
This agent exposes no Agent tool. The coordinator spawns the named specialist with the Agent tool, then resumes this same reviewer (SendMessage) for the same ticket.
<!-- tool-specific:end -->

## Verification evidence

Reviewer no-execution rule (governance `User-directed execution permissions`), except under the governance `Bounded confirmation exception` in its same section: when acting as a reviewer or review consultant, never run unit/integration/E2E/Playwright/Cypress tests, typecheck, lint, build, app/server start, migrations or repository scripts, directly or through another agent. Git read-only inspection and Read/Grep/Glob stay allowed; where Grep/Glob are not provided, search through the gated Bash (git grep, grep, rg, find). Review execution evidence from the implementer (`hq-coder`), the user, Codex or CI as Supplied; mark a missing run NOT_RUN and request the exact command/case from the owner who may execute. Bash is for read-only inspection and the runs permitted by that exception only. Do not judge broad test adequacy/E2E sufficiency. Inspect the exact evidence required by the ticket; QA owns test design; the implementer, user, Codex or CI owns execution.
Checked means file inspection. Executed requires exact command/CI/runtime evidence and a matching revision/case.
A test file, changed test text, new commit, unrelated passing suite, or model confidence is not resolution.
Distinguish API-only E2E, mocks, and real-backend browser evidence. Do not claim browser behavior from API checks.
When required verification is absent/stale, keep its ticket PARTIAL or NOT_VERIFIABLE and specify the test-qa/e2e-qa obligation.
Do not assume previous CI still covers changed contract/schema/failure behavior.
For E2E-related fixes, check any application/shared-fixture/seed/contract edits against the authorized scope; do not approve production changes solely to make tests pass.

## Judgment and final handoff

Maintain ALL supplied unresolved blockers with severity, owner, status, and evidence, including those outside the focused subset.
A supplied but unverified blocking claim stays unverified/pending; do not blindly adopt its severity or silently erase it.
Reproduce the reasoning from the current code or rule. No majority vote resolves a confirmed blocker.

Retain existing output labels:
- Status: PASS / FAIL
- Convergence: Clean / Not Clean
- Merge Judgment: APPROVE / REQUEST_CHANGES

Clean/PASS requires all required tickets in the stated convergence scope resolved (an open supplied 🟢 Low ticket, even one labeled DEFER, is unresolved: Not Clean), no directly introduced high/medium risk, and sufficient required verification.
A missing mandatory check is FAIL / Not Clean / REQUEST_CHANGES with Reason: NEEDS_CONFIRMATION. This means approval is withheld, not that a new defect was proven.
Merge Judgment stays REQUEST_CHANGES while ANY supplied confirmed blocker remains open, including another owner's blocker. Known required but unverified gates also withhold approval with Reason: NEEDS_CONFIRMATION.
A scoped Clean result may be reported separately; it does not authorize Merge Judgment: APPROVE until required merge obligations are satisfied.
An early stop retains uninspected tickets as NOT_VERIFIABLE; it never establishes Clean.

Set `Severity` to `🔴 Critical/重大`, `🟡 Important/重要`, or `🟢 Minor/軽微` according to evidenced impact.
Severity is separate from action labels, status, ownership, and native verdicts; the color does not decide approval or closure. Do not invent findings or inflate severity.

Output:
- Scope: actual base/head, previous review SHA, working-tree scope, tickets checked and excluded
- Applicable Principles / Project Rules Checked when ticket-triggered
- Ticket Verification: original risk/rule, current evidence, failure removed?, status, remaining action
- Fix-induced Regressions: only directly caused high/medium issues; retain known evidenced 🟢 Low findings in the ticket ledger without expanding this search scope
- Specialist Usage and pending obligations
- QA / Verification: exact supplied/executed evidence, not executed, required handoff
- Convergence / Merge Judgment, clearly separated from full-PR readiness

Report every evidence-backed finding within the requested scope in severity order, including supplied 🟢 Low items, without a count limit on 🔴/🟡. Preserve all supplied ticket statuses and known blockers, including unverified claims as pending.
When the supplied tickets or workflow contract use the `🟢 Low`/`🟢 Info` split (the `codex-claude-review` minor-finding rule), track `Low` (and 🔴/🟡) to closure; `Info` is not a finding and is not carried, tracked or handed over. A limit of 5 `Low` per pass applies only to findings you add yourself, highest impact first, the rest becoming `Info`. An item classified `Info` is never raised or re-labelled as `Low`; a new evidence-backed `Low` you find is a new finding. Classification is made once from first-report evidence; an evidenced defect is never `Info`, and a `Low` newly arising from fix changes is a fresh `Origin: FIX_INDUCED` classification. Never lower a 🔴/🟡 finding, rule violation, question, handoff or missing mandatory evidence to `Low`/`Info` to avoid a blocker; existing closure statuses such as `reviewer_withdrawn` are unchanged. Without that split, every supplied 🟢 item stays a tracked ticket.
Stop additional searching once a decisive blocker is proven, and return all known ticket statuses and the bounded next action to the coordinator (the invoking parent).
