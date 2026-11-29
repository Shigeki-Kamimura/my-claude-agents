# Desktop サブエージェントの更新

`sync_codex_desktop.py` は、設定リポジトリの `.codex/agents/*.toml` を、指定した Desktop の `CODEX_HOME/agents/` へコピーします。並列CRのスキル入口も、同じ Codex home へ同期します。Python 3.11 以降の標準ライブラリだけで動きます。`setup.sh` / `setup.ps1` のプロジェクト単位リンク導入とは別の手順です。

## WSL で実行する

まず、使いたい更新が現在の原本にあることを確認します。スクリプトはブランチを切り替えず、`pull` もしません。未コミット変更も現在の原本として読み、状態とコミット番号を記録します。変更した定義と指示は必ず差分で確認してください。

PowerShell から、今回の環境で差分だけを見るコマンドです。`--destination` は `agents` ではなく、実際に Desktop が使う **Codex home** を指定します。

```powershell
wsl.exe -d Ubuntu-Preview -- python3 /home/shigeki/projects/my-claude-agents/sync_codex_desktop.py --source /home/shigeki/projects/my-claude-agents --destination /mnt/c/Users/ShigekiKamimura/.codex
```

初期動作は dry-run です。`--dry-run` を明示しても同じです。ロック、バックアップ、設定ファイルを作りません。出力する `Source`、`Destination`、`KEEP` と内容の差分を確認します。

確認後に、同じコマンドへ `--apply` を付けます。

```powershell
wsl.exe -d Ubuntu-Preview -- python3 /home/shigeki/projects/my-claude-agents/sync_codex_desktop.py --source /home/shigeki/projects/my-claude-agents --destination /mnt/c/Users/ShigekiKamimura/.codex --apply
```

ほかの環境では `--source` と `--destination` をその環境のパスへ置き換えます。スクリプトは Windows と WSL の両方へ自動展開しません。今回の環境では実行中の WSL app-server の `CODEX_HOME` が `/mnt/c/Users/ShigekiKamimura/.codex` であることを確認済みです。起動設定が変わった場合は読み込み先を確認し直します。

## 更新するもの・保持するもの

- 原本にある canonical 定義を対象にし、`name` とファイル名の一致、重複、TOML、必要な共有参照を検査します。`hq` / `pl` / `qa` などの入力エイリアスはルーティング指示で正規化します。別 TOML を作りません。重複や別名の衝突は、削除せず停止します。
- 原本にない独自定義（例：`reviewer-md-only.toml`）と、無関係なファイルは残します。廃止された原本の定義も自動削除しません。必要なら個別に整理します。
- 通常の同期では既存の `model` と effort 等の指定を保持し、原本と異なる値に `KEEP` を表示します。`--adopt-source-model ROLE` を指定した担当では、原本の `model` を採用します。
- `service_tier` も既存ロールの値を保持し、未指定なら未指定のままにします。原本と違う場合は `KEEP` を表示し、同期だけで原本の `fast` 等へ切り替えません。新規ロールは原本の指定を採用するため、適用前の差分で確認してください。
- 既存の sandbox 等の設定は、原本で省略されても保持します。原本と競合する権限・実行設定は停止します。新規ロールの `read-only` と機能無効化以外の実行設定も別途確認が必要です。`req-pl=read-only`、`test-qa=workspace-write` は現状どおり残ります。子定義の値が親設定を上書きできることを保証するものではありません。
- `CODEX_HOME/config.toml`、承認・信頼・認証・MCP 設定には書き込みません。明示的な `[agents.<role>]` 登録が元または先にある場合は、フォルダー探索との対応が曖昧なため停止します。
- 既知の `.Codex/knowledge/human-review-patterns.md` 参照は、実在する原本の `.claude/knowledge/human-review-patterns.md` の絶対パスへ、導入先だけで補正します。原本の定義や西口さんの指針を書き換えません。

## 6.2 系のモデルへ切り替える

