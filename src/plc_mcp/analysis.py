"""Mise en forme des données pour un LLM : périodes, résumés d'historique, journal d'événements.

Un historique brut, c'est des milliers de points : trop pour le contexte d'un
modèle, et inutile. Ici, on résume (min, max, moyenne), on sous-échantillonne en
gardant les pics, et on transforme les signaux discrets en transitions lisibles.
Tout est en fonctions pures, testables sans automate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

_DURATION = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(s|sec|min|m|h|j|d)\s*$", re.IGNORECASE)
_UNITS = {"s": 1, "sec": 1, "min": 60, "m": 60, "h": 3600, "j": 86400, "d": 86400}


def parse_period(
    periode: str | None, debut: str | None, fin: str | None, tz: ZoneInfo, now: datetime | None = None
) -> tuple[datetime, datetime]:
    """Retourne (début, fin) en UTC.

    ``periode`` : durée glissante (« 30min », « 8h », « 2j ») ou « nuit » (22 h → 6 h, la plus récente,
    éventuellement en cours).
    ``debut`` / ``fin`` : dates ISO 8601, prioritaires sur ``periode``. Sans fuseau = heure locale.
    """
    now = (now or datetime.now(UTC)).astimezone(tz)
    if debut:
        start = _parse_dt(debut, tz)
        end = _parse_dt(fin, tz) if fin else now
    elif (periode or "").strip().lower() in {"nuit", "cette nuit", "night"}:
        # La nuit la plus récente déjà commencée : 22 h → 6 h (ou → maintenant si elle n'est pas finie).
        morning = now.replace(hour=6, minute=0, second=0, microsecond=0)
        start = morning - timedelta(hours=8)
        end = min(morning, now)
    else:
        m = _DURATION.match(periode or "24h")
        if not m:
            raise ValueError(f"Période invalide : « {periode} ». Exemples : 30min, 8h, 2j, nuit.")
        seconds = float(m.group(1).replace(",", ".")) * _UNITS[m.group(2).lower()]
        end = now
        start = now - timedelta(seconds=seconds)
    if start >= end:
        raise ValueError("Le début de la période doit précéder la fin.")
    return start.astimezone(UTC), end.astimezone(UTC)


def _parse_dt(text: str, tz: ZoneInfo) -> datetime:
    try:
        dt = datetime.fromisoformat(text.strip())
    except ValueError as exc:
        raise ValueError(f"Date invalide : « {text} » (format attendu : 2026-11-19T03:00).") from exc
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt


def fmt(dt: datetime | None, tz: ZoneInfo) -> str | None:
    return dt.astimezone(tz).isoformat(timespec="seconds") if dt else None


def fmt_duration(delta: timedelta) -> str:
    total = int(delta.total_seconds())
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s"
    return f"{s} s"


# ---------------------------------------------------------------------- historique
def summarize_numeric(
    points: list[tuple[datetime, float]], max_points: int, tz: ZoneInfo, initial: float | None = None
) -> dict[str, Any]:
    """L'historique ne stocke que les changements : sans point, la valeur est restée ``initial``."""
    if not points:
        if initial is None:
            return {"nb_points": 0, "note": "Aucune donnée historisée sur cette période ni avant."}
        return {
            "nb_points": 0,
            "valeur_constante": initial,
            "note": "Aucun changement sur la période : la valeur est restée constante.",
        }
    values = [v for _, v in points]
    i_min = min(range(len(values)), key=values.__getitem__)
    i_max = max(range(len(values)), key=values.__getitem__)
    return {
        "nb_points": len(points),
        "valeur_au_debut": initial,
        "premiere_valeur": values[0],
        "derniere_valeur": values[-1],
        "min": {"valeur": values[i_min], "horodatage": fmt(points[i_min][0], tz)},
        "max": {"valeur": values[i_max], "horodatage": fmt(points[i_max][0], tz)},
        "moyenne": round(sum(values) / len(values), 3),
        "points": [[fmt(t, tz), v] for t, v in downsample(points, max_points)],
    }


