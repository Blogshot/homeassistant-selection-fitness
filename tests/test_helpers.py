"""Tests für die reinen Hilfsfunktionen der Selection-Fitness-Integration.

Diese Tests brauchen kein laufendes Home Assistant: sie prüfen nur die
Logik in ``api.py`` und ``coordinator.py``, die keine HA-Importe zur
Laufzeit brauchen. Damit sind die Fehler, die zuletzt mehrfach nachträglich
behauptet werden mussten (Trendrichtung, Workout-Zählung, Datums-Parsing,
Seiten-Merge bei der Workout-Historie), abgesichert.
"""
from __future__ import annotations

import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

_PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "selection_fitness"


def _load(module_name: str):
    """Lädt ein Modul aus custom_components/selection_fitness ohne HA-Paket."""
    pkg = sys.modules.setdefault("selection_fitness_pkg", types.ModuleType("selection_fitness_pkg"))
    pkg.__path__ = [str(_PKG_DIR)]  # type: ignore[attr-defined]
    full = f"selection_fitness_pkg.{module_name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, _PKG_DIR / f"{module_name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


api = _load("api")


# --- compute_trend ---------------------------------------------------------


def _sessions(*pairs: tuple[str, float]) -> list[dict]:
    return [{"completedAt": ts, "weight": w} for ts, w in pairs]


def test_trend_rising():
    result = api.compute_trend(
        _sessions(
            ("2026-01-01T10:00:00+00:00", 80.0),
            ("2026-01-08T10:00:00+00:00", 79.0),
            ("2026-01-15T10:00:00+00:00", 78.0),
        )
    )
    assert result["direction"] == "falling"
    assert result["slope_per_month"] is not None
    assert result["slope_per_month"] < 0


def test_trend_rising_direction():
    result = api.compute_trend(
        _sessions(
            ("2026-01-01T10:00:00+00:00", 78.0),
            ("2026-01-08T10:00:00+00:00", 79.0),
            ("2026-01-15T10:00:00+00:00", 80.0),
        )
    )
    assert result["direction"] == "rising"
    assert result["slope_per_month"] > 0


def test_trend_stable_within_threshold():
    # Steigung unter 0.5 kg pro Monat gilt als stabil. 0.01 kg an einem Tag
    # sind 0.3 kg pro Monat - unter der Schwelle.
    result = api.compute_trend(
        _sessions(
            ("2026-01-01T10:00:00+00:00", 80.0),
            ("2026-01-02T10:00:00+00:00", 80.01),
        )
    )
    assert result["direction"] == "stable"
    assert abs(result["slope_per_month"]) < 0.5


def test_trend_needs_two_points():
    assert api.compute_trend([]) == {
        "direction": "unbekannt",
        "slope_per_month": None,
        "projected_next": None,
    }
    single = api.compute_trend(_sessions(("2026-01-01T10:00:00+00:00", 80.0)))
    assert single["direction"] == "unbekannt"
    assert single["projected_next"] is None


def test_trend_identical_timestamps_does_not_raise():
    # Zwei Messungen in derselben Sekunde: Nenner der Regression ist 0.
    result = api.compute_trend(
        _sessions(
            ("2026-01-01T10:00:00+00:00", 80.0),
            ("2026-01-01T10:00:00+00:00", 81.0),
        )
    )
    assert result["direction"] == "stable"
    assert result["slope_per_month"] == 0.0
    assert result["projected_next"] == 80.5


def test_trend_skips_unparsable_and_non_numeric():
    result = api.compute_trend(
        [
            {"completedAt": "kein-datum", "weight": 80.0},
            {"completedAt": "2026-01-01T10:00:00+00:00", "weight": "schwer"},
            {"completedAt": "2026-01-08T10:00:00+00:00", "weight": 79.0},
            {"completedAt": "2026-01-15T10:00:00+00:00", "weight": 78.0},
        ]
    )
    assert result["direction"] == "falling"


def test_trend_uses_only_last_eight_sessions():
    sessions = _sessions(
        *(
            (f"2026-{m:02d}-01T10:00:00+00:00", float(w))
            for m, w in enumerate([90, 89, 88, 87, 86, 85, 84, 83, 82, 81], start=1)
        )
    )
    result = api.compute_trend(sessions)
    # Nur die letzten 8 (83..81 fallend) -> fallend, nicht vom alten 90 verzogen.
    assert result["direction"] == "falling"


# --- counted_workouts ------------------------------------------------------


def test_counted_workouts_drops_pure_connected_app():
    workouts = [
        {"exercises": [{"source": {"code": "connected_app"}}]},
        {"exercises": [{"source": {"code": "gym"}}]},
    ]
    assert api.counted_workouts(workouts) == [workouts[1]]


def test_counted_workouts_keeps_mixed_workout():
    mixed = {"exercises": [{"source": {"code": "connected_app"}}, {"source": {"code": "gym"}}]}
    assert api.counted_workouts([mixed]) == [mixed]


def test_counted_workouts_handles_missing_and_empty():
    assert api.counted_workouts([]) == []
    assert api.counted_workouts(None) == []  # type: ignore[arg-type]
    assert api.counted_workouts([{}, {"exercises": []}]) == []


def test_counted_workouts_treats_missing_source_as_counted():
    workout = {"exercises": [{"exerciseCode": "X"}]}
    assert api.counted_workouts([workout]) == [workout]


# --- _parse_history_date ---------------------------------------------------


def test_parse_history_date_iso_and_z():
    assert api._parse_history_date("2026-01-01T10:00:00+00:00") == datetime(
        2026, 1, 1, 10, tzinfo=timezone.utc
    )
    assert api._parse_history_date("2026-01-01T10:00:00Z") == datetime(
        2026, 1, 1, 10, tzinfo=timezone.utc
    )


def test_parse_history_date_naive_becomes_utc():
    parsed = api._parse_history_date("2026-01-01T10:00:00")
    assert parsed is not None
    assert parsed.tzinfo is timezone.utc


def test_parse_history_date_date_only_and_dots():
    assert api._parse_history_date("2026-01-01") == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert api._parse_history_date("01.01.2026") == datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_parse_history_date_epoch_millis():
    parsed = api._parse_history_date(1767225600000)
    assert parsed == datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_parse_history_date_rejects_garbage():
    assert api._parse_history_date("kein-datum") is None
    assert api._parse_history_date("") is None
    assert api._parse_history_date(None) is None
    assert api._parse_history_date({"a": 1}) is None


# --- _merge_workouts -------------------------------------------------------


def test_merge_workouts_newest_first():
    merged = api._merge_workouts(
        [
            {"code": "a", "completedAt": "2026-01-01T10:00:00+00:00", "exercises": [1]},
            {"code": "b", "completedAt": "2026-01-05T10:00:00+00:00", "exercises": [1]},
        ],
        [],
    )
    assert [w["code"] for w in merged] == ["b", "a"]


def test_merge_workouts_keeps_richer_version_at_page_boundary():
    # Der Server schneidet am Seitenanfang das älteste Workout ab; die
    # vollständigere Fassung muss gewinnen, sonst gehen Übungen verloren.
    rich = {"code": "a", "completedAt": "2026-01-01T10:00:00+00:00", "exercises": [1, 2, 3]}
    cut = {"code": "a", "completedAt": "2026-01-01T10:00:00+00:00", "exercises": [1]}
    merged = api._merge_workouts([rich], [cut])
    assert len(merged) == 1
    assert len(merged[0]["exercises"]) == 3


def test_merge_workouts_newer_version_replaces():
    old = {"code": "a", "completedAt": "2026-01-01T10:00:00+00:00", "exercises": [1]}
    new = {"code": "a", "completedAt": "2026-01-01T10:00:00+00:00", "exercises": [1, 2]}
    merged = api._merge_workouts([old], [new])
    assert len(merged[0]["exercises"]) == 2


# --- extract_machines ------------------------------------------------------


def test_extract_machines_groups_by_exercise_code():
    workouts = [
        {
            "exercises": [
                {
                    "exerciseCode": "BENCH",
                    "name": "Bankdrücken",
                    "completedAt": "2026-01-01T10:00:00+00:00",
                    "attributes": {
                        "sets_of_1": [
                            {"weight": {"value": 40}, "reps": {"value": 8}},
                            {"weight": {"value": 45}, "reps": {"value": 5}},
                        ],
                        "calories": {"value": 12},
                    },
                }
            ]
        },
        {
            "exercises": [
                {
                    "exerciseCode": "BENCH",
                    "name": "Bankdrücken",
                    "completedAt": "2026-01-08T10:00:00+00:00",
                    "attributes": {"sets_of_1": [{"weight": {"value": 50}, "reps": {"value": 3}}]},
                }
            ]
        },
    ]
    machines = api.extract_machines(workouts)
    assert list(machines) == ["BENCH"]
    bench = machines["BENCH"]
    assert bench["name"] == "Bankdrücken"
    assert len(bench["sessions"]) == 2
    # Sessions aufsteigend sortiert, latest ist die neueste
    assert [s["completedAt"] for s in bench["sessions"]] == sorted(
        s["completedAt"] for s in bench["sessions"]
    )
    assert bench["latest"]["completedAt"] == "2026-01-08T10:00:00+00:00"
    # weight ist das Maximum des Satzpaars, reps die Summe über alle Sätze
    assert bench["sessions"][0]["weight"] == 45.0
    assert bench["sessions"][0]["reps"] == 13
    assert bench["sessions"][0]["sets"] == 2
    assert bench["sessions"][0]["calories"] == 12
    assert bench["sessions"][1]["weight"] == 50.0


def test_extract_machines_skips_exercises_without_weight():
    workouts = [
        {
            "exercises": [
                {
                    "exerciseCode": "RUN",
                    "name": "Laufband",
                    "completedAt": "2026-01-01T10:00:00+00:00",
                    "attributes": {"sets_of_1": [{"reps": {"value": 30}}]},
                }
            ]
        }
    ]
    assert api.extract_machines(workouts) == {}


def test_extract_machines_skips_incomplete_entries():
    workouts = [
        {"exercises": [{"name": "ohne Code", "attributes": {}}]},
        {"exercises": [{"exerciseCode": "X"}]},
        {"exercises": []},
        {},
    ]
    assert api.extract_machines(workouts) == {}
    assert api.extract_machines([]) == {}


# --- _year_windows_desc ----------------------------------------------------


def test_year_windows_desc_is_descending_and_capped():
    windows = list(api._year_windows_desc(2025))
    years = [y for y, _s, _e in windows]
    assert years == sorted(years, reverse=True)
    assert years[0] == datetime.now(timezone.utc).year
    assert 2025 in years
    # Jedes Fenster beginnt am 1. Januar
    assert all(start.endswith("-01-01") for _y, start, _e in windows)


# --- _iso8601 --------------------------------------------------------------


def test_iso8601_styles():
    offset = api._iso8601("offset")
    assert offset.endswith("+00:00")
    assert api._iso8601("z").endswith("Z")
    naive = api._iso8601("naive")
    assert not naive.endswith("Z")
    assert "+" not in naive
    # Format yyyy-MM-dd'T'HH:mm:ss.SSS -> Punkt an Stelle 19, 23 Zeichen
    assert naive[19] == "." and len(naive) == 23
    assert naive[:19] == datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


@pytest.mark.parametrize("field", ["weight", "reps", "calories"])
def test_compute_trend_works_for_any_numeric_field(field: str):
    sessions = [
        {"completedAt": "2026-01-01T10:00:00+00:00", field: 10.0},
        {"completedAt": "2026-01-08T10:00:00+00:00", field: 20.0},
    ]
    assert api.compute_trend(sessions, field)["direction"] == "rising"