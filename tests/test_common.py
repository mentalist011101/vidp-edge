"""Paquet common : horodatages UTC à la milliseconde, identifiants, journaux JSON."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from common.ids import EventId
from common.logs import JsonFormatter
from common.timeutil import format_utc, utc_now

UTC_MS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")


def test_utc_now_has_milliseconds_and_z() -> None:
    assert UTC_MS.match(utc_now())


def test_format_utc_converts_other_time_zones() -> None:
    yaounde = timezone(timedelta(hours=1))
    moment = datetime(2026, 12, 4, 16, 0, 0, 123456, tzinfo=yaounde)
    assert format_utc(moment) == "2026-12-04T15:00:00.123Z"


def test_format_utc_refuses_naive_datetime() -> None:
    with pytest.raises(ValueError):
        format_utc(datetime(2026, 12, 4))


def test_event_id_key_and_log_fields() -> None:
    event = EventId("edge-a", "video-42", 17, "480p")
    assert event.key() == "edge-a/video-42/17/480p"
    assert event.log_fields()["event"] == "edge-a/video-42/17/480p"
    assert EventId("edge-a", "video-42").key() == "edge-a/video-42/-/-"


def test_event_id_fourth_field_is_named_variante() -> None:
    event = EventId("edge-a", "video-42", segment=3, variante="st")
    assert event.key() == "edge-a/video-42/3/st"
    assert event.log_fields()["variante"] == "st"
    assert "resolution" not in event.log_fields()


@pytest.mark.parametrize("bad", [{"node": ""}, {"video": "a/b"}, {"segment": -1}])
def test_event_id_rejects_invalid_parts(bad: dict) -> None:
    fields = {"node": "edge-a", "video": "v", "segment": 1, "variante": "360p"} | bad
    with pytest.raises(ValueError):
        EventId(**fields)


def test_json_formatter_writes_one_json_line_with_event_fields() -> None:
    record = logging.makeLogRecord(
        {"name": "edge", "levelname": "INFO", "msg": "segment écrit", "created": 0.0}
    )
    for key, value in EventId("edge-a", "v1", 3, "360p").log_fields().items():
        setattr(record, key, value)
    line = JsonFormatter("edge").format(record)
    entry = json.loads(line)
    assert "\n" not in line
    assert entry["ts"] == "1970-01-01T00:00:00.000Z"
    assert entry["service"] == "edge" and entry["msg"] == "segment écrit"
    assert entry["event"] == "edge-a/v1/3/360p" and entry["segment"] == 3
    assert datetime.fromisoformat(entry["ts"]).tzinfo == UTC


def test_json_formatter_host_distinct_from_event_node() -> None:
    """S4-3 : `host` (machine qui écrit, libellé Loki) n'écrase pas le `node` de l'événement."""
    record = logging.makeLogRecord({"name": "cloud", "levelname": "INFO", "msg": "segment reçu"})
    for key, value in EventId("edge-a", "v1", 3, "360p").log_fields().items():
        setattr(record, key, value)
    entry = json.loads(JsonFormatter("cloud", "cloud").format(record))
    assert entry["host"] == "cloud" and entry["node"] == "edge-a"
    assert "host" not in json.loads(JsonFormatter("cloud").format(record))
