"""Tests for graph.py — time decay and weight computation."""

from datetime import datetime, timedelta, timezone

from agentwiki.graph import decay


class TestDecay:
    def test_recent_event_near_one(self):
        now = datetime.now(timezone.utc).isoformat()
        d = decay(now, half_life_days=30)
        assert 0.99 <= d <= 1.0

    def test_30_day_old_event_near_half(self):
        then = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        d = decay(then, half_life_days=30)
        assert 0.49 <= d <= 0.51

    def test_60_day_old_event_near_quarter(self):
        then = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
        d = decay(then, half_life_days=30)
        assert 0.24 <= d <= 0.26

    def test_decay_bounded_0_to_1(self):
        for days in [0, 1, 7, 30, 90, 365]:
            then = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            d = decay(then, half_life_days=30)
            assert 0.0 <= d <= 1.0, f"Decay out of bounds for {days} days: {d}"

    def test_invalid_timestamp_returns_zero(self):
        d = decay("not-a-timestamp", half_life_days=30)
        assert d == 0.0

    def test_empty_timestamp_returns_zero(self):
        d = decay("", half_life_days=30)
        assert d == 0.0

    def test_half_life_sensitivity(self):
        """Shorter half-life means faster decay."""
        then = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
        d_short = decay(then, half_life_days=15)  # half-life = 15d → d ≈ 0.5
        d_long = decay(then, half_life_days=30)  # half-life = 30d → d ≈ 0.71
        assert d_short < d_long

    def test_z_suffix_iso_format(self):
        """Handle ISO timestamps with Z suffix (UTC)."""
        then_z = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        d = decay(then_z, half_life_days=30)
        assert 0.49 <= d <= 0.51

    def test_future_timestamp_returns_one(self):
        """Future timestamps (days < 0) must return 1.0, not > 1.0."""
        future = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat()
        d = decay(future, half_life_days=30)
        assert d == 1.0

    def test_decay_never_exceeds_one(self):
        """Guarantee [0, 1] contract even for edge-case timestamps."""
        future = (datetime.now(timezone.utc) + timedelta(days=1000)).isoformat()
        d = decay(future, half_life_days=1)
        assert 0.0 <= d <= 1.0
