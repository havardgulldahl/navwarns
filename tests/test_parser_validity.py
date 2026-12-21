"""Tests for NavwarnMessage._compute_valid_from / _compute_valid_until.

These exercise the parser-level methods added for the unified
timeline feature, complementing the JS-mirroring tests in
test_timeline_filtering.py.
"""

from datetime import datetime, timezone

import pytest

from scripts.parser import NavwarnMessage


def _msg(**kwargs) -> NavwarnMessage:
    """Create a minimal NavwarnMessage with overrides."""
    defaults = {
        "dtg": None,
        "raw_dtg": "",
        "msg_id": "TEST 1/25",
        "body": "test body",
    }
    defaults.update(kwargs)
    return NavwarnMessage(**defaults)


# ------------------------------------------------------------------
# _compute_valid_from
# ------------------------------------------------------------------


@pytest.mark.parametrize("body, start, end", [
    ("0930 TO 1100 AND 1230 TO 1400 UTC DAILY 28 NOV TO 30 DEC IN AREA.\n"
     "2. CANCEL THIS MSG 301500 UTC DEC 26.", "2026-11-28", "2026-12-30"),
    ("SHIPS EXERCISES 302100 UTC NOV THRU 312100 UTC DEC CANCEL MESSAGE 312200 UTC DEC",
     "2026-11-30", "2026-12-31"),
    ("260600Z TO 261400Z NOV\n  36-15.0N 004-52.0W", "2026-11-26", "2026-11-26"),
    ("MILITARY EXERCISES 27 DEC 0800–1400 UTC", "2026-12-27", "2026-12-27"),
    ("20 TO 22 DEC 0700 TO 1300 UTC DAILY", "2026-12-20", "2026-12-22"),
    ("FROM 30DEC26 TO 02JAN27", "2026-12-30", "2027-01-02"),
    ("302100Z DEC TO 012100Z JAN", "2026-12-30", "2027-01-01"),
    ("ПУСКИ РАКЕТНЫЕ 28 НОЯБ ПО 30 ДЕК 0930 ДО 1100 И 1230 ДО 1400 "
     "2. ОТМ ЭТОТ НР 301500 ДЕК=", "2026-11-28", "2026-12-30"),
    ("СТРЕЛЬБЫ 24 ПО 25 ДЕК 0700 ДО 1000", "2026-12-24", "2026-12-25"),
    ("РАБОТЫ 031800 ПО 311800 ДЕК", "2026-12-03", "2026-12-31"),
    ("11 ДЕК ПО 10 ЯНВ 2027 КРУГЛОСУТОЧНО", "2026-12-11", "2027-01-10"),
    ("ON 2026-12-21+22+23 FROM 07:00 TO 15:00 TIME IN UTC", "2026-12-21", "2026-12-23"),
    ("FROM 2026-03-30 TO 2026-04-01 05:00 - 12:00", "2026-03-30", "2026-04-01"),
    ("FROM 07. JUN 0600 TIL 10. JUN 1800", "2026-06-07", "2026-06-10"),
    ("11 MAY 0600 UTC TO 17 MAY 2200 UTC 2026", "2026-05-11", "2026-05-17"),
    ("020600–051200 UTC JUN", "2026-06-02", "2026-06-05"),
    ("1100–1400 UTC DAILY 18 AND 19 MAR", "2026-03-18", "2026-03-19"),
    ("DAILY 05 THRU 07 JUL", "2026-07-05", "2026-07-07"),
    ("FROM 04 TO 19 DEC 2018.", "2018-12-04", "2018-12-19"),
])
def test_activity_is_independent_of_notice_dates(body, start, end):
    dtg = datetime(2026, 12, 17, tzinfo=timezone.utc)
    props = _msg(body=body, dtg=dtg)._validity_properties()
    assert props["valid_from"] == dtg.isoformat()
    assert (props["active_from"], props["active_until"]) == (start, end)


def test_navarea_xix_118_scheduled_days_survive_early_cancellation():
    msg = _msg(body="0700 - 1500 UTC DAILY FROM 21 TO 25 SEPT 26.\n"
                    "2. CANCEL THIS MSG 251500UTC SEPT 26.",
               dtg=datetime(2026, 9, 19, 10, 41), cancel_date="2026-09-24T16:35:00",
               cancelled_by="NAVAREA XIX 119/26")
    props = msg._validity_properties()
    assert props["active_from"] == "2026-09-21"
    assert props["active_until"] == "2026-09-25"
    assert props["valid_until"] == "2026-09-24T16:35:00"
    assert props["cancelled_by"] == "NAVAREA XIX 119/26"


