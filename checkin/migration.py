"""Copy the retired check-in database once, without changing its source."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3


def copy_legacy_database(source: Path, target: Path):
    if target.exists() or not source.is_file():
        return
    if source.stat().st_size > 100_000_000:
        raise RuntimeError("舊簽到資料超過 100 MB，請先確認備份方式")
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = target.with_name("checkin.before-migration.sqlite3")
    staging = target.with_name("checkin.migrating.sqlite3")
    with closing(sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)) as src:
        tables = [r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        count = sum(src.execute('SELECT count(*) FROM "' + t.replace('"', '""') + '"').fetchone()[0] for t in tables)
        if count > 100_000:
            raise RuntimeError("舊簽到資料超過 100,000 筆，請先確認備份方式")
        if not backup.exists():
            with closing(sqlite3.connect(backup)) as dst:
                src.backup(dst)
        with closing(sqlite3.connect(staging)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("簽到資料複製完整性檢查失敗")
    staging.rename(target)


def snapshot_digest(snapshot):
    data = {k: v for k, v in snapshot.items() if isinstance(v, list)}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
