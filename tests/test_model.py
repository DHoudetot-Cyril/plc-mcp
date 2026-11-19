from datetime import datetime, timedelta

from plc_mcp.simulator.model import (
    VARIABLES,
    ProductionLine,
    StopCode,
    build_scenario,
    last_night_incident,
    replay_history,
)


def test_snapshot_covers_every_declared_variable():
    assert set(ProductionLine().snapshot()) == {v.path for v in VARIABLES}


def test_steady_state_runs_and_produces():
    line = ProductionLine()
    for _ in range(600):
        line.step(1.0)
    values = line.snapshot()
    assert values["Ligne.EnMarche"] is True
    assert abs(values["Four2.Temperature"] - 210) < 2
    assert values["Ligne.CompteurPieces"] > 400  # ~48 pièces/min pendant 10 min
    assert not any(line.alarms.values())


def test_stuck_heater_triggers_alarm_stop_and_safety_cut():
    line = ProductionLine()
    line.oven2.stuck_heater = True
    for _ in range(600):
        line.step(1.0)
        if not line.running:
            break
    assert line.stop_code == StopCode.SUR_TEMPERATURE_FOUR
    assert line.oven2.safety_cut is True
    assert line.run_command is False  # le défaut fait retomber la commande de marche


def test_line_stays_stopped_until_operator_restarts():
    line = ProductionLine()
    line.jam = True
    line.step(1.0)
    line.jam = False
    for _ in range(30):
        line.step(1.0)
    assert line.running is False and line.stop_code == StopCode.BOURRAGE_CONVOYEUR
    line.apply_write("Ligne.CommandeMarche", True)
    line.step(1.0)
    assert line.running is True and line.stop_code == StopCode.AUCUN


def test_writes_update_setpoints():
    line = ProductionLine()
    line.apply_write("Four1.Consigne", 190.0)
    line.apply_write("Convoyeur.ConsigneVitesse", 8.0)
    assert line.oven1.setpoint == 190.0 and line.conveyor_setpoint == 8.0


def test_last_night_incident_is_in_the_past_and_finished():
    assert last_night_incident(datetime(2026, 11, 19, 10, 0)) == datetime(2026, 11, 19, 3, 5)
    assert last_night_incident(datetime(2026, 11, 19, 4, 0)) == datetime(2026, 11, 18, 3, 5)


def test_scenario_never_contains_future_events():
    now = datetime(2026, 11, 19, 10, 0)
    assert all(e.at <= now for e in build_scenario(now))


def test_replay_reproduces_the_night_incident():
    now = datetime(2026, 11, 19, 10, 0)
    samples = replay_history(ProductionLine(), now - timedelta(hours=12), now, timedelta(seconds=15))
    night = [(t, v) for t, v in samples if datetime(2026, 11, 19, 3, 0) <= t <= datetime(2026, 11, 19, 5, 0)]
    stopped = [t for t, v in night if v["Ligne.CodeArret"] == StopCode.SUR_TEMPERATURE_FOUR]
    assert stopped, "la ligne doit s'arrêter sur sur-température cette nuit"
    assert max(v["Four2.Temperature"] for _, v in night) > 225
    assert samples[-1][1]["Ligne.EnMarche"] is True  # redémarrée depuis