@pytest.mark.parametrize("body", [
    "DAILY FROM 21 TO 25 SEPT 26 EXCEPT 23 SEPT",
    "DAILY FROM 21 TO 25 SEPT 26 AND 27 TO 29 SEPT 26",
    "DAILY FROM 25 TO 21 SEPT 26",
    "CANCEL THIS MSG 301500 UTC DEC 26.",
    "DAILY 31 NOV TO 30 DEC",
    "DAILY 30 NOV TO 28 NOV",
    "DAILY 10 DEC TO 20 DEC EXCEPT SUNDAYS",
    "FROM 01DEC TO 02DEC AND FROM 08DEC TO 09DEC",
    "142100Z TO 182100Z AND 192100Z TO 232100Z JUL",
    "27 AND 29 DEC 0800-1400 UTC",
    "ON 2026-12-21+23 FROM 07:00 TO 15:00",
    "ON 2026-02-28+29 FROM 07:00 TO 15:00",
    "ON 2026-04-07 FROM 06:00 TO 14:00 ON 2026-04-10 FROM 06:00 TO 14:00",
    "1100–1400 UTC DAILY 18 AND 20 MAR",
    "01 ПО 05 ДЕК И 12 ПО 14 ДЕК",
    "ОТМ ЭТОТ НР 301500 ДЕК=",
    "01 ПО 31 ДЕК КРОМЕ ВЫХОДНЫХ",
])
def test_unknown_activity_is_omitted(body):
    props = _msg(body=body, year=2026)._validity_properties()
    assert "active_from" not in props and "active_until" not in props


class TestNavwarnValidFrom:
    """Parser-level valid_from computation."""

    def test_from_dtg(self) -> None:
        msg = _msg(dtg=datetime(2025, 8, 19, 23, 59))
        result = msg._compute_valid_from()
        assert result is not None
        dt = datetime.fromisoformat(result)
        assert dt.year == 2025
        assert dt.month == 8
        assert dt.day == 19

    def test_from_dtg_with_tz(self) -> None:
        msg = _msg(
            dtg=datetime(
                2025,
                3,
                1,
                12,
                0,
                tzinfo=timezone.utc,
            ),
        )
        result = msg._compute_valid_from()
        assert result is not None
        assert "+00:00" in result

    def test_falls_back_to_year(self) -> None:
        msg = _msg(year=2018)
        result = msg._compute_valid_from()
        assert result == "2018-01-01T00:00:00+00:00"

    def test_returns_none_when_empty(self) -> None:
        msg = _msg()
        assert msg._compute_valid_from() is None

    def test_dtg_takes_priority_over_year(self) -> None:
        msg = _msg(
            dtg=datetime(2025, 6, 15, 0, 0),
            year=2025,
        )
        result = msg._compute_valid_from()
        assert result is not None
        assert "06-15" in result


# ------------------------------------------------------------------
# _compute_valid_until
# ------------------------------------------------------------------


class TestNavwarnValidUntil:
    """Parser-level valid_until computation."""

    def test_full_dtg_z(self) -> None:
        msg = _msg(
            cancellations=["THIS MSG 222359Z AUG 25"],
        )
        result = msg._compute_valid_until()
        assert result is not None
        dt = datetime.fromisoformat(result)
        assert dt == datetime(
            2025,
            8,
            22,
            23,
            59,
            tzinfo=timezone.utc,
        )

    def test_full_dtg_utc(self) -> None:
        msg = _msg(
            cancellations=[
                "THIS MSG 010900 UTC MAR 19",
            ],
        )
        result = msg._compute_valid_until()
        assert result is not None
        dt = datetime.fromisoformat(result)
        assert dt.month == 3 and dt.hour == 9

    def test_date_only(self) -> None:
        msg = _msg(
            cancellations=[
                "THIS MESSAGE 01 JAN 20",
            ],
        )
        result = msg._compute_valid_until()
        assert result is not None
        dt = datetime.fromisoformat(result)
        assert dt == datetime(
            2020,
            1,
            1,
            tzinfo=timezone.utc,
        )

    def test_no_self_cancellation(self) -> None:
        msg = _msg(
            cancellations=["101/24", "HYDROARC 119/25"],
        )
        assert msg._compute_valid_until() is None

    def test_empty_cancellations(self) -> None:
        msg = _msg(cancellations=[])
        assert msg._compute_valid_until() is None

    def test_skips_non_self_returns_self(self) -> None:
        msg = _msg(
            cancellations=[
                "101/24",
                "THIS MSG 050000Z JUL 26",
            ],
        )
        result = msg._compute_valid_until()
        assert result is not None
        dt = datetime.fromisoformat(result)
        assert dt == datetime(
            2026,
            7,
            5,
            0,
            0,
            tzinfo=timezone.utc,
        )

    def test_none_entry_in_list(self) -> None:
        """None items in cancellations list do not crash."""
        msg = _msg(cancellations=[None, ""])
        assert msg._compute_valid_until() is None