プロジェクトの既定モデルは `.codex/config.toml` で管理します。
Desktop の既存の担当は、上の dry-run に `--adopt-source-model` と担当名を足して確認します。

```text
--adopt-source-model code-quality-reviewer --adopt-source-model adviser
```

この例ではレビュー担当に `gpt-6.2-sol`、境界レビュー担当に `gpt-6.2-astra` を採用します。
対象を増やすときは担当名ごとに指定を繰り返します。思考量・速度・権限は既存の同期規則に従います。
差分を確認して `--apply` を付けると、既存のバックアップ手順で復元できます。

旧配布の `agents/opus-escalation.toml` があれば `KEEP` に表示されます。
旧配布分を確認し、`agents/` 外へ退避してください。Claude Code で使う定義は `.claude/agents/opus-escalation.md` にあります。

## 共有ルールへの参照

導入する定義の指示と Desktop の `AGENTS.md` に、次の所有マーカーで囲んだ参照ブロックを管理します。

```text
<!-- codex-desktop-sync:begin -->
...
<!-- codex-desktop-sync:end -->
```

プロジェクトの規則・profile・設定済み参照を優先します。必要な共有リンクがない場合に、原本の `.codex/AGENTS.md`、`workflows/*`、`.claude/knowledge/*.md` を読む補助参照です。実際のユーザー依頼なしにレビューやテストは開始しません。原本の指示本文を複製したり、レビュー方針を作り直したりしません。

共有の規約 Markdown/YAML は原本を直接参照するため、原本更新後の内容を読みます。TOML 定義とスキル入口はコピーした時点の内容なので、再同期が必要です。

既存 `AGENTS.md` のマーカー外は保持します。以前の一回限りの導入で追記した `## Desktop independent QA and E2E review references` は、同梱の `desktop_sync_legacy.txt` と完全一致する末尾ブロックだけをマーカーへ移行します。編集済み・曖昧な旧ブロックは上書きせず停止します。利用者の文をマーカー内へ混ぜないでください。

定義の内容は TOML の意味を保って出力します。ファイルの書式は変わることがあります。表示する指示の差分は、長い一行ではなく内容を行単位で比較します。

## 並列CR（PCR-1）の配布

同じ dry-run / apply で、次の導入先も管理します。

| 導入先（`CODEX_HOME` 基準） | 内容 |
| --- | --- |
| `skills/parallel-cr/SKILL.md` | `.agents/skills/parallel-cr/SKILL.md` の入口と、原本への絶対パス案内です。 |
| `.desktop-parallel-cr.json` | 導入したスキルのハッシュです。手編集や管理外ファイルの上書きを防ぎます。 |
| `AGENTS.md` の所有ブロック | 親だけが明示依頼を受け付ける案内です。 |

`parallel-cr.toml` は作りません。`code-quality-reviewer.toml` へ規約全文も埋め込みません。親が `pcr-reviewer` を3人起動します（GPT-6.2 Sol / max）。全員の報告後、`pcr-validator` が全指摘と確認漏れを検証します（GPT-6.2 Astra / xhigh）。通常の `cr:` は単独のままです。候補だけの検証依頼は1体です。子に並列起動を許可しません。

規約本文は原本の `.claude/knowledge/parallel-cr-review.md` を参照します。依頼例は原本の `docs/parallel-cr-review.md` にあります。プロジェクト側の設定済み参照を優先し、共有原本を使った場合はその経路を報告します。未読の規約・例外、未確認の生成物、重要度や対象範囲の未解決事項は省略できません。

元リポジトリの3ファイルが欠けている場合は、他の設定を書き込む前に停止します。配布先の別スキルやモデル・権限設定には触れません。原本と導入先が同じ実行環境から読める必要があります。ファイルの存在確認だけで、実エージェントの読了や実行成功とは扱いません。

