"""待機・再レビュー・既定モデルの説明の整合性を確認します。"""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINTS = (
    "AGENTS.md", ".codex/AGENTS.md",
    ".claude/CLAUDE.md", ".claude-company/CLAUDE.md",
)


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    """同じ階層か上位の見出しまでを返します。"""
    marker = heading + "\n"
    if text.count(marker) != 1:
        raise ValueError(f"見出しが一意ではありません: {heading}")
    body = text.split(marker, 1)[1]
    level = len(heading.split(" ", 1)[0])
    end = re.search(r"(?m)^#{1," + str(level) + r"} ", body)
    return body[:end.start()] if end else body


class InstructionScopeTests(unittest.TestCase):
    def test_common_wait_rules_are_unconditional(self):
        waiting = section(read(".codex/AGENTS.md"), "## Bounded subagent waiting")
        self.assertEqual(waiting.split("### Common waiting rules\n", 1)[0].strip(), "")
        common = section(waiting, "### Common waiting rules")
        self.assertIn("regardless of `multi_agent_v2` availability", common)
        for required in ("local CI", "Playwright", "exit status", "`write_stdin`",
                         "Do not spawn a separate child", "continue/resume",
                         "QA/E2E", "higher-priority limits"):
            self.assertIn(required, common)
        self.assertNotIn("When `multi_agent_v2`", common)
        self.assertNotIn("`wait_agent`", common)

    def test_optional_agent_wait_is_separate(self):
        tools = section(read(".codex/AGENTS.md"), "### Tool-specific subagent waits")
        self.assertIn("When `multi_agent_v2` subagents and `wait_agent` are available:", tools)
        for required in ("unfinished agents", "180000", "300000", "where supported",
                         "higher-priority limits", "`list_agents`", "do not enable"):
            self.assertIn(required, tools)
        self.assertNotIn("For local CI", tools)

    def test_rereview_direction_is_explicit_in_each_entrypoint(self):
        for path in ENTRYPOINTS:
            with self.subTest(path=path):
                direction = section(read(path), "### Re-review direction")
                lines = direction.splitlines()
                forward = [line for line in lines if line.startswith("- `codex-claude-review`:")]
                reverse = [line for line in lines if line.startswith("- `claude-codex-review`:")]
                self.assertEqual(len(forward), 1)
                self.assertEqual(len(reverse), 1)
                for required in ("Resume the same restricted Claude parent/child",
                                 "same phase only", "planned verification", "secure-resume exceptions"):
                    self.assertIn(required, forward[0])
                for required in ("fresh read-only `codex exec` every round",
                                 "Do not use `exec resume` or `--last`",
                                 "cumulative coverage", "all pending findings"):
                    self.assertIn(required, reverse[0])
                self.assertIn("Standalone reviews use their own continuation rules.", direction)

    def test_manual_resume_excludes_reverse_workflow(self):
        for path in ENTRYPOINTS:
            with self.subTest(path=path):
                operating = section(read(path), "## Review Operating Model")
                rules = [line for line in operating.splitlines()
                         if line.startswith(("- Re-review within", "- After fixes within"))]
                self.assertEqual(len(rules), 1)
                self.assertIn("outside `claude-codex-review`", rules[0])
                self.assertIn("fresh Codex rounds", rules[0])
                self.assertIn("`rev:`", rules[0])

    def test_codex_model_description_matches_settings(self):
        config = read(".codex/config.toml")
        model = re.findall(r'(?m)^model = "([^"]+)"$', config)
        effort = re.findall(r'(?m)^model_reasoning_effort = "([^"]+)"$', config)
        self.assertEqual(model, ["gpt-6.2-sol"])
        self.assertEqual(effort, ["high"])
        label = "GPT-6.2 Sol / " + effort[0]
        allocation = section(read(".codex/AGENTS.md"), "## Model Allocation")
        self.assertIn("- main coordinator -> " + label, allocation)
        self.assertIn("# - Keep the primary coordinator on " + label + ".", config)
        self.assertNotIn("main coordinator -> GPT-6 Luna", allocation)
        self.assertNotIn("primary coordinator on GPT-6 Luna", config)

    def test_astra_role_allocations(self):
        import tomllib

        allocation = section(read(".codex/AGENTS.md"), "## Model Allocation")
        for name in ("report-reviewer", "minutes-reviewer", "req-pl", "adviser", "hq-coder",
                     "code-quality-reviewer", "pcr-reviewer", "pcr-validator"):
            with self.subTest(name=name):
                role = tomllib.loads(read(f".codex/agents/{name}.toml"))
                effort = "xhigh" if name == "adviser" else "high"
                self.assertEqual(role["model"], "gpt-6.3-astra")
                self.assertEqual(role["model_reasoning_effort"], effort)
                self.assertIn(f"- {name} -> GPT-6.3 Astra / {effort}\n", allocation)

    def test_report_reviewer_shares_daily_checks_and_direction(self):
        import tomllib

        codex = tomllib.loads(read(".codex/agents/report-reviewer.toml"))["developer_instructions"]
        examples = read(".claude/knowledge/structured-reporting-examples.md")
        daily = "### 日報の原因と対策、提出前の確認"
        direction = "### `re:` のなぜなぜ分析での役割"
        checks = section(examples, daily).strip()
        self.assertTrue(checks)
        self.assertEqual(section(codex, daily).strip(), checks)
        review = section(codex, direction).strip()
        self.assertTrue(review)
        for profile in (".claude", ".claude-company"):
            with self.subTest(profile=profile):
                role = read(f"{profile}/agents/report-reviewer.md")
                self.assertEqual(section(role, daily).strip(), checks)
                self.assertEqual(section(role, direction).strip(), review)

    def test_minutes_and_report_roles_are_separate(self):
        import tomllib

        report = tomllib.loads(read(".codex/agents/report-reviewer.toml"))
        minutes = tomllib.loads(read(".codex/agents/minutes-reviewer.toml"))
        self.assertEqual(minutes["name"], "minutes-reviewer")
        self.assertEqual(minutes["features"], report["features"])
        for feature in ("apps", "plugins", "memories", "shell_tool", "request_permissions_tool"):
            self.assertIs(minutes["features"][feature], False)
        body = minutes["developer_instructions"].strip()
        for heading in ("## 会議の目的と結果を照らす", "## 決定事項、ToDo、保留を分ける",
                        "## 議題ごとの要点", "## 数字と原因を確かめる"):
            self.assertTrue(section(body, heading).strip())
        for heading in ("## 元の内容を守る", "## 会議の録画があるとき", "## 提出先から条件がある場合"):
            self.assertEqual(section(body, heading).strip(),
                             section(report["developer_instructions"], heading).strip())
        short = section(body, "## 短い原稿でも優先する点")
        self.assertIn("担当者が次に行う作業だけなら、まずToDoに移す", short)
        priorities = section(body, "## 指摘に残すこと")
        for item in ("サマリー", "決定事項とToDo", "保留", "議題名と内容"):
            self.assertIn(f"**{item}**", priorities)
        self.assertIn("延期の根拠がない", priorities)
        self.assertIn("発言順から結論・理由・事実・課題", priorities)
        self.assertRegex(priorities, r"省いてもよい重複[\s\S]+省略が任意")
        self.assertIn("担当だけが不明なら、作業内容まで不明としません", priorities)
        self.assertIn("表、ToDo、他の議題", body)
        self.assertIn("割合と単位が違う", body)
        self.assertIn("何と何を比べるか", priorities)
        self.assertIn("条件付きの作業は条件を示します", body)
        self.assertNotIn("### `re:` のなぜなぜ分析での役割", body)
        self.assertNotIn("### 日報の原因と対策、提出前の確認", body)
        for profile in (".claude", ".claude-company"):
            with self.subTest(profile=profile):
                _, header, text = read(f"{profile}/agents/minutes-reviewer.md").split("---", 2)
                self.assertIn("description: " + minutes["description"], header)
                self.assertEqual(text.strip(), body)
        for path in (".codex/agents/report-reviewer.toml", ".claude/agents/report-reviewer.md",
                     ".claude-company/agents/report-reviewer.md"):
            role = read(path)
            self.assertIn("日報・週報をレビュー", role)
            self.assertIn("連絡先を作業者と決めません", role)
            self.assertNotIn("朝会議事録をレビュー", role)
            self.assertNotIn("## 決定事項、ToDo、保留を分ける", role)
            self.assertNotIn("朝会議事録の手本", role)

    def test_review_findings_keep_related_evidence_across_profiles(self):
        import tomllib

        for path in (".codex/AGENTS.md", ".claude/CLAUDE.md", ".claude-company/CLAUDE.md"):
            with self.subTest(parent=path):
                self.assertIn("根拠のある指摘は差し戻し後も残します", read(path))
                if path.startswith(".claude"):
                    self.assertIn("短い本文も原稿として扱います", read(path))
                    self.assertIn("本人に答えを求める質問は担当に直させます", read(path))
                    self.assertIn("親も担当の指摘で回答を終え、質問や要約を付け足しません", read(path))

        heading = "## 指摘を返す前に原稿と照合する"
        checks = {
            "report-reviewer": (
                "内訳に足しません", "新しい事実", "同じ不足の言い換え",
                "待ちの理由", "所要時間の見積もり", "提出時刻を決めた根拠",
            ),
            "minutes-reviewer": (
                "期限欄が「要確認」なら、その表記を残します", "他の欄にも情報がないときだけ",
                "方針が複数欄", "ToDoの表", "合意が明記されたか",
                "案を繰り返しても合意にはなりません", "省くかは任意",
                "その提案を引いて何と何を比べるか", "今回新たに合意したことだけを残します",
                "既定の方針の再確認", "決定欄を省けるときも、この区別を示します",
                "総数と内訳を保ち、何を1件と数えるかと区別します", "総数が書かれていれば",
                "残件数どうしを比べ", "総数と残件数を取り違えて「一致」と書きません",
                "独自の進捗や残件があれば残します", "実測値と測った条件",
                "合意の根拠を原文から引けるときだけ", "他の指摘や手本でも",
                "「要確認」だけでは、期限が未定か", "原稿の記載を引き、足りない部分だけ指摘します",
                "「説明用の例」と明記", "この例を会議の事実や決定として本文に加えません",
                "今回の合意が明らかな場合だけ", "新たな合意の有無だけを要確認",
                "方針だという理由だけで決定欄に残すよう勧めません", "不足とせず、例も足しません",
                "方針を表す言葉を欄ごとに探します", "方法や条件まで書いてあるとは限りません",
                "変更前の案が書かれていないだけで合意を疑いません",
                "自分が引用した文に答えがないか", "確認した内容は〇〇です",
                "理由や合意の有無が不明でも、内容まで不明としません",
            ),
        }
        for name, evidence in checks.items():
            codex = tomllib.loads(read(f".codex/agents/{name}.toml"))
            contract = section(codex["developer_instructions"], heading).strip()
            for phrase in (*evidence, "誤りと漏れだけを直します", "修正後の指摘をすべて返します"):
                with self.subTest(name=name, phrase=phrase):
                    self.assertIn(phrase, contract)
            for profile in (".claude", ".claude-company"):
                with self.subTest(name=name, profile=profile):
                    role = read(f"{profile}/agents/{name}.md")
                    self.assertEqual(section(role, heading).strip(), contract)

    def test_re_routes_by_target_and_ignores_quoted_requests(self):
        for path in (".codex/AGENTS.md", ".claude/CLAUDE.md", ".claude-company/CLAUDE.md"):
            with self.subTest(path=path):
                rules = read(path)
                self.assertIn("日報・週報は `report-reviewer`、朝会などの議事録は `minutes-reviewer`", rules)
                self.assertIn("両方が対象なら、各担当に該当する依頼と指定資料だけ", rules)
                self.assertIn("文書自体のレビューと分かれば、送信手段を尋ねず", rules)
                self.assertIn("保留に判断延期の根拠があるか", rules)
                self.assertIn("日報・週報・議事録の指摘を原稿と照合します。根拠や具体例も含めて要約せず、担当の原文で返します。", rules)
                self.assertIn("引用や添付資料の `re:`", rules)
                self.assertNotIn("daily reports, weekly reports, and stand-up minutes", rules)
                if path.startswith(".claude"):
                    self.assertIn("`re:` / `rep:`", rules)

    def test_claude_profiles_keep_shared_guidance_and_guards(self):
        personal = read(".claude/CLAUDE.md")
        company = read(".claude-company/CLAUDE.md")
        self.assertEqual(personal.rstrip(), company.split("## GuildBoard固有の成果物保存先", 1)[0].rstrip())
        for required in ("Codex exclusively runs typecheck", "Never resume an old unrestricted",
                         "happy/fail checks", "eleven `Workflow Result` fields",
                         "An unavailable rule, tool or required consultant blocks approval."):
            self.assertIn(required, personal)


    def test_adv_repair_stays_with_original_adviser(self):
        adviser = read(".codex/agents/adviser.toml")
        intro = adviser.split("## Bounded consultation and compact results", 1)[0]
        for required in ("ongoing ADV repair cycle", "standalone `adv:`",
                         "original `adviser`", "Only an explicit `rev:`",
                         "convergence-only `reviewer`",
                         "fresh read-only Codex exec"):
            self.assertIn(required, intro)
        self.assertNotIn("Outside the Claude-coordinated Codex review contract", intro)

        routing = read(".codex/AGENTS.md")
        self.assertIn("- r: / rev: -> reviewer", routing)
        self.assertIn("An explicit `rev:` request starts `reviewer` convergence.", routing)

        reviewer = read(".codex/agents/reviewer.toml")
        self.assertIn("Perform convergence only", reviewer)
        reverse_workflow = read(".codex/workflows/codex-review.yml")
        self.assertIn("Start a fresh exec every round.", reverse_workflow)
        self.assertIn("Never use exec resume or --last in this workflow.", reverse_workflow)


    def test_cr_and_adviser_file_budgets_match(self):
        """CR/ADVの調査枠と両Claude配布先の整合性を確認します。"""
        import tomllib

        codex_cr = tomllib.loads(read(".codex/agents/code-quality-reviewer.toml"))
        codex_adv = tomllib.loads(read(".codex/agents/adviser.toml"))
        self.assertEqual(codex_cr["model"], "gpt-6.3-astra")
        self.assertEqual(codex_cr["model_reasoning_effort"], "high")
        self.assertEqual(codex_adv["model"], "gpt-6.3-astra")
        self.assertEqual(codex_adv["model_reasoning_effort"], "xhigh")
        cr_batch = "Default batch: 10 changed implementation files, 2 immediate callers/callees, 3 targeted searches"
        adv_slice = "Default slice: 12 changed files and 3 necessary boundary files"
        planner_cap = "default max: 10 changed files for `cr`, 12 for `adviser`, 6 for `test-qa`/`e2e-qa`"

        self.assertIn(cr_batch, codex_cr["developer_instructions"])
        self.assertIn(adv_slice, codex_adv["developer_instructions"])
        for role in ("code-quality-reviewer", "adviser", "review-planner"):
            with self.subTest(role=role):
                personal = read(f".claude/agents/{role}.md")
                self.assertEqual(personal, read(f".claude-company/agents/{role}.md"))
                if role == "code-quality-reviewer":
                    self.assertIn(cr_batch, personal)
                elif role == "adviser":
                    self.assertIn(adv_slice, personal)

        for path in (".codex/agents/review-planner.toml",
                     ".claude/agents/review-planner.md"):
            with self.subTest(path=path):
                self.assertIn(planner_cap, read(path))
        self.assertIn("Use existing role budgets",
                      read(".claude/knowledge/parallel-cr-review.md"))


if __name__ == "__main__":
    unittest.main()
