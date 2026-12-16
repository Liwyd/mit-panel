"""Down-sampling (peaks kept, sums added, idempotent) and retention (batched)."""

from datetime import datetime, timedelta, timezone

import pytest

from backend.services.monitoring import rollup, store
from tests.mon_support import insert_samples, rows

T0 = datetime(2026, 12, 12, 8, 0, 0, tzinfo=timezone.utc)


def roll(at):
    with store.connect() as conn:
        return rollup.roll_up(conn, at)


def bucket(res, ts, metric, server_id=1):
    found = rows("mon_rollup", "server_id = ? AND res = ? AND ts = ? AND metric = ?",
                 (server_id, res, store.iso(ts), metric))
    return found[0] if found else None


def test_a_minute_bucket_keeps_avg_min_max_and_count(mon):
    values = [10, 10, 10, 10, 10, 90]
    insert_samples(1, T0, 6, cpu=lambda i: values[i], mem_total=1000, mem_avail=400)
    roll(T0 + timedelta(minutes=2))
    cpu = bucket(60, T0, "cpu")
    assert (cpu["avg"], cpu["min"], cpu["max"], cpu["n"]) == (pytest.approx(140 / 6), 10, 90, 6)
    # a derived metric is computed from the columns, not read from one
    assert bucket(60, T0, "mem_used_pct")["avg"] == 60


def test_traffic_bytes_are_summed_not_averaged(mon):
    insert_samples(1, T0, 6, net_rx_bytes=lambda i: 100 * (i + 1), net_tx_bytes=50)
    roll(T0 + timedelta(minutes=2))
    rx = bucket(60, T0, "net_rx_bytes")
    assert rx["avg"] == 2100 and rx["min"] == 100 and rx["max"] == 600 and rx["n"] == 6
    assert bucket(60, T0, "net_tx_bytes")["avg"] == 300


def test_a_metric_with_no_values_has_no_bucket_instead_of_a_zero(mon):
    insert_samples(1, T0, 6, cpu=5)
    roll(T0 + timedelta(minutes=2))
    assert bucket(60, T0, "cpu") is not None
    assert bucket(60, T0, "load1") is None
    assert rows("mon_rollup", "metric = 'net_rx_bps'") == []


def test_a_minute_is_rolled_only_once_it_has_finished(mon):
    insert_samples(1, T0, 6, cpu=5)
    roll(T0 + timedelta(minutes=1, seconds=10))          # 10 s after the minute ended
    assert bucket(60, T0, "cpu") is None
    roll(T0 + timedelta(minutes=1, seconds=31))
    assert bucket(60, T0, "cpu") is not None


def test_rolling_twice_changes_nothing_and_a_late_sample_is_picked_up(mon):
    insert_samples(1, T0, 6, cpu=10)
    now = T0 + timedelta(minutes=3)
    roll(now)
    before = rows("mon_rollup")
    roll(now)
    assert rows("mon_rollup") == before
    insert_samples(1, T0 + timedelta(seconds=55), 1, cpu=70)       # arrives late, same minute
    roll(now + timedelta(minutes=1))
    cpu = bucket(60, T0, "cpu")
    assert cpu["n"] == 7 and cpu["max"] == 70


def test_five_minute_and_hour_buckets_merge_with_weights_and_keep_the_peaks(mon):
    # minute 0 has 6 samples at 10, minute 1 has 2 samples at 40 (one of them a 100 spike)
    insert_samples(1, T0, 6, cpu=10, net_rx_bytes=10)
    insert_samples(1, T0 + timedelta(minutes=1), 2, cpu=lambda i: [40, 100][i], net_rx_bytes=10)
    insert_samples(1, T0 + timedelta(minutes=7), 3, cpu=20, net_rx_bytes=10)
    roll(T0 + timedelta(hours=2))
    five = bucket(300, T0, "cpu")
    assert five["n"] == 8 and five["max"] == 100 and five["min"] == 10
    assert five["avg"] == pytest.approx((60 + 140) / 8)
    assert bucket(300, T0 + timedelta(minutes=5), "cpu")["avg"] == 20
    hour = bucket(3600, T0, "cpu")
    assert hour["n"] == 11 and hour["max"] == 100 and hour["min"] == 10
    assert hour["avg"] == pytest.approx((60 + 140 + 60) / 11)
    # the sum kind adds up through every level
    assert bucket(300, T0, "net_rx_bytes")["avg"] == 80
    assert bucket(3600, T0, "net_rx_bytes")["avg"] == 110


def test_the_coarser_levels_wait_for_the_finer_ones(mon):
    insert_samples(1, T0, 6, cpu=10)
    roll(T0 + timedelta(minutes=3))
    assert bucket(60, T0, "cpu") is not None
    assert bucket(300, T0, "cpu") is None               # the 5-minute bucket hasn't finished
    roll(T0 + timedelta(minutes=6))
    assert bucket(300, T0, "cpu") is not None


def test_servers_are_rolled_separately(mon):
    insert_samples(1, T0, 6, cpu=10)
    insert_samples(2, T0, 6, cpu=50)
    roll(T0 + timedelta(minutes=2))
    assert bucket(60, T0, "cpu", 1)["avg"] == 10 and bucket(60, T0, "cpu", 2)["avg"] == 50


