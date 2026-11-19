"""Modèle physique simplifié d'une ligne de production (deux fours + un convoyeur).

Le modèle est en Python pur, sans OPC UA. Il est déterministe (graine fixe) et
donc testable. Le serveur OPC UA (``server.py``) se contente de le faire
avancer et de recopier son état dans l'espace d'adresses.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import IntEnum


class StopCode(IntEnum):
    """Cause de l'arrêt en cours (0 = la ligne tourne)."""

    AUCUN = 0
    ARRET_OPERATEUR = 1
    SUR_TEMPERATURE_FOUR = 2
    BOURRAGE_CONVOYEUR = 3
    ARRET_URGENCE = 4
    PRESSION_AIR_BASSE = 5


STOP_CODE_LABELS = {
    StopCode.AUCUN: "aucun (ligne en marche)",
    StopCode.ARRET_OPERATEUR: "arrêt opérateur",
    StopCode.SUR_TEMPERATURE_FOUR: "sur-température four",
    StopCode.BOURRAGE_CONVOYEUR: "bourrage convoyeur",
    StopCode.ARRET_URGENCE: "arrêt d'urgence",
    StopCode.PRESSION_AIR_BASSE: "pression d'air basse",
}


@dataclass(frozen=True)
class VarSpec:
    """Description d'une variable de l'automate, telle qu'elle sera publiée en OPC UA."""

    path: str  # "Four2.Temperature"
    kind: type  # bool, int ou float
    description: str
    unit: str = ""
    low: float | None = None
    high: float | None = None
    writable: bool = False  # inscriptible côté automate (pas forcément côté MCP)


STOP_CODES_DOC = ", ".join(f"{int(c)} = {label}" for c, label in STOP_CODE_LABELS.items())

VARIABLES: list[VarSpec] = [
    # Ligne
    VarSpec("Ligne.EnMarche", bool, "Ligne en production (vrai) ou à l'arrêt (faux)."),
    VarSpec("Ligne.CodeArret", int, f"Cause de l'arrêt en cours. Codes : {STOP_CODES_DOC}.", low=0, high=5),
    VarSpec("Ligne.Cadence", float, "Cadence instantanée de production.", "pièces/min", 0, 120),
    VarSpec("Ligne.CompteurPieces", int, "Nombre de pièces produites depuis la mise en route.", "pièces"),
    VarSpec("Ligne.CompteurRebuts", int, "Nombre de pièces rejetées par le contrôle qualité.", "pièces"),
    VarSpec(
        "Ligne.CommandeMarche",
        bool,
        "Commande de marche de la ligne (vrai = demande de démarrage). Inscriptible par l'automate, "
        "volontairement absente de la liste blanche MCP.",
        writable=True,
    ),
    # Fours
    VarSpec("Four1.Temperature", float, "Température mesurée dans le four 1 (préchauffage).", "°C", 0, 300),
    VarSpec("Four1.Consigne", float, "Consigne de température du four 1.", "°C", 150, 240, writable=True),
    VarSpec("Four1.PuissanceChauffe", float, "Puissance de chauffe appliquée au four 1.", "%", 0, 100),
    VarSpec("Four2.Temperature", float, "Température mesurée dans le four 2 (cuisson).", "°C", 0, 300),
    VarSpec("Four2.Consigne", float, "Consigne de température du four 2.", "°C", 150, 240, writable=True),
    VarSpec("Four2.PuissanceChauffe", float, "Puissance de chauffe appliquée au four 2.", "%", 0, 100),
    # Convoyeur
    VarSpec("Convoyeur.Vitesse", float, "Vitesse mesurée du convoyeur.", "m/min", 0, 30),
    VarSpec("Convoyeur.ConsigneVitesse", float, "Consigne de vitesse du convoyeur.", "m/min", 0, 25, writable=True),
    VarSpec("Convoyeur.CourantMoteur", float, "Courant absorbé par le moteur du convoyeur.", "A", 0, 20),
    # Utilités
    VarSpec("Utilites.PressionAir", float, "Pression du réseau d'air comprimé.", "bar", 0, 10),
    # Alarmes
    VarSpec("Alarmes.Four1_SurTemperature", bool, "Four 1 au-delà de consigne + 15 °C."),
    VarSpec("Alarmes.Four2_SurTemperature", bool, "Four 2 au-delà de consigne + 15 °C."),
    VarSpec("Alarmes.Convoyeur_Bourrage", bool, "Surintensité moteur convoyeur : bourrage détecté."),
    VarSpec("Alarmes.PressionAirBasse", bool, "Pression d'air comprimé inférieure à 5 bar."),
    VarSpec("Alarmes.ArretUrgence", bool, "Bouton d'arrêt d'urgence enclenché."),
]

ALARM_TO_STOP = {
    "Alarmes.ArretUrgence": StopCode.ARRET_URGENCE,
    "Alarmes.Four1_SurTemperature": StopCode.SUR_TEMPERATURE_FOUR,
    "Alarmes.Four2_SurTemperature": StopCode.SUR_TEMPERATURE_FOUR,
    "Alarmes.Convoyeur_Bourrage": StopCode.BOURRAGE_CONVOYEUR,
    "Alarmes.PressionAirBasse": StopCode.PRESSION_AIR_BASSE,
}

