"""Down-sampling and retention.

Raw samples (every ~10 s, kept 48 h) are aggregated into per-minute buckets,
those into 5-minute buckets, those into hourly buckets, for the fixed list of
charted metrics in `store.METRICS`. A bucket keeps avg/min/max/n so a peak
that lasted seconds is still visible a month later.

Two kinds of metric (`Metric.kind`):

* "avg"  - `avg` is the mean of the samples, weighted by `n` when buckets are
           merged; min/max are the extremes of the samples.
* "sum"  - traffic bytes. `avg` holds the SUM of the samples in the bucket (a
           bucket of bytes is a total, not an average), min/max the smallest
           and largest per-sample value; merging buckets adds the sums.

It is idempotent: each pass re-aggregates the last two buckets of every
resolution as well as the new ones, upserting by primary key, so a late sample
is picked up and nothing is ever counted twice. How far each resolution has got
is kept in `mon_rollup_state`; a bucket is only rolled once it is finished,
and a coarser resolution only reads buckets the finer one has finished.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from backend.services.monitoring import store

# A bucket is "finished" this many seconds after it ends, so beats that were
# in flight can still land in it.
GRACE_S = 30
OVERLAP_BUCKETS = 2

_BUCKET = "(CAST(strftime('%s', ts) AS INTEGER) / {w}) * {w}"
_STAMP = "strftime('%Y-%m-%dT%H:%M:%SZ', b, 'unixepoch')"
_SUM_METRICS = ", ".join(f"'{m.name}'" for m in store.METRICS if m.kind == "sum")


def _floor(moment: datetime, width: int) -> datetime:
    seconds = int(moment.timestamp())
    return datetime.fromtimestamp(seconds - seconds % width, tz=timezone.utc)


def _watermark(conn: sqlite3.Connection, res: int) -> datetime | None:
    row = conn.execute("SELECT watermark FROM mon_rollup_state WHERE res = ?", (res,)).fetchone()
    return store.parse_iso(row["watermark"]) if row else None


def _set_watermark(conn: sqlite3.Connection, res: int, moment: datetime) -> None:
    conn.execute(
        "INSERT INTO mon_rollup_state (res, watermark) VALUES (?, ?)"
        " ON CONFLICT(res) DO UPDATE SET watermark = excluded.watermark",
        (res, store.iso(moment)),
    )


def watermarks(conn: sqlite3.Connection) -> dict[int, datetime | None]:
    return {res: _watermark(conn, res) for res in store.RESOLUTIONS}


def _raw_to_minutes(conn: sqlite3.Connection, start: datetime, end: datetime) -> int:
    rows = 0
    bucket = _BUCKET.format(w=60)
    for m in store.METRICS:
        agg = "SUM(v)" if m.kind == "sum" else "AVG(v)"
        rows += conn.execute(
            f"INSERT OR REPLACE INTO mon_rollup (server_id, res, ts, metric, avg, min, max, n)"
            f" SELECT server_id, 60, {_STAMP}, ?, {agg}, MIN(v), MAX(v), COUNT(v) FROM ("
            f"  SELECT server_id, {bucket} AS b, {m.expr} AS v FROM mon_samples WHERE ts >= ? AND ts < ?"
            f") WHERE v IS NOT NULL GROUP BY server_id, b",
            (m.name, store.iso(start), store.iso(end)),
        ).rowcount
    return rows


def _merge_up(conn: sqlite3.Connection, src: int, dst: int, start: datetime, end: datetime) -> int:
    bucket = _BUCKET.format(w=dst)
    return conn.execute(
        f"INSERT OR REPLACE INTO mon_rollup (server_id, res, ts, metric, avg, min, max, n)"
        f" SELECT server_id, {dst}, {_STAMP}, metric,"
        f"  CASE WHEN metric IN ({_SUM_METRICS}) THEN SUM(avg) ELSE SUM(avg * n) * 1.0 / SUM(n) END,"
        f"  MIN(min), MAX(max), SUM(n) FROM ("
        f"  SELECT server_id, metric, avg, min, max, n, {bucket} AS b FROM mon_rollup"
        f"  WHERE res = ? AND ts >= ? AND ts < ?"
        f" ) GROUP BY server_id, metric, b",
        (src, store.iso(start), store.iso(end)),
    ).rowcount


def roll_up(conn: sqlite3.Connection, at: datetime) -> dict[int, int]:
    """Aggregate everything that has finished since the last pass."""
    done: dict[int, int] = {}

    # raw -> 1 minute
    until = _floor(at - timedelta(seconds=GRACE_S), 60)
    mark = _watermark(conn, 60)
    if mark is None:
        first = conn.execute("SELECT MIN(ts) FROM mon_samples").fetchone()[0]
        start = _floor(store.parse_iso(first), 60) if first else None
    else:
        start = mark - timedelta(seconds=OVERLAP_BUCKETS * 60)
    if start is not None and start < until:
        done[60] = _raw_to_minutes(conn, start, until)
        _set_watermark(conn, 60, until)
        conn.commit()

    # each coarser resolution reads only what the finer one has finished
    for src, dst in ((60, 300), (300, 3600)):
        finer = _watermark(conn, src)
        if finer is None:
            continue
        until = _floor(finer, dst)
        mark = _watermark(conn, dst)
        if mark is None:
            first = conn.execute("SELECT MIN(ts) FROM mon_rollup WHERE res = ?", (src,)).fetchone()[0]
            start = _floor(store.parse_iso(first), dst) if first else None
        else:
            start = mark - timedelta(seconds=OVERLAP_BUCKETS * dst)
        if start is not None and start < until:
            done[dst] = _merge_up(conn, src, dst, start, until)
            _set_watermark(conn, dst, until)
            conn.commit()
    return done


def prune(conn: sqlite3.Connection, at: datetime, cfg: dict | None = None,
          batch: int | None = None) -> dict[str, int]:
    """Apply the retention settings, at most `batch` rows per DELETE."""
    cfg = cfg or store.settings()["retention"]
    removed: dict[str, int] = {}
    statements = 0

    def run(label: str, table: str, where: str, params: tuple) -> None:
        nonlocal statements
        n, s = store.delete_in_batches(conn, table, where, params, batch)
        removed[label] = removed.get(label, 0) + n
        statements += s

    run("mon_samples", "mon_samples", "ts < ?",
        (store.iso(at - timedelta(seconds=store.retention_seconds(0, cfg))),))
    for res in store.RESOLUTIONS:
        run(f"mon_rollup_{res}", "mon_rollup", "res = ? AND ts < ?",
            (res, store.iso(at - timedelta(seconds=store.retention_seconds(res, cfg)))))
    run("mon_proc_samples", "mon_proc_samples", "ts < ?",
        (store.iso(at - timedelta(days=cfg["procs_days"])),))
    run("mon_events", "mon_events", "resolved_at IS NOT NULL AND started_at < ?",
        (store.iso(at - timedelta(days=cfg["events_days"])),))
    run("mon_commands", "mon_commands", "status NOT IN ('pending', 'delivered') AND requested_at < ?",
        (store.iso(at - timedelta(days=cfg["commands_days"])),))
    run("mon_silences", "mon_silences", "ends_at < ?", (store.iso(at - timedelta(days=7)),))
    removed["statements"] = statements
    return removed