def downsample(points: list[tuple[datetime, float]], max_points: int) -> list[tuple[datetime, float]]:
    """Garde au plus ``max_points`` points en conservant le min et le max de chaque tranche (les pics)."""
    if len(points) <= max_points:
        return points
    buckets = max(1, max_points // 2)
    size = len(points) / buckets
    out: list[tuple[datetime, float]] = []
    for b in range(buckets):
        chunk = points[int(b * size) : int((b + 1) * size)]
        if not chunk:
            continue
        lo = min(chunk, key=lambda p: p[1])
        hi = max(chunk, key=lambda p: p[1])
        out.extend(sorted({lo, hi}, key=lambda p: p[0]))
    return out


def transitions(initial: Any, points: list[tuple[datetime, Any]]) -> list[tuple[datetime, Any, Any]]:
    """Changements de valeur : (horodatage, ancienne, nouvelle)."""
    out = []
    prev = initial
    for t, v in points:
        if v != prev:
            out.append((t, prev, v))
            prev = v
    return out


def summarize_discrete(
    initial: Any,
    points: list[tuple[datetime, Any]],
    start: datetime,
    end: datetime,
    tz: ZoneInfo,
    max_items: int = 100,
) -> dict[str, Any]:
    changes = transitions(initial, points)
    result: dict[str, Any] = {
        "valeur_au_debut": initial,
        "valeur_a_la_fin": changes[-1][2] if changes else initial,
        "nb_changements": len(changes),
        "changements": [{"horodatage": fmt(t, tz), "de": a, "vers": b} for t, a, b in changes[:max_items]],
    }
    if len(changes) > max_items:
        result["tronque"] = f"{len(changes) - max_items} changements supplémentaires non affichés"
    if isinstance(initial, bool) or any(isinstance(b, bool) for _, _, b in changes):
        result["duree_a_vrai"] = fmt_duration(_true_duration(initial, changes, start, end))
    return result


def _true_duration(initial, changes, start, end) -> timedelta:
    total = timedelta()
    state, since = bool(initial), start
    for t, _, new in changes:
        if state:
            total += t - since
        state, since = bool(new), t
    if state:
        total += end - since
    return total


# ---------------------------------------------------------------------- journal
@dataclass(frozen=True)
class Signal:
    path: str
    initial: Any
    points: list[tuple[datetime, Any]]


def parse_code_labels(description: str) -> dict[int, str]:
    """Extrait « 0 = aucun, 1 = arrêt opérateur, ... » d'une description de variable."""
    return {int(code): label.strip() for code, label in re.findall(r"(\d+)\s*=\s*([^,.;]+)", description)}


def related_variables(alarm_paths: list[str], catalog_paths: list[str]) -> list[str]:
    """Variables à examiner pour une alarme, par convention de nommage : « Alarmes.Four2_SurTemperature »
    concerne le groupe « Four2 ». Sans correspondance, on ne propose rien plutôt que de deviner."""
    groups = {path.split(".", 1)[-1].split("_", 1)[0].lower() for path in alarm_paths}
    return [p for p in catalog_paths if p.split(".", 1)[0].lower() in groups]


def build_journal(
    alarms: list[Signal],
    run: Signal | None,
    stop_code: Signal | None,
    code_labels: dict[int, str],
    start: datetime,
    end: datetime,
    tz: ZoneInfo,
) -> dict[str, Any]:
    """Fusionne alarmes et état de marche en une chronologie, et reconstitue chaque arrêt avec sa cause."""
    events: list[tuple[datetime, int, str]] = []  # (horodatage, priorité de tri, texte)
    raised: list[tuple[datetime, str]] = []  # apparitions d'alarmes, pour relier chaque arrêt à son déclencheur
    for sig in alarms:
        name = sig.path.split(".", 1)[-1]
        for t, _, new in transitions(sig.initial, sig.points):
            events.append((t, 0, f"ALARME {name} {'apparue' if new else 'disparue'}"))
            if new:
                raised.append((t, sig.path))

    def triggers(t: datetime) -> list[str]:
        return sorted({path for ta, path in raised if t - timedelta(minutes=2) <= ta <= t + timedelta(seconds=5)})

    def label(code: Any) -> str:
        return code_labels.get(int(code), f"code {code}") if code is not None else "inconnue"

    stops: list[dict[str, Any]] = []
    if run is not None:
        codes = stop_code.points if stop_code else []
        code_initial = stop_code.initial if stop_code else None

        def code_at(t: datetime) -> Any:
            current = code_initial
            for ct, cv in codes:
                if ct > t + timedelta(seconds=1):
                    break
                current = cv
            return current

        open_stop: dict[str, Any] | None = None
        if run.initial is False:
            open_stop = {"debut": start, "cause": label(code_at(start)), "deja_arretee_au_debut": True, "alarmes": []}
        for t, _, new in transitions(run.initial, run.points):
            if not new:
                cause = label(code_at(t))
                events.append((t, 1, f"Ligne ARRÊTÉE (cause : {cause})"))
                open_stop = {"debut": t, "cause": cause, "alarmes": triggers(t)}
            else:
                events.append((t, 1, "Ligne redémarrée"))
                if open_stop:
                    stops.append({**open_stop, "fin": t})
                    open_stop = None
        if open_stop:
            stops.append({**open_stop, "fin": None})

    events.sort(key=lambda e: (e[0], e[1]))
    return {
        "periode": {"debut": fmt(start, tz), "fin": fmt(end, tz)},
        "nb_arrets": len(stops),
        "arrets": [
            {
                "debut": fmt(s["debut"], tz) + (" (ou avant)" if s.get("deja_arretee_au_debut") else ""),
                "fin": fmt(s["fin"], tz) if s["fin"] else "toujours à l'arrêt",
                "duree": fmt_duration((s["fin"] or end) - s["debut"]),
                "cause": s["cause"],
                "alarmes_declenchantes": s["alarmes"],
            }
            for s in stops
        ],
        "chronologie": [f"{fmt(t, tz)} — {text}" for t, _, text in events],
    }
