"""タイムラインの 0 件区間の補完（fill_timeline_gaps）のテスト（修正 spec 5.03 / T2・T3）."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from hypothesis import given, settings
from hypothesis import strategies as st

from honeywatch.db.repositories import attack as attack_module
from honeywatch.db.repositories.attack import _MONTH_SENTINEL, fill_timeline_gaps

JST = ZoneInfo("Asia/Tokyo")


def _row(ts: datetime, total: int, ssh: int = 0) -> dict[str, object]:
    return {"timestamp": ts, "total": total, "ssh": ssh, "http": total - ssh}


def test_fills_hourly_gaps_with_zero() -> None:
    rows = [_row(datetime(2026, 1, 1, 1, tzinfo=UTC), 3, 1)]
    since = datetime(2026, 1, 1, 0, 30, tzinfo=UTC)
    until = datetime(2026, 1, 1, 3, 10, tzinfo=UTC)

    result = fill_timeline_gaps(rows, since, until, 60)

    assert [(r["timestamp"].hour, r["total"]) for r in result] == [  # type: ignore[attr-defined]
        (0, 0),
        (1, 3),
        (2, 0),
        (3, 0),
    ]
    assert result[1]["ssh"] == 1
    assert result[1]["http"] == 2


def test_all_period_starts_at_oldest_bucket_and_empty_when_no_rows() -> None:
    until = datetime(2026, 4, 15, tzinfo=UTC)
    assert fill_timeline_gaps([], None, until, _MONTH_SENTINEL) == []

    rows = [_row(datetime(2026, 1, 1, tzinfo=JST), 2)]
    result = fill_timeline_gaps(rows, None, until, _MONTH_SENTINEL)

    assert [(r["timestamp"].astimezone(JST).month, r["total"]) for r in result] == [  # type: ignore[attr-defined]
        (1, 2),
        (2, 0),
        (3, 0),
        (4, 0),
    ]


def test_month_buckets_start_at_japan_midnight_across_year_end() -> None:
    since = datetime(2025, 11, 20, tzinfo=UTC)
    until = datetime(2026, 1, 31, 16, 0, tzinfo=UTC)  # 2/1 01:00 JST

    result = fill_timeline_gaps([], since, until, _MONTH_SENTINEL)

    assert [r["timestamp"] for r in result] == [
        datetime(2025, 11, 1, tzinfo=JST),
        datetime(2025, 12, 1, tzinfo=JST),
        datetime(2026, 1, 1, tzinfo=JST),
        datetime(2026, 2, 1, tzinfo=JST),
    ]


def test_returns_rows_unchanged_when_bucket_limit_exceeded(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(attack_module, "MAX_TIMELINE_BUCKETS", 3)
    rows = [_row(datetime(2026, 1, 1, 5, tzinfo=UTC), 1)]
    since = datetime(2026, 1, 1, tzinfo=UTC)
    until = datetime(2026, 1, 1, 10, tzinfo=UTC)

    assert fill_timeline_gaps(rows, since, until, 60) is rows


@settings(max_examples=50, deadline=None)
@given(
    interval=st.sampled_from([5, 15, 60]),
    offsets=st.lists(st.integers(min_value=0, max_value=6 * 60 - 1), max_size=20),
    since_minute=st.integers(min_value=0, max_value=59),
)
def test_property_buckets_are_contiguous_and_totals_preserved(
    interval: int, offsets: list[int], since_minute: int
) -> None:
    """区間は since〜until を隙間なく等間隔で覆い、件数の合計は集計結果と一致する."""
    since = datetime(2026, 1, 1, 0, since_minute, tzinfo=UTC)
    until = since + timedelta(hours=6)
    counts: dict[datetime, int] = {}
    for offset in offsets:
        bucket = attack_module._bucket_start(since + timedelta(minutes=offset), interval)
        counts[bucket] = counts.get(bucket, 0) + 1
    rows = [_row(ts, n) for ts, n in sorted(counts.items())]

    result = fill_timeline_gaps(rows, since, until, interval)

    stamps = [r["timestamp"] for r in result]
    step = timedelta(minutes=interval)
    assert all(b - a == step for a, b in zip(stamps, stamps[1:], strict=False))
    assert stamps[0] <= since < stamps[0] + step  # type: ignore[operator]
    assert stamps[-1] <= until < stamps[-1] + step  # type: ignore[operator]
    assert sum(r["total"] for r in result) == len(offsets)  # type: ignore[misc]