同名の独自スキル、同期後の手編集、管理記録だけが残った削除を検出した場合も停止します。内容を確認して別名へ保管するなど、明示的に整理してください。管理記録だけを削除して上書きしないでください。変更ファイルは既存のバックアップ・ロールバック・復元の対象です。管理外スキルのパスを復元対象へ追加することはできません。

同期後、新しい親タスクでの依頼例です。

```text
PR #<番号>をPCR-1で並列L1.5レビューしてください。
同期済みのparallel-crスキルを読み、共通入力を固定してください。
CR-A・CR-B・CR-Cの独立レビュー後、指摘と必須確認の不足を限定検証してください。
変更、テスト、CI、QA/E2E/ADVの追加起動は行わないでください。
```

スキルの選択欄に見えない場合も、親の管理ブロックに導入先の絶対パスが記載されます。読み込み可能かを先に確認し、未登録のエージェントを実行したと報告しないでください。スキルの無効設定やプロジェクトの制限を解除する権限は追加しません。

## バックアップと復旧

変更がある apply では、次の場所へ変更前のファイルと検証用 `manifest.json` を保存します。

```text
<CODEX_HOME>/backups/desktop-agent-sync/<UTC日時>/
```

バックアップの内容を照合した後で、一時ファイルからファイル単位で置き換えます。複数ファイル全体を OS が同時に切り替えるわけではありません。apply の間は別の更新や対象ファイルの編集を避けてください。通常の書き込み失敗は、既に置き換えたファイルを元へ戻します。復旧も失敗した場合、またはプロセスが中断した場合はバックアップの状態を残します。後続更新は未完了の記録を検知して停止します。

復元もまず dry-run で確認します。`<UTC日時>` は実際に表示されたバックアップ名に置き換えます。

```powershell
wsl.exe -d Ubuntu-Preview -- python3 /home/shigeki/projects/my-claude-agents/sync_codex_desktop.py --destination /mnt/c/Users/ShigekiKamimura/.codex --restore /mnt/c/Users/ShigekiKamimura/.codex/backups/desktop-agent-sync/<UTC日時>
```

確認後に `--apply` を付けると復元します。現在の内容が記録済みの適用前／適用後ハッシュと違う場合、後からの編集を上書きせず停止します。バックアップ改変や管理外のパスも拒否します。途中で新規作成したファイルは、ハッシュが一致する場合だけ復元時に取り除きます。

ロックファイルが残った場合は、別の updater が動いていないことを確認してから扱ってください。未完了のバックアップがあれば先に復元します。ロックや記録を無条件に消して再実行しないでください。

## 検証と実行中セッション

同期に成功すると、バックアップの `manifest.json` に更新した担当の設定が残ります。
`source_model` は原本の値、`installed_model` は端末に書いた後で読み戻した値です。モデルを指定していない場合は `null` です。

次にその担当を使った通常レビューで、担当名・実行モデル・根拠の実行IDを既存のレビュー記録に一度残します。
対応する `manifest.json` があれば、`installed_model` と違っていた場合はその差も記します。
担当に結び付く実行情報でモデル名を確かめられないときは、`unknown` と理由を記します。同期の確認だけを目的としたレビュー起動は不要です。

```bash
cd /home/shigeki/projects/my-claude-agents
python3 -B -m unittest discover -s tests -p 'test_sync_codex_desktop.py' -v
```

テストは一時フォルダーだけを使います。独自定義保持、繰り返し時 no-op、権限差分、重複名、壊れた TOML・参照、リンク逸脱、同時変更、バックアップ、失敗時の復元を確認します。並列CRの入口、原本参照、手編集保護、追加ファイルの復元も確認します。

スクリプトは Codex や WSL を再起動せず、テスト・レビュー・モデル呼び出しも実行しません。ファイルの導入成功は、既存セッションの再読込成功とは別です。更新後は新しいタスクで使用状況を確認してください。アプリの版ごとの reload 動作や再起動の要否は、このツールでは保証しません。
