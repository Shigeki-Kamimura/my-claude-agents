#!/usr/bin/env python3
"""読取専用レビュー担当のfrontmatterへ、tools/read_only_bash_gate.pyを埋め込み・検証します。

agentは各プロジェクトのシンボリックリンクと~/.claude/agentsの両方から読まれ、
スクリプトの置き場所をcwdや環境に依存させられないため、hookは自己完結させます。

使い方:
  python3 tools/sync_read_only_gate.py          検証のみ。不一致なら終了コード1
  python3 tools/sync_read_only_gate.py --write  両profileの対象agentへ埋め込み
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "tools/read_only_bash_gate.py"
PROFILES = (".claude", ".claude-company")
ROLES = ("adviser", "code-quality-reviewer", "sec-arch", "data-platform", "nestjs-backend", "react-ui-flow", "reviewer")
MATCHER = "Bash"
DISALLOWED = "disallowedTools: Edit, Write, NotebookEdit"
# 明示allowlist。全tool継承だとAgent/SendMessage/書込MCP/Monitor等がhookを迂回するため。
BASE_TOOLS = ("Read", "Grep", "Glob", "Bash")
# 固定Git MCPと限定Backlog読取(tools/start_md_review.pyのMD_TOOLS/BACKLOG_READと同期。テストで一致を検証)
MD_MCP_TOOLS = tuple("mcp__md_review__" + name for name in ("git_diff", "review_context")) + tuple(
    "mcp__backlog__" + name for name in ("get_issue", "get_issue_comments", "get_document", "get_document_comments",
                                         "get_project", "get_wiki", "get_wikis", "get_documents", "get_document_tree"))
ROLE_TOOLS = {
    "adviser": BASE_TOOLS + MD_MCP_TOOLS,
    "code-quality-reviewer": BASE_TOOLS + MD_MCP_TOOLS,
    "sec-arch": BASE_TOOLS,
    "data-platform": BASE_TOOLS,
    "nestjs-backend": BASE_TOOLS,
    "react-ui-flow": BASE_TOOLS,
    "reviewer": BASE_TOOLS,
}
BLOCKED_SUBSTRINGS = ("'", "---")


class SyncError(Exception):
    pass


def gate_source():
    """1行目(shebang)を除いた本文です。埋め込めない内容はここで拒否します。"""
    text = GATE.read_text(encoding="utf-8")
    body = text.split("\n", 1)[1].rstrip("\n")
    for blocked in BLOCKED_SUBSTRINGS:
        if blocked in body:
            raise SyncError(f"{GATE.name}に埋め込めない文字列があります: {blocked!r}")
    return body


def hook_command():
    """フロントmatterのblock scalarが表す実際のshellコマンド文字列です。"""
    return ("py=$(command -v python3 || command -v python) || exit 2\n"
            '"$py" -I -B -c \'\n' + gate_source() + "\n' || exit 2\n")


def frontmatter_block():
    """agentのfrontmatterへ挿入する行です(disallowedToolsとhooks)。"""
    body = "".join(("            " + line if line else "") + "\n" for line in hook_command().splitlines())
    return (DISALLOWED + "\nhooks:\n  PreToolUse:\n"
            f'    - matcher: "{MATCHER}"\n      hooks:\n        - type: command\n          command: |\n' + body)


def replace_block(text, role):
    match = re.match(r"\A---\n(.*?\n)---\n", text, re.DOTALL)
    if not match:
        raise SyncError("frontmatterがありません")
    kept, skipping = [], False
    for line in match[1].splitlines(keepends=True):
        if line.startswith(("disallowedTools:", "hooks:")) or (role in ROLE_TOOLS and line.startswith("tools:")):
            skipping = True
            continue
        if skipping and (line.startswith(" ") or line == "\n"):
            continue
        skipping = False
        kept.append(line)
    if role in ROLE_TOOLS:
        for index, line in enumerate(kept):
            if line.startswith("description:"):
                kept.insert(index + 1, "tools: " + ", ".join(ROLE_TOOLS[role]) + "\n")
                break
        else:
            raise SyncError("description行がありません")
    for index, line in enumerate(kept):
        if line.startswith("effort:"):
            kept.insert(index + 1, frontmatter_block())
            break
    else:
        raise SyncError("effort行がありません")
    return "---\n" + "".join(kept) + "---\n" + text[match.end():]


def sync(root, write):
    """不一致のパスを返します。writeなら同期します。"""
    stale = []
    for profile in PROFILES:
        for role in ROLES:
            path = root / profile / "agents" / f"{role}.md"
            current = path.read_text(encoding="utf-8")
            expected = replace_block(current, role)
            if current != expected:
                stale.append(path)
                if write:
                    path.write_text(expected, encoding="utf-8", newline="")
    return stale


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    try:
        stale = sync(ROOT, args.write)
    except (SyncError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for path in stale:
        print(("更新: " if args.write else "不一致: ") + str(path.relative_to(ROOT)))
    return 1 if stale and not args.write else 0


if __name__ == "__main__":
    sys.exit(main())