# --- retention ---------------------------------------------------------------

def test_deletes_run_in_batches_of_at_most_the_batch_size(mon):
    insert_samples(1, T0 - timedelta(days=5), 12, cpu=1)
    insert_samples(1, T0, 3, cpu=1)
    with store.connect() as conn:
        deleted, statements = store.delete_in_batches(conn, "mon_samples", "ts < ?", (store.iso(T0 - timedelta(days=1)),), batch=5)
    assert (deleted, statements) == (12, 3)             # 5 + 5 + 2
    assert len(rows("mon_samples")) == 3


def test_prune_applies_each_tables_retention(mon):
    old, recent = T0 - timedelta(days=200), T0 - timedelta(hours=1)
    insert_samples(1, T0 - timedelta(hours=60), 4, cpu=1)       # raw: kept 48 h
    insert_samples(1, recent, 2, cpu=1)
    with store.connect() as conn:
        for res, age in ((60, 8), (300, 31), (3600, 91), (60, 6)):
            conn.execute("INSERT OR REPLACE INTO mon_rollup VALUES (1, ?, ?, 'cpu', 1, 1, 1, 1)",
                         (res, store.iso(T0 - timedelta(days=age))))
        conn.execute("INSERT INTO mon_proc_samples VALUES (1, ?, 'old', 1, 1)", (store.iso(T0 - timedelta(days=8)),))
        conn.execute("INSERT INTO mon_proc_samples VALUES (1, ?, 'new', 1, 1)", (store.iso(T0 - timedelta(days=1)),))
        for resolved in (store.iso(old), None):
            conn.execute(
                "INSERT INTO mon_events (server_id, kind, key, severity, title, started_at, updated_at, resolved_at)"
                " VALUES (1, 'cpu_high', ?, 'warning', 't', ?, ?, ?)", (str(resolved), store.iso(old), store.iso(old), resolved))
        for status in ("ok", "pending"):
            conn.execute("INSERT INTO mon_commands (server_id, type, requested_at, status) VALUES (1, 'reboot', ?, ?)",
                         (store.iso(old), status))
        conn.commit()
        cfg = {**store.settings()["retention"], "verify_rollups_before_pruning": True}
        removed = rollup.prune(conn, T0, cfg=cfg, batch=2)
    # Without verified successor buckets, old samples and fine rollups stay.
    assert removed["mon_samples"] == 0 and len(rows("mon_samples")) == 6
    assert removed["mon_samples_blocked"] == 4
    assert removed["mon_rollup_60"] == 0 and removed["mon_rollup_300"] == 0
    assert removed["mon_rollup_3600"] == 1
    assert sorted(r["res"] for r in rows("mon_rollup")) == [60, 60, 300]
    assert [p["name"] for p in rows("mon_proc_samples")] == ["new"]
    assert [e["resolved_at"] is None for e in rows("mon_events")] == [True]     # the open one stays
    assert [c["status"] for c in rows("mon_commands")] == ["pending"]


def test_retention_follows_the_settings(mon):
    from backend.utils import settings_store

    settings_store.update_monitoring_settings({"retention": {"raw_hours": 6}})
    insert_samples(1, T0 - timedelta(hours=7), 3, cpu=1)
    insert_samples(1, T0 - timedelta(hours=1), 3, cpu=1)
    roll(T0)
    with store.connect() as conn:
        rollup.prune(conn, T0)
    assert len(rows("mon_samples")) == 3


def test_retention_preview_and_prune_preserve_uncovered_late_samples(mon):
    old = T0 - timedelta(days=4)
    insert_samples(1, old, 6, cpu=10, net_rx_bytes=20)
    roll(T0)
    # A late sample outside the rolling overlap has not been aggregated.
    insert_samples(1, old + timedelta(seconds=55), 1, cpu=99, net_rx_bytes=30)
    with store.connect() as conn:
        preview = rollup.retention_report(conn, T0)
        assert preview["0_to_60"]["blocked"] == 7
        assert preview["0_to_60"]["deleted"] == 0
        cfg = {**store.settings()["retention"], "verify_rollups_before_pruning": True}
        result = rollup.prune(conn, T0, cfg=cfg)
        assert result["mon_samples"] == 0
    assert len(rows("mon_samples")) == 7


def test_retention_preview_and_prune_remove_only_verified_buckets(mon):
    old = T0 - timedelta(days=4)
    insert_samples(1, old, 6, cpu=10, net_rx_bytes=20)
    roll(T0)
    with store.connect() as conn:
        preview = rollup.retention_report(conn, T0)
        assert preview["0_to_60"]["covered"] == 6
        assert preview["0_to_60"]["deleted"] == 0
        cfg = {**store.settings()["retention"], "verify_rollups_before_pruning": True}
        result = rollup.prune(conn, T0, cfg=cfg)
        assert result["mon_samples"] == 6
    assert rows("mon_samples") == []
    assert bucket(3600, old, "cpu")["n"] == 6
