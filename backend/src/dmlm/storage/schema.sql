-- DMLM schema v1
-- 方針: スキャン結果は「スキャン実行ごとのスナップショット」として追記する。
-- 最新状態を上書きする設計にしないのは、失敗・中断したスキャンで
-- 既存の観測結果を壊さない（= 未接続を消失と扱わない）ため。

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
  version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS roots (
  id         INTEGER PRIMARY KEY,
  label      TEXT NOT NULL UNIQUE,
  path       TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_runs (
  id            INTEGER PRIMARY KEY,
  root_id       INTEGER NOT NULL REFERENCES roots(id),
  root_path     TEXT NOT NULL,           -- 実行時点のパス（roots.path が後で変わっても追跡できる）
  started_at    TEXT NOT NULL,
  finished_at   TEXT,
  -- running: 実行中 / completed: 正常完了（比較に使えるのはこれだけ）
  -- failed: 事前確認失敗・途中失敗 / aborted: プロセス終了等で running のまま残ったもの
  status        TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed', 'aborted')),
  error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_scan_runs_root ON scan_runs(root_id, status, id);

CREATE TABLE IF NOT EXISTS scan_entries (
  scan_id   INTEGER NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
  rel_path  TEXT NOT NULL,
  kind      TEXT NOT NULL CHECK (kind IN ('audio', 'other', 'excluded')),
  reason    TEXT,
  extension TEXT NOT NULL,
  size      INTEGER NOT NULL,
  mtime_ns  INTEGER NOT NULL,
  is_dir    INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (scan_id, rel_path)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS scan_errors (
  id       INTEGER PRIMARY KEY,
  scan_id  INTEGER NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
  rel_path TEXT NOT NULL,
  errno    INTEGER,
  message  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scan_errors_scan ON scan_errors(scan_id);