PIECES_PER_METER = 4.0
OVER_TEMP_MARGIN = 15.0
OVER_TEMP_CLEAR = 5.0


@dataclass
class Oven:
    temperature: float
    setpoint: float
    power: float = 50.0
    tau: float = 1200.0  # constante de temps thermique (s)
    stuck_heater: bool = False  # défaut : relais de chauffe collé
    safety_cut: bool = False  # chauffe coupée par la sécurité

    def step(self, dt: float, rng: random.Random) -> None:
        ambient = 20.0
        if self.safety_cut:
            self.power = 0.0
        elif self.stuck_heater:
            self.power = 100.0
        else:
            error = self.setpoint - self.temperature
            self.power = min(100.0, max(0.0, 100.0 * (self.setpoint - ambient) / 300.0 + 4.0 * error))
        # Équilibre thermique : 100 % de puissance mène à ambient + 300 °C.
        target = ambient + 3.0 * self.power
        alpha = 1.0 - math.exp(-dt / self.tau)
        self.temperature += (target - self.temperature) * alpha + rng.gauss(0.0, 0.15)


@dataclass
class ProductionLine:
    """État complet de la ligne. ``step(dt)`` fait avancer la simulation."""

    seed: int = 42
    running: bool = True
    run_command: bool = True
    stop_code: StopCode = StopCode.AUCUN
    oven1: Oven = field(default_factory=lambda: Oven(temperature=180.0, setpoint=180.0))
    oven2: Oven = field(default_factory=lambda: Oven(temperature=210.0, setpoint=210.0))
    conveyor_setpoint: float = 12.0
    conveyor_speed: float = 12.0
    motor_current: float = 5.6
    air_pressure: float = 6.2
    pieces: float = 0.0
    rejects: float = 0.0
    # Défauts injectés (scénario ou tests)
    jam: bool = False
    emergency_stop: bool = False
    air_leak: bool = False
    alarms: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(ALARM_TO_STOP, False))

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    # ------------------------------------------------------------------ dynamique
    def step(self, dt: float) -> None:
        rng = self._rng
        self.oven1.step(dt, rng)
        self.oven2.step(dt, rng)

        target_speed = self.conveyor_setpoint if self.running else 0.0
        self.conveyor_speed += (target_speed - self.conveyor_speed) * (1.0 - math.exp(-dt / 5.0))
        self.conveyor_speed = max(0.0, self.conveyor_speed)
        base_current = 2.0 + 0.3 * self.conveyor_speed if self.conveyor_speed > 0.1 else 0.0
        self.motor_current = (14.0 if self.jam else base_current) + rng.gauss(0.0, 0.05)

        target_pressure = 4.2 if self.air_leak else 6.2
        self.air_pressure += (target_pressure - self.air_pressure) * (1.0 - math.exp(-dt / 60.0))
        self.air_pressure += rng.gauss(0.0, 0.01)

        self._update_alarms()
        self._update_run_state()

        if self.running:
            produced = self.cadence * dt / 60.0
            deviation = max(
                abs(self.oven1.temperature - self.oven1.setpoint), abs(self.oven2.temperature - self.oven2.setpoint)
            )
            reject_rate = 0.015 + (0.25 if deviation > 8.0 else 0.0)
            self.pieces += produced
            self.rejects += produced * reject_rate

    def _update_alarms(self) -> None:
        for name, oven in (("Alarmes.Four1_SurTemperature", self.oven1), ("Alarmes.Four2_SurTemperature", self.oven2)):
            if oven.temperature > oven.setpoint + OVER_TEMP_MARGIN:
                self.alarms[name] = True
                oven.safety_cut = True  # la sécurité coupe la chauffe
            elif oven.temperature < oven.setpoint + OVER_TEMP_CLEAR:
                self.alarms[name] = False
                if not oven.stuck_heater:
                    oven.safety_cut = False
        self.alarms["Alarmes.Convoyeur_Bourrage"] = self.motor_current > 10.0
        self.alarms["Alarmes.PressionAirBasse"] = self.air_pressure < 5.0
        self.alarms["Alarmes.ArretUrgence"] = self.emergency_stop

    def _update_run_state(self) -> None:
        for name, code in ALARM_TO_STOP.items():
            if self.alarms[name]:
                self.running = False
                self.run_command = False  # un défaut retombe la commande de marche
                self.stop_code = code
                return
        if self.run_command:
            self.running = True
            self.stop_code = StopCode.AUCUN
        elif self.running or self.stop_code == StopCode.AUCUN:
            self.running = False
            self.stop_code = StopCode.ARRET_OPERATEUR

    # ------------------------------------------------------------------ lecture
    @property
    def cadence(self) -> float:
        return self.conveyor_speed * PIECES_PER_METER if self.running else 0.0

    def snapshot(self) -> dict[str, bool | int | float]:
        """Valeurs de toutes les variables, indexées par chemin (voir ``VARIABLES``)."""
        values: dict[str, bool | int | float] = {
            "Ligne.EnMarche": self.running,
            "Ligne.CodeArret": int(self.stop_code),
            "Ligne.Cadence": round(self.cadence, 2),
            "Ligne.CompteurPieces": int(self.pieces),
            "Ligne.CompteurRebuts": int(self.rejects),
            "Ligne.CommandeMarche": self.run_command,
            "Four1.Temperature": round(self.oven1.temperature, 2),
            "Four1.Consigne": self.oven1.setpoint,
            "Four1.PuissanceChauffe": round(self.oven1.power, 1),
            "Four2.Temperature": round(self.oven2.temperature, 2),
            "Four2.Consigne": self.oven2.setpoint,
            "Four2.PuissanceChauffe": round(self.oven2.power, 1),
            "Convoyeur.Vitesse": round(self.conveyor_speed, 2),
            "Convoyeur.ConsigneVitesse": self.conveyor_setpoint,
            "Convoyeur.CourantMoteur": round(max(0.0, self.motor_current), 2),
            "Utilites.PressionAir": round(self.air_pressure, 2),
        }
        values.update(self.alarms)
        return values

    # ------------------------------------------------------------------ écriture
    def apply_write(self, path: str, value: bool | int | float) -> None:
        """Répercute une écriture OPC UA (consigne, commande) dans le modèle."""
        match path:
            case "Four1.Consigne":
                self.oven1.setpoint = float(value)
            case "Four2.Consigne":
                self.oven2.setpoint = float(value)
            case "Convoyeur.ConsigneVitesse":
                self.conveyor_setpoint = float(value)
            case "Ligne.CommandeMarche":
                self.run_command = bool(value)
            case _:
                raise KeyError(f"{path} n'est pas inscriptible")


