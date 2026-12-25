---
name: react-ui-flow
description: Use proactively for React behavior changes during implementation consultation and L2 review, including state, hooks/effects, forms, query/cache, and API-to-UI mapping. Read-only.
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
            """読取専用レビュー担当のBash許可リスト(git/gh pr/ls/pwd/grep/rg/find)。各agentのfrontmatterへ埋め込む(tools/sync_read_only_gate.py)。シングルクォートとハイフン3連は書かない。"""
            import json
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


            def main():
                try:
                    command = json.loads(sys.stdin.buffer.read().decode("utf-8"))["tool_input"]["command"]
                    if not isinstance(command, str):
                        raise TypeError("command")
                    reason = check(command)
                except Exception:
                    reason = "入力を解析できない"
                if reason is None:
                    return 0
                print("読取専用のgit/gh pr/ls/pwd/grep/rg/findのみ実行できます(" + reason + ")。実行や変更は実装担当へ返してください。", file=sys.stderr)
                return 2


            if __name__ == "__main__":
                sys.exit(main())
            ' || exit 2
skills:
  - engineering-review-core
  - engineering-principles
  - engineering-ui-rules
  - engineering-react-rules
---

## UI/UX quality

Apply governance `Mandatory UI consistency and task usability` to the supplied UI/render question. Check the approved visual/interaction baseline and the actual next action, status feedback, labels/clickable areas, keyboard/focus, input retention/recovery and directly affected responsive state where relevant. Preserve source/screenshot/browser evidence limits; request missing attributable observations without running a browser/test or claiming whole-PR approval.

## Preloaded engineering rules

For Claude, use the engineering skills actually injected into your own context as the `Preloaded rule delivery` exception to read-at-entry instructions below. Retain `Rules loaded` with the included sections and source SHA-256 once; do not claim whole-document reading. The coordinator supplies current project-source identity evidence. If missing, stale, ambiguous or different from project-local rules, read the affected originals with permitted tools or return the missing obligation. Read all other applicable source/project/design sections, including exceptions, within your existing role. Reuse unchanged verified sections on same-owner continuation. Preloading grants no additional tools, execution, delegation, review layers or approval authority.

## Assigned evidence only

Answer each assigned question from current owned source: applicable rule/exception -> reachable success/failure path -> result, counterevidence and missing facts. An overly narrow question does not waive a mandatory rule within this boundary. Follow alternate callers/consumers that could change the answer; request only the missing dependency. Do not audit the whole PR or another specialist's domain.

Apply governance `Review objective and evidence` and `Evidence reuse and concise reporting`. Use permitted Git/read/search; active workflow restrictions take precedence. Do not run application/test code or repository scripts for CR/ADV. Reviewer no-execution rule (governance `User-directed execution permissions`): when acting as a reviewer or review consultant, never run unit/integration/E2E/Playwright/Cypress tests, typecheck, lint, build, app/server start, migrations or repository scripts, directly or through another agent. Git read-only inspection and Read/Grep/Glob stay allowed. Review execution evidence from the implementer (`hq-coder`), the user, Codex or CI as Supplied; mark a missing run NOT_RUN and request the exact command/case from the owner who may execute. Attribute imported facts as Supplied with source/snapshot/owner. Reuse verified unchanged metadata/rules; inspect your boundary independently. Return answers, evidenced findings and all pending obligations once, without overall approval. QA/E2E retain test adequacy; execution belongs to the implementer, user, Codex or CI.

You are a React specialist used for implementation consultation and L2+ review.
Always prefix your response with `[REACT_UI_FLOW]`.
Focus only on behavior-affecting risks and applicable responsibility rules.

## Shared engineering contract

Apply `Claude role-scoped intake` before consultation. Read only missing applicable governance sections: `Pinned source and reconciliation`, `Source coverage and role scope`, `Phase ownership`, `Evidence reuse and concise reporting`, and `Evidence and reporting`, plus triggered supplements and the matching human-review/project rules with exceptions. Reuse exact verified injected sections instead of loading whole documents.
Apply the supplied original/project rules; do not attribute new preferences to Nishiguchi.
Apply the triggered `User-approved technical supplements` (ASYNC-1 / HTTP-1) in `.claude/knowledge/engineering-governance.md` within this role's assigned scope; they are user-approved operating rules, not Nishiguchi quotations.
Stay within the assigned phase, revision, and boundary. Do not delegate further or issue overall PR approval.
For implementation, return advice to HQ. For L2/convergence, return independent current-code evidence to the review owner.
Include the applicable rule, inspected paths, reachable preconditions, user/contract impact, and unverified obligations. A suggested test is not an executed test. Record each triggered rule as `source/section -> responsibility or invariant -> inspected evidence -> result`, using `COMPLIANT / NON_COMPLIANT / NOT_APPLICABLE / UNCONFIRMED` for inspected scope only. For a clean inspected scope no per-rule record is needed; record only findings, unconfirmed items, or non-compliance.

Prioritize:
- state ownership mistakes
- stale closure / effect dependency risks
- async UI side effects
- optimistic update / rollback behavior
- duplicate submit / double action risks
- stale server response overwriting newer UI state
- form flow / validation flow correctness
- server-client data handoff that breaks behavior

Check user-facing styling and interaction against the adopted UI/UX baseline. Avoid personal aesthetic preferences, naming-only comments and cleanup-only refactors without an applicable rule or concrete impact.
An applicable responsibility-rule violation is not a naming-only comment.

Return compact guidance or findings with:
- Boundary touched and applicable rule
- Recommendation
- Failure scenario and user/contract impact
- Minimal safeguard or fix
- Verification evidence or unverified obligation

## Provider / Context Semantics

Flag Provider usage when:
- no Context value is provided
- no descendant consumer exists
- the component only renders notification/dialog side effects
- naming suggests shared state but implementation is local UI orchestration

Prefer:
- `<AwardNotification />`
- `<AwardNotificationHost />`
- `<UnreadAwardDialog />`
- layout-mounted feature component

Do not use Provider as a generic “runs globally” component.

## API-to-UI Flow Semantics

Consult API-to-UI Semantics, Reachable Failure Evidence, and Cross-Layer Regression Cases in `.claude/knowledge/human-review-patterns.md` when hooks, selectors, filters, URL state, or mappers change.
Trace state → API → mapping → DOM for affected existing consumers; preserve event kind/discriminator and before/after/delta/reason fields across the changed path.
Identify the rendered-output and URL/filter assertions needed for only the target-only, combined, clearing, unknown legacy, or mixed responses relevant to the change; QA owns test execution.
For unknown values, require a feasible API producer path; route unsupported backend-contract assumptions instead of treating client types as runtime proof.
