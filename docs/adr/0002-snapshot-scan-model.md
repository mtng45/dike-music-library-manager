# ADR 0002: スキャン結果をスナップショット追記型で保存する

- Status: Accepted
- Date: 2026-12-29

## Context

SSD は USB 接続、NAS は SMB であり、未接続・途中切断が日常的に起こる。
「最新状態」テーブルを上書きする方式では、失敗したスキャンで観測結果が欠け、欠損が「ファイル消失」に見える。

## Decision

- 実行ごとに `scan_runs` を作り、`scan_entries` にその時点の全エントリを保存する。
- 状態は `running / completed / failed / aborted`。集計・比較には最新の `completed` だけを使う。
- 開始時と終了時に preflight を行い、どちらかが NG なら `failed`。
- ルート直下が読めない場合も `failed`。サブディレクトリのエラーは記録して継続（`completed`）。

## Consequences

- 行数は実行回数に比例して増える（2 万 × N）。間引き（直近 N 件 + 月次保持など）を後で設計する。
- 2 つの completed スナップショットの差分で「追加・変更・消失候補」を安全に出せる（Phase 2）。