# ------------------------------------------------------------------
# GeoJSON output includes validity fields
# ------------------------------------------------------------------


class TestGeoJSONValidity:
    """Ensure to_geojson_feature includes the fields."""

    def test_feature_has_valid_fields(self) -> None:
        msg = _msg(
            dtg=datetime(2025, 1, 10, 0, 0),
            cancellations=["THIS MSG 200000Z JAN 25"],
            coordinates=[(60.0, 10.0)],
        )
        feat = msg.to_geojson_feature()
        props = feat["properties"]
        assert "valid_from" in props
        assert "valid_until" in props
        assert props["valid_from"] is not None
        assert props["valid_until"] is not None

    def test_feature_without_cancellation(self) -> None:
        msg = _msg(
            dtg=datetime(2025, 1, 10, 0, 0),
            coordinates=[(60.0, 10.0)],
        )
        feat = msg.to_geojson_feature()
        props = feat["properties"]
        assert "valid_from" in props
        assert props["valid_from"] is not None
        assert props["valid_until"] is None

    def test_multi_features_have_valid_fields(self) -> None:
        msg = _msg(
            dtg=datetime(2025, 1, 10, 0, 0),
            geometry="multipoint",
            groups=[
                [(60.0, 10.0)],
                [(61.0, 11.0)],
            ],
        )
        feats = msg.to_geojson_features()
        for f in feats:
            assert "valid_from" in f["properties"]
            assert "valid_until" in f["properties"]


# ------------------------------------------------------------------
# FROM ... TO ... active-period parsing
# ------------------------------------------------------------------


class TestFromToPeriod:
    """Parser-level FROM/TO active-period extraction."""

    def test_year_on_end_date_only(self) -> None:
        # "FROM 10MAY TO 14MAY26"
        msg = _msg(body="FROM 10MAY TO 14MAY26 DAILY 1600UTC TO 0300UTC26")
        from_iso, until_iso = msg._parse_from_to_period()
        assert from_iso == "2026-05-10T00:00:00+00:00"
        assert until_iso == "2026-05-14T00:00:00+00:00"

    def test_year_on_both_dates(self) -> None:
        msg = _msg(body="FROM 01JUN26 TO 30JUN26")
        from_iso, until_iso = msg._parse_from_to_period()
        assert from_iso == "2026-06-01T00:00:00+00:00"
        assert until_iso == "2026-06-30T00:00:00+00:00"

    def test_cross_year_rollover(self) -> None:
        # from_mon (DEC) > to_mon (JAN) → from_year = to_year - 1
        msg = _msg(body="FROM 28DEC TO 03JAN27")
        from_iso, until_iso = msg._parse_from_to_period()
        assert from_iso == "2026-12-28T00:00:00+00:00"
        assert until_iso == "2027-01-03T00:00:00+00:00"

    def test_no_pattern_returns_none(self) -> None:
        msg = _msg(body="EXERCISE IN NORWEGIAN SEA 1600UTC TO 0300UTC")
        assert msg._parse_from_to_period() == (None, None)

    def test_compute_valid_from_uses_from_date_when_no_dtg(self) -> None:
        msg = _msg(body="FROM 10MAY TO 14MAY26")
        assert msg._compute_valid_from() == "2026-05-10T00:00:00+00:00"

    def test_compute_valid_from_dtg_takes_priority_over_from(self) -> None:
        msg = _msg(
            dtg=datetime(2026, 5, 12, 18, 30, tzinfo=timezone.utc),
            body="FROM 10MAY TO 14MAY26",
        )
        assert msg._compute_valid_from() == "2026-05-12T18:30:00+00:00"

    def test_compute_valid_until_uses_to_date(self) -> None:
        msg = _msg(body="FROM 10MAY TO 14MAY26")
        assert msg._compute_valid_until() == "2026-05-14T00:00:00+00:00"

    def test_cancellation_takes_priority_over_to(self) -> None:
        # Explicit cancellation should win over the TO date
        msg = _msg(
            cancellations=["THIS MSG 120000Z MAY 26"],
            body="FROM 10MAY TO 14MAY26",
        )
        result = msg._compute_valid_until()
        assert result is not None
        dt = datetime.fromisoformat(result)
        assert dt == datetime(2026, 5, 12, 0, 0, tzinfo=timezone.utc)

    def test_fallback_to_message_year(self) -> None:
        # No explicit year in either date; fall back to message year
        msg = _msg(year=2026, body="FROM 05AUG TO 10AUG")
        from_iso, until_iso = msg._parse_from_to_period()
        assert from_iso == "2026-08-05T00:00:00+00:00"
        assert until_iso == "2026-08-10T00:00:00+00:00"
