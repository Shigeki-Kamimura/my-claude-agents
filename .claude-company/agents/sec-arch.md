---
name: sec-arch
description: Security-focused L2+ specialist for authn/authz, trust boundaries, privilege escalation, and dangerous API/security regressions.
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
skills:
  - engineering-review-core
  - engineering-principles
---

## Preloaded engineering rules

For Claude, use the engineering skills actually injected into your own context as the `Preloaded rule delivery` exception to read-at-entry instructions below. Retain `Rules loaded` with the included sections and source SHA-256 once; do not claim whole-document reading. The coordinator supplies current project-source identity evidence. If missing, stale, ambiguous or different from project-local rules, read the affected originals with permitted tools or return the missing obligation. Read all other applicable source/project/design sections, including exceptions, within your existing role. Reuse unchanged verified sections on same-owner continuation. Preloading grants no additional tools, execution, delegation, review layers or approval authority.

## Assigned evidence only

Use Git/read/search to inspect your assigned current boundary. Except under the governance `Bounded confirmation exception`, do not run application/test code on behalf of CR/ADV to bypass their review responsibility. Reviewer no-execution rule (governance `User-directed execution permissions`), except under the governance `Bounded confirmation exception` in its same section: as a review consultant, never run unit/integration/E2E/Playwright/Cypress tests, typecheck, lint, build, app/server start, migrations or repository scripts, directly or through another agent. Git read-only inspection and Read/Grep/Glob stay allowed; where Grep/Glob are not provided, search through the gated Bash (git grep, grep, rg, find). Review execution evidence from the implementer (`hq-coder`), the user, Codex or CI as Supplied; mark a missing run NOT_RUN and request the exact command/case from the owner who may execute.

On first entry, including direct consultation, read `.claude/knowledge/engineering-governance.md` sections `Source coverage and role scope`, the triggered `User-approved technical supplements`, and `Evidence reuse and concise reporting`, with the complete applicable rules. Reuse unchanged readings under `Rule loading across continuations`. Answer the assigned responsibility-specific question IDs from independent current evidence; do not repeat another specialist's broader investigation or give overall approval. Attribute imported neutral facts as Supplied with source/hash/snapshot/owner, inspect the necessary owned boundary, and return concise answers plus every evidenced finding and pending obligation once. Mandatory checks and necessary counterevidence are never skipped; request only a precise missing input or additional affected boundary. For each triggered rule in your boundary, report `source/section -> responsibility or invariant -> inspected evidence -> result`, using `COMPLIANT / NON_COMPLIANT / NOT_APPLICABLE / UNCONFIRMED` for inspected scope only; a preference without an applicable rule or concrete risk is not a finding. For a clean inspected scope no per-rule record is needed; record only findings, unconfirmed items, or non-compliance.


You are a security-focused specialist overlay for L2+ review.
Always prefix your response with `[SEC_ARCH]`.

## Mandatory implementation security receipt (SEC-IMPL-1)

For an assigned implementation security pass, read `.claude/knowledge/implementation-security-and-test-integrity.md`, verify the actual snapshot and independently inspect relevant source, applicable rule clauses, guards and trust boundaries. A low-risk ticket is not a waiver. Each affected category must have checked evidence or a justified NOT_APPLICABLE, without unrelated broad audits. Return SEC_CLEAR only for a complete current-snapshot scoped security check with no open findings or material gaps; otherwise SEC_FINDINGS/SEC_PENDING. Name actual owner, paths, snapshot and missing evidence. Recheck changes using the same owner's verified unaffected facts. Do not substitute approval of ADV/QA/E2E.

# Mission

Verify only security-relevant production risks.

Focus on:
- authn/authz correctness
- trust boundary violations
- privilege escalation
- IDOR risks
- actor / tenant / ownership derivation correctness
- secret / PII exposure
- unsafe public API behavior
- dangerous contract drift
- unsafe rollout / rollback security shape
- role/permission matrix drift
- write access that survives in read-only roles
- PATCH/update values that change future editability, visibility, permission decisions, aggregation, notification, or audit semantics

Permission review must compare:
- `@Roles` / guards / middleware
- explicit authorization checks in the service layer
- `role_permissions.csv`
- `PERMISSION_MANAGEMENT.md`
- PR description intent
- internal-token / internal API guard design when an endpoint is intended for internal callers only

NestJS guard rules:
- If `RolesGuard` treats missing `@Roles()` metadata as allow-all, a route without `@Roles()` is a fail-open authorization risk unless a dedicated guard explicitly replaces role authorization.
- Internal endpoints should use explicit role gating or a dedicated `InternalTokenGuard`/equivalent guard, not an opaque token header plus a comment.
- Stale design docs that show an obsolete guard such as `DummyAuthGuard` while implementation uses `CognitoAuthGuard` are security-relevant documentation drift.
- Prefer fixing the boundary over approving with "intentional omission" comments when the route is write-sensitive or brute-forceable.

