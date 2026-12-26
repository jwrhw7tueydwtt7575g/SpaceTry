"""Regression for the optional planar observation contract and fixed evaluation split."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from examples.track_evaluation import DEVELOPMENT, EVALUATION, run
from spaceforge_mvp.mission.tracks import Detection, TrackBank


def test_track_observation():
    bank = TrackBank()
    d = Detection("a", 0, (3, 4), (-3, -4))
    initial = bank.observe(0, [d])
    assert initial.shape == (8, 6)
    assert initial[0] == pytest.approx([5, math.atan2(4, 3), -5, 0, 0, 1])
    assert not initial[1:].any()
    held = bank.observe(1, [], {"a", "unseen"})
    assert held[0] == pytest.approx([5, math.atan2(4, 3), -5, 1, 1, 1])
    assert not held[1:].any()
    assert bank.observe(2, [d])[0, 3] == 2
    assert not bank.observe(2.01, []).any()


def test_invalid_track_inputs_and_order():
    bank = TrackBank()
    for value in (True, np.nan, np.inf, -np.inf):
        with pytest.raises(ValueError):
            Detection("a", 0, (value, 1), (0, 0))
        with pytest.raises(ValueError):
            bank.observe(value, [])
    d = Detection("a", 1, (0, 0), (0, 0))
    for now, batch, hidden in [(0, [d], set()), (1, [d, d], set()), (1, [d], {"a"})]:
        with pytest.raises(ValueError):
            bank.observe(now, batch, hidden)
    tracks = bank.observe(
        1, [Detection(str(i), 1, (i, 0), (0, 0)) for i in reversed(range(10))]
    )
    assert np.array_equal(tracks[:, 0], np.arange(8))
    assert np.isfinite(tracks).all()
    with pytest.raises(ValueError):
        bank.observe(1, [])


def test_frozen_track_evaluation():
    assert set(DEVELOPMENT).isdisjoint(EVALUATION)
    assert len(set(EVALUATION)) == 8
    saved = (
        Path(__file__).resolve().parents[2] / "docs/benchmarks/track_evaluation.json"
    )
    report = run()
    assert json.loads(json.dumps(report)) == json.loads(saved.read_text())
    for row in report["rows"]:
        assert row["recovery_s"] is None
        assert (
            row["alarms"]
            == row["true_alarms"] + row["false_alarms"] + row["censored_alarms"]
        )
        assert row["impacts"] == row["true_alarms"] + row["missed_impacts"]
