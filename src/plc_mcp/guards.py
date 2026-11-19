"""Garde-fous d'écriture : lecture seule par défaut, liste blanche, bornes, confirmation, audit.

Une écriture passe par **cinq** contrôles successifs :

1. l'interrupteur général ``PLC_MCP_WRITE_ENABLED`` (désactivé par défaut) ;
2. la variable figure dans la liste blanche ``config/ecriture.yaml`` ;
3. l'automate lui-même la déclare inscriptible (AccessLevel OPC UA) ;
4. la valeur est du bon type et dans les bornes de la liste blanche ;
5. la demande est confirmée par un second appel, avec un jeton à usage unique
   qui expire (2 min par défaut).

Toutes les demandes, qu'elles soient refusées, confirmées ou expirées, sont
tracées dans un journal JSONL.
"""

from __future__ import annotations

import json
import math
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from plc_mcp.plc import Variable


class WriteRefused(Exception):
    """L'écriture est refusée par un garde-fou. Le message explique pourquoi."""


@dataclass(frozen=True)
class WriteRule:
    min: float | None = None
    max: float | None = None
    max_step: float | None = None  # variation maximale autorisée en une écriture
    reason: str = ""


@dataclass
class PendingWrite:
    token: str
    path: str
    old_value: Any
    new_value: Any
    expires_at: float  # time.monotonic()

    def summary(self, unit: str | None = None) -> str:
        u = f" {unit}" if unit else ""
        return f"{self.path} : {self.old_value}{u} → {self.new_value}{u}"


@dataclass
class WritePolicy:
    enabled: bool = False
    rules: dict[str, WriteRule] = field(default_factory=dict)
    ttl_s: float = 120.0
    audit_path: Path | None = None
    _pending: dict[str, PendingWrite] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, path: Path, enabled: bool, ttl_s: float = 120.0, audit_path: Path | None = None) -> WritePolicy:
        rules: dict[str, WriteRule] = {}
        if path.exists():
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for name, spec in (data.get("variables") or {}).items():
                rules[name] = WriteRule(**(spec or {}))
        return cls(enabled=enabled, rules=rules, ttl_s=ttl_s, audit_path=audit_path)

    # ------------------------------------------------------------------ contrôles
    def is_whitelisted(self, path: str) -> bool:
        return path in self.rules

    def request(self, var: Variable, current: Any, raw_value: Any) -> PendingWrite:
        """Contrôles 1 à 4. Retourne une demande en attente de confirmation (contrôle 5)."""
        try:
            if not self.enabled:
                status = (
                    f"{var.path} figure dans la liste blanche : l'écriture serait possible si un responsable "
                    "active PLC_MCP_WRITE_ENABLED."
                    if self.is_whitelisted(var.path)
                    else f"{var.path} ne figure de toute façon pas dans la liste blanche."
                )
                raise WriteRefused(
                    "Le serveur est en lecture seule (PLC_MCP_WRITE_ENABLED=false). Aucune écriture n'est possible. "
                    + status
                )
            rule = self.rules.get(var.path)
            if rule is None:
                allowed = ", ".join(sorted(self.rules)) or "aucune"
                raise WriteRefused(
                    f"{var.path} n'est pas dans la liste blanche d'écriture. Variables autorisées : {allowed}."
                )
            if not var.plc_writable:
                raise WriteRefused(f"L'automate déclare {var.path} en lecture seule.")
            value = _coerce(var, raw_value)
            if not isinstance(value, bool):
                if rule.min is not None and value < rule.min:
                    raise WriteRefused(f"{value} est sous la borne minimale autorisée ({rule.min}).")
                if rule.max is not None and value > rule.max:
                    raise WriteRefused(f"{value} dépasse la borne maximale autorisée ({rule.max}).")
                too_far = isinstance(current, int | float) and abs(value - float(current)) > (rule.max_step or 0)
                if rule.max_step is not None and too_far:
                    raise WriteRefused(
                        f"Variation trop brutale : {current} → {value} (au plus ±{rule.max_step} "
                        "par écriture). Procédez par paliers."
                    )
        except WriteRefused as exc:
            self._audit("refusee", var.path, current, raw_value, str(exc))
            raise

        self._purge()
        pending = PendingWrite(
            token=secrets.token_hex(3),
            path=var.path,
            old_value=current,
            new_value=value,
            expires_at=time.monotonic() + self.ttl_s,
        )
        self._pending[pending.token] = pending
        self._audit("demandee", var.path, current, value, token=pending.token)
        return pending

    def confirm(self, token: str) -> PendingWrite:
        """Consomme le jeton (usage unique). L'appelant effectue ensuite l'écriture."""
        self._purge()
        pending = self._pending.pop(token.strip(), None)
        if pending is None:
            self._audit("refusee", None, None, None, f"jeton inconnu ou expiré : {token}")
            raise WriteRefused("Jeton inconnu ou expiré. Refaites une demande avec ecrire_variable.")
        return pending

    def cancel(self, token: str) -> PendingWrite | None:
        pending = self._pending.pop(token.strip(), None)
        if pending:
            self._audit("annulee", pending.path, pending.old_value, pending.new_value, token=token)
        return pending

    def record_result(self, pending: PendingWrite, ok: bool, detail: str = "") -> None:
        self._audit(
            "ecrite" if ok else "echec", pending.path, pending.old_value, pending.new_value, detail, token=pending.token
        )

    def describe(self) -> dict[str, Any]:
        return {
            "ecriture_activee": self.enabled,
            "duree_validite_confirmation_s": self.ttl_s,
            "liste_blanche": {
                path: {k: v for k, v in rule.__dict__.items() if v not in (None, "")}
                for path, rule in sorted(self.rules.items())
            },
        }

    # ------------------------------------------------------------------ interne
    def _purge(self) -> None:
        now = time.monotonic()
        for token in [t for t, p in self._pending.items() if p.expires_at < now]:
            p = self._pending.pop(token)
            self._audit("expiree", p.path, p.old_value, p.new_value, token=token)

    def _audit(self, status: str, path, old, new, detail: str = "", token: str | None = None) -> None:
        if self.audit_path is None:
            return
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "horodatage": datetime.now(UTC).isoformat(timespec="seconds"),
            "statut": status,
            "variable": path,
            "ancienne_valeur": old,
            "nouvelle_valeur": new,
            "jeton": token,
            "detail": detail,
        }
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")


def _coerce(var: Variable, raw: Any) -> bool | int | float:
    """Convertit la valeur demandée vers le type OPC UA de la variable, sans conversion implicite risquée."""
    if var.data_type == "Boolean":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str) and raw.strip().lower() in {"true", "vrai", "1", "false", "faux", "0"}:
            return raw.strip().lower() in {"true", "vrai", "1"}
        raise WriteRefused(f"{var.path} attend un booléen, reçu : {raw!r}.")
    if isinstance(raw, bool):
        raise WriteRefused(f"{var.path} attend un nombre, reçu un booléen.")
    try:
        number = float(str(raw).replace(",", ".")) if isinstance(raw, str) else float(raw)
    except (TypeError, ValueError):
        raise WriteRefused(f"{var.path} attend un nombre, reçu : {raw!r}.") from None
    if not math.isfinite(number):
        raise WriteRefused("Valeur non finie refusée.")
    if var.data_type in {"Double", "Float"}:
        return number
    if not number.is_integer():
        raise WriteRefused(f"{var.path} attend un entier, reçu : {raw!r}.")
    return int(number)
