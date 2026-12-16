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

import math
import sqlite3
import time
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


def _same_number(left, right) -> bool:
    if left is None or right is None:
        return left is right
    return math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-8)


def _verified_window(conn: sqlite3.Connection, src: int, dst: int, start: str, end: str) -> bool:
    """Verify complete source buckets against the next resolution before deleting.

    Watermarks alone cannot establish coverage for late or backfilled samples.
    The caller holds a transaction across verification and deletion.
    """
    target = {
        (row[0], row[1], row[2]): tuple(row[3:])
        for row in conn.execute(
            "SELECT server_id, ts, metric, avg, min, max, n FROM mon_rollup"
            " WHERE res = ? AND ts >= ? AND ts < ?", (dst, start, end)
        )
    }
    bucket = _BUCKET.format(w=dst)
    if src == 0:
        columns = []
        for metric in store.METRICS:
            aggregate = "SUM" if metric.kind == "sum" else "AVG"
            expr = metric.expr
            columns.extend((f"{aggregate}({expr})", f"MIN({expr})",
                            f"MAX({expr})", f"COUNT({expr})"))
        query = (
            f"SELECT server_id, {bucket}, {', '.join(columns)} FROM mon_samples"
            " WHERE ts >= ? AND ts < ? GROUP BY server_id, 2"
        )
        for row in conn.execute(query, (start, end)):
            stamp = store.iso(datetime.fromtimestamp(row[1], tz=timezone.utc))
            for index, metric in enumerate(store.METRICS):
                offset = 2 + index * 4
                expected = tuple(row[offset:offset + 4])
                if not expected[3]:
                    continue
                actual = target.get((row[0], stamp, metric.name))
                if actual is None or actual[3] != expected[3]:
                    return False
                if not all(_same_number(a, b) for a, b in zip(actual[:3], expected[:3])):
                    return False
        return True

    query = (
        f"SELECT server_id, {bucket} AS b, metric,"
        f" CASE WHEN metric IN ({_SUM_METRICS}) THEN SUM(avg)"
        " ELSE SUM(avg * n) * 1.0 / SUM(n) END, MIN(min), MAX(max), SUM(n)"
        " FROM mon_rollup WHERE res = ? AND ts >= ? AND ts < ?"
        " GROUP BY server_id, b, metric"
    )
    for row in conn.execute(query, (src, start, end)):
        stamp = store.iso(datetime.fromtimestamp(row[1], tz=timezone.utc))
        actual = target.get((row[0], stamp, row[2]))
        if actual is None or actual[3] != row[6]:
            return False
        if not all(_same_number(a, b) for a, b in zip(actual[:3], row[3:6])):
            return False
    return True


def _retire_covered(conn: sqlite3.Connection, src: int, dst: int, cutoff: datetime,
                    dry_run: bool = False) -> dict[str, int]:
    """Retire whole destination buckets in short transactions.

    Keep the overlap used by roll_up intact, since it may still reaggregate
    those buckets. Skip uncovered windows so an interrupted rollup cannot
    cause irreversible loss.
    """
    table = "mon_samples" if src == 0 else "mon_rollup"
    condition = "" if src == 0 else " AND res = ?"
    resolution = () if src == 0 else (src,)
    eligible_cutoff = store.iso(_floor(cutoff, dst))
    eligible = conn.execute(
        f"SELECT COUNT(*) FROM {table} WHERE ts < ?{condition}",
        (eligible_cutoff, *resolution),
    ).fetchone()[0]
    mark = _watermark(conn, dst)
    if mark is None:
        return {"eligible": eligible, "covered": 0, "blocked": eligible, "deleted": 0}
    cutoff = min(cutoff, mark - timedelta(seconds=OVERLAP_BUCKETS * dst))
    cutoff = _floor(cutoff, dst)
    end_limit = store.iso(cutoff)
    totals = {"eligible": eligible, "covered": 0, "blocked": 0, "deleted": 0}
    cursor = None
    while True:
        lower = " AND ts >= ?" if cursor else ""
        params = (end_limit, *resolution, *((cursor,) if cursor else ()))
        first = conn.execute(
            f"SELECT MIN(ts) FROM {table} WHERE ts < ?{condition}{lower}", params
        ).fetchone()[0]
        if first is None:
            totals["blocked"] = max(0, totals["eligible"] - totals["covered"])
            return totals
        moment = store.parse_iso(first)
        if moment is None:
            raise ValueError("Invalid monitoring timestamp")
        width = max(dst, 300)
        start = _floor(moment, width)
        end = min(start + timedelta(seconds=width), cutoff)
        start_text, end_text = store.iso(start), store.iso(end)
        cursor = end_text
        # Windows align with destination buckets so a bucket is never split.
        params = (start_text, end_text, *resolution)
        try:
            conn.execute("SAVEPOINT retention_preview" if dry_run else "BEGIN IMMEDIATE")
            count = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE ts >= ? AND ts < ?{condition}", params
            ).fetchone()[0]
            if _verified_window(conn, src, dst, start_text, end_text):
                totals["covered"] += count
                if not dry_run:
                    deleted = conn.execute(
                        f"DELETE FROM {table} WHERE ts >= ? AND ts < ?{condition}", params
                    ).rowcount
                    totals["deleted"] += deleted
            if dry_run:
                conn.execute("RELEASE retention_preview")
            else:
                conn.commit()
        except Exception:
            if dry_run:
                conn.execute("ROLLBACK TO retention_preview")
                conn.execute("RELEASE retention_preview")
            else:
                conn.rollback()
            raise
        if not dry_run:
            time.sleep(0.01)