# ---------------------------------------------------------------------- scénario
@dataclass(frozen=True)
class ScenarioEvent:
    at: datetime
    action: str
    note: str


def last_night_incident(now: datetime) -> datetime:
    """03:05 de la nuit la plus récente, au moins 2 h avant ``now`` (pour que l'incident soit terminé)."""
    candidate = now.replace(hour=3, minute=5, second=0, microsecond=0)
    if candidate > now - timedelta(hours=2):
        candidate -= timedelta(days=1)
    return candidate


def build_scenario(now: datetime) -> list[ScenarioEvent]:
    """Les incidents rejoués dans l'historique, pour que l'assistant ait quelque chose à expliquer.

    - cette nuit : relais de chauffe collé sur le four 2, sur-température, arrêt, réparation, redémarrage ;
    - la veille : pause déjeuner (arrêt opérateur) et un bourrage du convoyeur.
    """
    night = last_night_incident(now)
    events = [
        ScenarioEvent(night - timedelta(hours=15, minutes=5), "stop_operator", "Pause déjeuner"),
        ScenarioEvent(night - timedelta(hours=14, minutes=35), "start_operator", "Reprise après la pause"),
        ScenarioEvent(night - timedelta(hours=10, minutes=40), "jam_on", "Carton coincé sur le convoyeur"),
        ScenarioEvent(night - timedelta(hours=10, minutes=33), "jam_off", "Bourrage dégagé"),
        ScenarioEvent(night - timedelta(hours=10, minutes=31), "start_operator", "Redémarrage après bourrage"),
        ScenarioEvent(night, "oven2_stuck_on", "Relais de chauffe du four 2 collé"),
        ScenarioEvent(night + timedelta(minutes=40), "oven2_stuck_off", "Relais remplacé par la maintenance"),
        ScenarioEvent(night + timedelta(minutes=72), "start_operator", "Redémarrage de la ligne"),
    ]
    return sorted((e for e in events if e.at <= now), key=lambda e: e.at)


def apply_event(line: ProductionLine, action: str) -> None:
    match action:
        case "stop_operator":
            line.run_command = False
        case "start_operator":
            line.run_command = True
        case "jam_on":
            line.jam = True
        case "jam_off":
            line.jam = False
        case "oven2_stuck_on":
            line.oven2.stuck_heater = True
        case "oven2_stuck_off":
            line.oven2.stuck_heater = False
            line.oven2.safety_cut = False
        case _:
            raise ValueError(f"Événement inconnu : {action}")


def replay_history(
    line: ProductionLine, start: datetime, end: datetime, step: timedelta
) -> list[tuple[datetime, dict[str, bool | int | float]]]:
    """Simule la ligne de ``start`` à ``end`` en appliquant le scénario. Retourne les échantillons."""
    pending = [e for e in build_scenario(end) if e.at >= start]
    samples = []
    t = start
    dt = step.total_seconds()
    while t <= end:
        while pending and pending[0].at <= t:
            apply_event(line, pending.pop(0).action)
        line.step(dt)
        samples.append((t, line.snapshot()))
        t += step
    return samples
