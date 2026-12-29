# ADR 0001: 技術スタック

- Status: Accepted
- Date: 2026-12-29

## Context

Notion 設計書の暫定案は React + TypeScript + Vite / Python + FastAPI / SQLite / Mutagen / uv / pnpm。
開発者の主言語は TypeScript で、全 TypeScript（Node 24 + `node:sqlite` + music-metadata）案、Electron 案も比較した。

## Decision

設計書どおり **Python + FastAPI（バックエンド）+ React + TypeScript + Vite（フロントエンド, Phase 2〜）** を採用する。

- Python 3.12+（ローカルは 3.14）、パッケージ管理 uv、lint/format ruff、型 mypy strict、テスト pytest
- DB は標準ライブラリ `sqlite3`（ORM なし）。スキーマが小さく、SQL を 1 モジュールに集約すれば十分なため
- CLI は標準ライブラリ `argparse`
- タグ読み取りの Mutagen は Phase 4 で導入（Phase 1 はファイル内容を読まない）

## Rationale

- Mutagen は音声タグ（ID3 / MP4 / AIFF chunk）読み取りの実績が厚く、Phase 4・6 で効く
- ファイルシステム操作・ハッシュ・バックアップ検証のスクリプトを Python で書くのは保守しやすい
- フロントエンドは TypeScript なので、ポートフォリオとしてフルスタックを示せる
- 依存を最小にし、監査対象を減らす

## Consequences

- 2 言語構成になる。API のスキーマ共有は Phase 2 で FastAPI の OpenAPI から TS 型を生成して解決する
- uv を Homebrew で導入（0.14.0）
