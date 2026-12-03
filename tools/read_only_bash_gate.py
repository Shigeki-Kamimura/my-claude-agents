#!/usr/bin/env python3
"""読取専用レビュー担当のBash許可リスト。各agentのfrontmatterへ埋め込む(tools/sync_read_only_gate.py)。シングルクォートとハイフン3連は書かない。"""
import json
import shlex
import sys

SQ = chr(39)
DQ = chr(34)
GIT_READ = ("diff", "log", "show", "status", "rev-parse", "merge-base", "ls-files", "blame", "cat-file", "branch")
# 実行・書込・作業ツリー外参照につながるgit option。gitは一意な省略形も受けるため前方一致で拒否する
GIT_BAD = ("--output", "--ext-diff", "--textconv", "--filters", "--no-index", "--exec-path", "--open-files-in-pager")
BRANCH_OK = ("-a", "-r", "-v", "-vv", "--all", "--remotes", "--verbose", "--list", "--show-current")
BRANCH_VALUE = ("--contains", "--no-contains", "--merged", "--no-merged", "--points-at")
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


def check_git(words):
    if not words or words[0] not in GIT_READ:
        return "許可していないgit操作"
    for arg in words[1:]:
        if arg.startswith("--") and len(arg) > 2 and any(bad.startswith(arg.split("=", 1)[0]) for bad in GIT_BAD):
            return "許可していないgit引数: " + arg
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
    print("読取専用のgit/gh pr/ls/pwdのみ実行できます(" + reason + ")。実行や変更は実装担当へ返してください。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
