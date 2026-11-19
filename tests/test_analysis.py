from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from plc_mcp import analysis

TZ = ZoneInfo("Europe/Paris")
T0 = datetime(2026, 11, 19, 2, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


@pytest.mark.parametrize(
    ("periode", "expected"), [("30min", 1800), ("8h", 8 * 3600), ("2j", 2 * 86400), ("1,5h", 5400)]
)
def test_rolling_periods(periode, expected):
    start, end = analysis.parse_period(periode, None, None, TZ, now=T0)
    assert end == T0 and (end - start).total_seconds() == expected


def test_night_period():
    now = datetime(2026, 11, 19, 10, 0, tzinfo=TZ)
    start, end = analysis.parse_period("nuit", None, None, TZ, now=now)
    assert start.astimezone(TZ) == datetime(2026, 11, 18, 22, 0, tzinfo=TZ)
    assert end.astimezone(TZ) == datetime(2026, 11, 19, 6, 0, tzinfo=TZ)


def test_night_in_progress_ends_now():
    now = datetime(2026, 11, 19, 2, 30, tzinfo=TZ)
    start, end = analysis.parse_period("nuit", None, None, TZ, now=now)
    assert start.astimezone(TZ).hour == 22 and end == now.astimezone(UTC)


def test_explicit_dates_are_local_time():
    start, end = analysis.parse_period(None, "2026-11-19T03:00", "2026-11-19T04:00", TZ)
    assert start == datetime(2026, 11, 19, 2, 0, tzinfo=UTC)  # Paris = UTC+1 en hiver
    assert (end - start) == timedelta(hours=1)


@pytest.mark.parametrize("bad", ["hier", "8 semaines", "-2h"])
def test_invalid_period(bad):
    with pytest.raises(ValueError):
        analysis.parse_period(bad, None, None, TZ)


def test_downsample_keeps_spikes():
    points = [(at(i), 200.0) for i in range(1000)]
    points[537] = (at(537), 260.0)
    reduced = analysis.downsample(points, 40)
    assert len(reduced) <= 40
    assert (at(537), 260.0) in reduced


def test_numeric_summary():
    points = [(at(i), float(v)) for i, v in enumerate([10, 30, 20])]
    s = analysis.summarize_numeric(points, 100, TZ)
    assert s["min"]["valeur"] == 10 and s["max"]["valeur"] == 30 and s["moyenne"] == 20
    assert s["max"]["horodatage"].startswith("2026-11-19T03:01")  # affiché en heure locale


def test_discrete_summary_and_true_duration():
    points = [(at(10), True), (at(10.5), True), (at(40), False)]
    s = analysis.summarize_discrete(False, points, at(0), at(60), TZ)
    assert s["nb_changements"] == 2 and s["duree_a_vrai"] == "30 min 00 s"


def test_code_labels_are_parsed_from_plc_description():
    labels = analysis.parse_code_labels("Cause. Codes : 0 = aucun, 2 = sur-température four, 3 = bourrage.")
    assert labels == {0: "aucun", 2: "sur-température four", 3: "bourrage"}


def test_journal_reconstructs_stop_with_cause():
    alarm = analysis.Signal("Alarmes.Four2_SurTemperature", False, [(at(7), True), (at(9), False)])
    run = analysis.Signal("Ligne.EnMarche", True, [(at(7), False), (at(77), True)])
    code = analysis.Signal("Ligne.CodeArret", 0, [(at(7) + timedelta(milliseconds=5), 2), (at(77), 0)])
    journal = analysis.build_journal([alarm], run, code, {0: "aucun", 2: "sur-température four"}, at(0), at(120), TZ)
    assert journal["nb_arrets"] == 1
    stop = journal["arrets"][0]
    assert stop["cause"] == "sur-température four" and stop["duree"] == "1 h 10 min"
    assert journal["chronologie"][0].endswith("ALARME Four2_SurTemperature apparue")
    assert "Ligne ARRÊTÉE (cause : sur-température four)" in journal["chronologie"][1]
    assert stop["alarmes_declenchantes"] == ["Alarmes.Four2_SurTemperature"]


def test_journal_handles_line_already_stopped():
    run = analysis.Signal("Ligne.EnMarche", False, [])
    code = analysis.Signal("Ligne.CodeArret", 4, [])
    journal = analysis.build_journal([], run, code, {4: "arrêt d'urgence"}, at(0), at(30), TZ)
    assert journal["arrets"][0]["fin"] == "toujours à l'arrêt"
    assert journal["arrets"][0]["cause"] == "arrêt d'urgence"


def test_related_variables_follow_alarm_naming():
    catalog = ["Four2.Temperature", "Four2.PuissanceChauffe", "Four1.Temperature", "Ligne.EnMarche"]
    assert analysis.related_variables(["Alarmes.Four2_SurTemperature"], catalog) == [
        "Four2.Temperature",
        "Four2.PuissanceChauffe",
    ]
    assert analysis.related_variables(["Alarmes.ArretUrgence"], catalog) == []


def test_constant_value_is_reported_not_missing():
    s = analysis.summarize_numeric([], 100, TZ, initial=210.0)
    assert s["valeur_constante"] == 210.0 and "constante" in s["note"]
    assert "Aucune donnée" in analysis.summarize_numeric([], 100, TZ)["note"]
