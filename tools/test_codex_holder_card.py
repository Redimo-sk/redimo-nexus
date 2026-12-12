# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Synthetic test. Pass the foundation directory from 61fcdc29."""

from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
from codex_holder_card import services


def main(foundation):
    sys.path.insert(0, str(foundation))
    from provider_limits_schema import valid_service

    cid = "10000000-0000-4000-8000-000000000001"
    other = "10000000-0000-4000-8000-000000000002"
    at = 1900000000
    month = dict(window_key="primary", used_percent=0, window_minutes=43200, resets_at=at + 90)
    odd = dict(window_key="secondary", used_percent=37, window_minutes=733, resets_at=at + 30)
    sample = ([month, odd], at)
    now = (at + 10) * 1000
    first, = services(cid, 7, sample, now, 120)
    second, = services(other, 8, sample, now, 120)
    assert valid_service(first) and valid_service(second)
    assert (first["connection_id"], first["generation"], first["access_mode"]) == (cid, 7, "subscription")
    a, b = first["windows"]
    assert a["value"] == 0 and "43200 min" in a["label"] and "733 min" in b["label"]
    assert a["resets_at"] == "2030-03-17T17:48:10Z" and b["resets_at"] == "2030-03-17T17:47:10Z"
    assert all(w["scope"]["connection_id"] == cid and w["valid_until"] == w["resets_at"]
               for w in first["windows"])
    assert a["scope"]["evidence_ref"] != second["windows"][0]["scope"]["evidence_ref"]
    assert len(services(cid, 7, sample, (at + 30) * 1000, 120)[0]["windows"]) == 1
    timeless, = services(cid, 7, ([dict(month, resets_at=None, window_minutes=None)], at), now, 120)
    assert valid_service(timeless) and "resets_at" not in timeless["windows"][0]
    assert "context" not in first
    for args in (
        (cid, True, sample, now, 120), (cid, 7, sample, now, 121),
        (cid, 7, sample, (at - 1) * 1000, 120), (cid, 7, sample, (at + 120) * 1000, 120),
        (cid, 7, ([month, month], at), now, 120),
        (cid, 7, ([dict(month, used_percent=True)], at), now, 120),
        (cid, 7, ([dict(month, expires_at=at + 1)], at), now, 120),
        ("label-only", 7, sample, now, 120),
    ):
        assert services(*args) == []
    print("PASS: schema v3, two selections, exact durations, distinct resets, zero and invalid samples")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