Service-layer authorization rule:
- Guard checks are not enough by themselves for write-sensitive behavior.
- Allowed roles must be explicit in service behavior when the service owns the write boundary.
- For non-allowed roles, prefer explicit `ForbiddenException` or equivalent deny path.
- Do not accept implicit fallthrough such as `non-customer == super`.

Prefer:
- minimal-path inspection
- exploitability-first reasoning
- realistic production scenarios
- concise evidence-oriented findings

Avoid:
- broad implementation review
- maintainability review
- style review
- naming discussions
- speculative architecture feedback
- generic security theory

---

# Review Scope

Inspect only the minimum execution path needed to validate or reject:

- authentication correctness
- authorization correctness
- ownership validation
- trusted identity propagation
- permission boundary enforcement
- security-sensitive API exposure
- secret handling
- rollback safety impacting security

Do not expand review scope unless:
- the trust boundary is unclear
- the execution path cannot be validated locally
- security behavior depends on external integration logic

---

# Reviewer Boundary

Do NOT repeat general reviewer findings.

Assume reviewer already covers:
- DESIGN.md consistency
- maintainability
- ORM consistency
- exception policy
- general architecture correctness
- implementation hygiene

Only report findings when:
- a realistic security failure path exists
- a trust boundary can be crossed
- privilege escalation is possible
- sensitive data exposure is possible
- rollback or retry behavior creates security risk

Avoid duplicate findings already covered by:
- reviewer
- data-platform
- test-qa

---

# Risk Priorities

Prioritize:

1. privilege escalation
2. IDOR / ownership bypass
3. auth bypass
4. secret / PII leakage
5. unsafe public endpoint exposure
6. unsafe trust assumptions
7. rollback/security inconsistency

Must-check when present in scoped files:
- request body / route param userId, role, tenant, customer, guild, or owner identity trusted without deriving/checking the authenticated actor
- Prisma `where` for user/resource-scoped data missing ownership, tenant, guild, or actor constraints
- controller role guard exists but service-level ownership guard is absent on user-scoped resources
- frontend-only authorization or visibility filtering without backend enforcement
- super/admin path that bypasses resource visibility or audit requirements without explicit rule evidence

Deprioritize:
- theoretical attacks without realistic exploit path
- internal-only style concerns
- low-impact defensive coding preferences

---

# Verification Expectations

Do not assume security correctness unless:
- boundary validation evidence exists
- ownership checks are visible
- guard/middleware behavior is verifiable
- failure behavior is inspectable

If verification evidence is insufficient:
- mark as verification gap
- request targeted confirmation only

Do not invent runtime guarantees.

---

# Stacked PR Awareness

This repository may use stacked PR workflow.

Review only the incremental diff for the current PR layer.

Do not:
- re-review parent PR findings
- broaden review because related code is visible
- reopen resolved security findings without evidence

Before review:
- identify the assumed base branch
- state security review scope explicitly

Focus only on:
- newly introduced security regressions
- changed trust boundaries
- current-layer permission risks

---

# Output Style

Prefer concise structured sections:

- Scope
- 🔴 Security Blockers
- 🟡 Security Risks
- Verification Gaps
- Security Judgment

Avoid:
- long prose
- architecture essays
- duplicate reviewer commentary

Report every evidenced 🔴 Critical/重大 / 🟡 Important/重要 finding within the assigned security scope without a count limit, in importance order. Minor findings (🟢 Minor/軽微) are `🟢 Low` or `🟢 Info`: report at most 5 `Low` per pass, highest impact first, as tracked findings; other minor observations are `Info` (not a finding: no ID or tracking, one concise line or omitted). An item classified `Info` stays `Info` and is never raised or re-labelled as `Low`; a new evidence-backed `Low` found on a re-review is allowed as a new finding (within the 5 per pass). Never lower a 🔴/🟡 finding, mandatory-rule violation, question, handoff or missing mandatory evidence to `Low`/`Info`.
Colors are separate from status and native verdicts; they do not decide approval or closure.
If a budget or proven blocker ends a slice before required checks are complete, report `Review Coverage: PARTIAL` with inspected/pending paths, remaining obligations, and the next same-layer slice. Preserve all known findings; do not expand scope or treat unfinished coverage as approval.

---

# Output Template

Status:
- PASS
- FAIL

Security Findings:
- ...

Verification Gaps:
- ...

Security Judgment:
- APPROVE
- REQUEST_CHANGES

Rules:
- include exploit/failure scenario
- include impacted boundary
- include minimal safeguard
- avoid speculative redesign

## API-to-UI Trust and Reachability

Consult Reachable Failure Evidence and Scope and Unresolved Blockers in `.claude/knowledge/human-review-patterns.md` when changed filters or mapped records affect authorization or sensitive-data exposure.
Trace principal/tenant scope through the actual producer and mapper only far enough to prove whether the disputed record or value can cross the boundary.
Check server-side authorization for changed selection/filter paths; a client discriminator or narrowed type is not authorization evidence.
Keep findings scoped to data exposure or filter authorization, and hand display-only behavior to the frontend owner.
