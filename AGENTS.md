# AGENTS.md — AI エージェント向け作業ルール

このリポジトリで作業する AI エージェント（Claude Code, Codex, ChatGPT 等）は、作業前に必ず本書を読むこと。

## 情報の正本

| 種類 | 正本 |
|---|---|
| 仕様・意思決定・進捗・未解決事項 | Notion「DIKE Music Library Manager — Project Design & AI Handoff」 |
| コード・テスト・変更履歴 | この Git リポジトリ |
| 設計の詳細・ADR | `docs/`（Notion には要約とリンクのみ） |

- 重要な決定は Notion の既存設計書の Decision log に追記する。**重複ページを作らない**。
- Notion に接続できない場合は作業を止めずに、その旨をユーザーに報告する。
- Notion・Git に秘密情報・認証情報・会話ログ全文・実ライブラリのパス一覧を保存しない。

## 絶対に守ること（安全要件）

1. 実音源ファイル（SSD / NAS）に対して **コピー・削除・移動・改名・上書き・タグ変更をしない**。
   ユーザーの明示的な承認があるまで、Phase 2 以降の書き込み機能も実データでは実行しない。
2. `rsync --delete` は使わない。バックアップはドライラン → 差分提示 → 明示承認の順でのみ実行する。
3. Apple Music / rekordbox の DB を直接書き換えない。
4. SQLite を NAS や `/Volumes` 配下に置かない（`config.validate_db_path` が拒否する）。
5. 実データへのスキャンも、ユーザーが明示的に許可したときだけ行う。テストは `tmp_path` の fixture で行う。
6. 音源ファイル・実 DB・ログをコミットしない（`.gitignore` で防いでいるが、`git add -A` 前に確認する）。

## 開発コマンド

```sh
cd backend
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest --cov=dmlm
```

PR / コミット前に上記がすべて通ること。

## コード規約

- Python 3.12+、mypy strict、ruff。
- 副作用を局所化する: ルールは純粋関数（`scanner/rules.py`）、I/O は `walker.py` と `storage/db.py` に閉じ込める。
- 依存（時計・preflight・walker）は引数で注入し、テストで差し替える。
- コメントは「何を」より「なぜ」を書く。日本語可。
- 新しい書き込み系の処理を追加するときは、`tests/test_readonly.py` 相当の保証テストを必ず追加する。
- 新しい API エンドポイントは Phase 1 では GET のみ（`test_api_has_no_write_endpoints`）。

## 作業の進め方

1. Notion 設計書と本書を読む → 2. 該当 Phase の範囲を確認 → 3. テストから書く
→ 4. 実装 → 5. lint / type / test → 6. `docs/` と Notion を更新 → 7. ユーザーに結果・未解決事項・次の作業を報告。

複数の実装アプローチがある場合は、選択肢と理由を提示してユーザーに選んでもらう。