def retention_report(conn: sqlite3.Connection, at: datetime, cfg: dict | None = None) -> dict:
    """Read-only preview of monitoring retention, without modifying settings."""
    cfg = cfg or store.settings()["retention"]
    report = {}
    for src, dst in ((0, 60), (60, 300), (300, 3600)):
        cutoff = at - timedelta(seconds=store.retention_seconds(src, cfg))
        report[f"{src}_to_{dst}"] = _retire_covered(conn, src, dst, cutoff, dry_run=True)
    return report


def prune(conn: sqlite3.Connection, at: datetime, cfg: dict | None = None,
          batch: int | None = None) -> dict[str, int]:
    """Apply retention in verified windows and batch other table deletions."""
    cfg = cfg or store.settings()["retention"]
    removed: dict[str, int] = {}
    statements = 0

    def run(label: str, table: str, where: str, params: tuple) -> None:
        nonlocal statements
        n, s = store.delete_in_batches(conn, table, where, params, batch)
        removed[label] = removed.get(label, 0) + n
        statements += s

    if cfg.get("verify_rollups_before_pruning"):
        for src, dst in ((0, 60), (60, 300), (300, 3600)):
            cutoff = at - timedelta(seconds=store.retention_seconds(src, cfg))
            result = _retire_covered(conn, src, dst, cutoff)
            label = "mon_samples" if src == 0 else f"mon_rollup_{src}"
            removed[label] = result["deleted"]
            removed[f"{label}_blocked"] = result["blocked"]
    else:
        # Deploy the read-only preview ahead of changing a running fleet's policy.
        run("mon_samples", "mon_samples", "ts < ?",
            (store.iso(at - timedelta(seconds=store.retention_seconds(0, cfg))),))
        for res in (60, 300):
            run(f"mon_rollup_{res}", "mon_rollup", "res = ? AND ts < ?",
                (res, store.iso(at - timedelta(seconds=store.retention_seconds(res, cfg)))))
    run("mon_rollup_3600", "mon_rollup", "res = ? AND ts < ?",
        (3600, store.iso(at - timedelta(seconds=store.retention_seconds(3600, cfg)))))
    run("mon_proc_samples", "mon_proc_samples", "ts < ?",
        (store.iso(at - timedelta(days=cfg["procs_days"])),))
    run("mon_events", "mon_events", "resolved_at IS NOT NULL AND started_at < ?",
        (store.iso(at - timedelta(days=cfg["events_days"])),))
    run("mon_commands", "mon_commands", "status NOT IN ('pending', 'delivered') AND requested_at < ?",
        (store.iso(at - timedelta(days=cfg["commands_days"])),))
    run("mon_silences", "mon_silences", "ends_at < ?", (store.iso(at - timedelta(days=7)),))
    removed["statements"] = statements
    return removed
