"""Tests for claims.py: priority, expiry, deterministic ties, atomic writes."""

from __future__ import annotations

import time

import claims
import pytest


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(claims, "STATE", tmp_path)
    monkeypatch.setattr(claims, "CLAIMS", tmp_path / "claims")


def test_no_claims_means_no_winner():
    assert claims.winner() is None


def test_highest_priority_wins():
    claims.claim("clock", "clock", 30, 60)
    claims.claim("gamecast", "gamecast", 100, 60)
    claims.claim("countdown", "countdown", 80, 60)
    assert claims.winner().name == "gamecast"


def test_expired_claim_is_dropped_and_loses():
    claims.claim("gamecast", "gamecast", 100, ttl_s=-1)
    claims.claim("countdown", "countdown", 80, 60)
    assert claims.winner().name == "countdown"
    assert not (claims.CLAIMS / "gamecast.json").exists()


def test_ttl_is_renewable():
    claims.claim("countdown", "countdown", 80, 60)
    first = claims.load()[0].expires_at
    time.sleep(1.01)
    claims.claim("countdown", "countdown", 80, 60)
    assert claims.load()[0].expires_at > first
    assert len(claims.load()) == 1


def test_tie_breaks_on_longer_life_then_name():
    claims.claim("alpha", "alpha", 100, 120)
    claims.claim("beta", "beta", 100, 60)
    assert claims.winner().name == "alpha"


def test_withdraw_removes_claim():
    claims.claim("gamecast", "gamecast", 100, 60)
    claims.withdraw("gamecast")
    assert claims.winner() is None
    claims.withdraw("gamecast")  # idempotent


def test_corrupt_claim_file_is_ignored_and_removed():
    claims.CLAIMS.mkdir(parents=True)
    (claims.CLAIMS / "junk.json").write_text("{not json")
    claims.claim("clock", "clock", 30, 60)
    assert claims.winner().name == "clock"
    assert not (claims.CLAIMS / "junk.json").exists()


def test_idle_service_lapses_to_fallback():
    """A live claim plus one that stopped renewing: the live one wins."""
    claims.claim("dead", "dead", 200, ttl_s=-5)
    claims.claim("countdown", "countdown", 80, 60)
    assert claims.winner().name == "countdown"
