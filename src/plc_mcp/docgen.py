"""Génération automatique de la fiche Markdown des variables d'un automate.

La fiche est construite à partir de ce que l'automate déclare lui-même (browse
OPC UA : description, type, unité, plage, droits, historisation) croisé avec la
politique d'écriture du serveur MCP. Elle n'est donc jamais en retard sur la
machine.

En ligne de commande : ``plc-doc -o docs/variables.md``.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from plc_mcp.guards import WritePolicy
from plc_mcp.plc import Reading, Variable


def render_markdown(
    variables: list[Variable],
    readings: dict[str, Reading],
    policy: WritePolicy,
    endpoint: str,
    generated_at: datetime,
    machine: str = "LigneProduction",
    alarm_folder: str = "Alarmes",
) -> str:
    by_folder: dict[str, list[Variable]] = defaultdict(list)
    for var in variables:
        by_folder[var.folder].append(var)

    active_alarms = [
        v.path
        for v in variables
        if v.folder == alarm_folder
        and v.data_type == "Boolean"
        and readings.get(v.path)
        and readings[v.path].value is True
    ]
    plc_writable = [v for v in variables if v.plc_writable]
    mcp_writable = [v for v in plc_writable if policy.is_whitelisted(v.path)]

    lines = [
        f"# Fiche des variables : {machine}",
        "",
        "> Document généré automatiquement par `plc-mcp` en parcourant l'automate (OPC UA browse).",
        "> Ne pas modifier à la main : relancer `plc-doc` ou l'outil MCP `generer_documentation`.",
        "",
        "| | |",
        "|---|---|",
        f"| Automate | `{endpoint}` |",
        f"| Généré le | {generated_at.isoformat(timespec='seconds')} |",
        f"| Variables | {len(variables)} dans {len(by_folder)} groupes |",
        f"| Inscriptibles par l'automate | {len(plc_writable)} |",
        f"| Inscriptibles via MCP | {len(mcp_writable) if policy.enabled else 0}"
        + ("" if policy.enabled else " (serveur en lecture seule)")
        + " |",
        f"| Alarmes actives | {len(active_alarms)}"
        + (f" : {', '.join(active_alarms)}" if active_alarms else "")
        + " |",
        "",
        "## Sommaire",
        "",
        *[f"- [{folder}](#{folder.lower()}) ({len(vs)})" for folder, vs in by_folder.items()],
        "",
    ]

    for folder, vs in by_folder.items():
        lines += [
            f"## {folder}",
            "",
            "| Variable | Type | Unité | Plage | Accès | Valeur actuelle | Description |",
            "|---|---|---|---|---|---|---|",
        ]
        for v in vs:
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{v.path}`",
                        v.data_type,
                        v.unit or "–",
                        _range(v),
                        _access(v, policy),
                        _value(readings.get(v.path)),
                        _escape(v.description) or "⚠️ *non documentée dans l'automate*",
                    ]
                )
                + " |"
            )
        lines.append("")

    lines += [
        "## Politique d'écriture",
        "",
        f"Interrupteur général : **{'activé' if policy.enabled else 'désactivé (lecture seule)'}**. "
        "Chaque écriture autorisée doit en plus être confirmée par un jeton à usage unique.",
        "",
    ]
    if policy.rules:
        lines += ["| Variable | Min | Max | Pas max | Raison |", "|---|---|---|---|---|"]
        for path, rule in sorted(policy.rules.items()):
            lines.append(
                f"| `{path}` | {_num(rule.min)} | {_num(rule.max)} | {_num(rule.max_step)} | "
                f"{_escape(rule.reason) or '–'} |"
            )
        lines.append("")
    refused = [v.path for v in plc_writable if not policy.is_whitelisted(v.path)]
    if refused:
        lines += [
            "Inscriptibles par l'automate mais **bloquées par le serveur MCP** : "
            + ", ".join(f"`{p}`" for p in refused)
            + ".",
            "",
        ]
    undocumented = [v.path for v in variables if not v.description]
    if undocumented:
        lines += [
            "## ⚠️ Points d'attention",
            "",
            "Variables sans description dans l'automate :",
            "",
            *[f"- `{p}`" for p in undocumented],
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def _range(v: Variable) -> str:
    if v.low is None or v.high is None:
        return "–"
    return f"{_num(v.low)} … {_num(v.high)}"


def _access(v: Variable, policy: WritePolicy) -> str:
    if not v.plc_writable:
        return "lecture"
    if policy.is_whitelisted(v.path):
        return "écriture (liste blanche)"
    return "écriture automate, bloquée MCP"


def _value(r: Reading | None) -> str:
    if r is None or r.value is None:
        return "–"
    if r.quality != "Good":
        return f"{r.value} ({r.quality})"
    if isinstance(r.value, bool):
        return "vrai" if r.value else "faux"
    return _num(r.value)


def _num(x: Any) -> str:
    if x is None:
        return "–"
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


async def generate(plc, policy: WritePolicy, tz, alarm_folder: str = "Alarmes") -> str:
    """Parcourt l'automate et rend la fiche. ``plc`` : un ``OpcUaPlc``."""
    catalog = await plc.catalog()
    readings = {r.path: r for r in await plc.read(list(catalog))}
    return render_markdown(
        list(catalog.values()), readings, policy, plc.endpoint, datetime.now(tz), plc.root, alarm_folder
    )


def main() -> None:
    from zoneinfo import ZoneInfo

    from plc_mcp.config import Settings
    from plc_mcp.plc import OpcUaPlc

    parser = argparse.ArgumentParser(description="Génère la fiche Markdown des variables de l'automate")
    parser.add_argument("-o", "--output", type=Path, help="fichier de sortie (sinon : sortie standard)")
    args = parser.parse_args()
    settings = Settings()
    policy = WritePolicy.load(settings.write_policy, settings.write_enabled)

    async def run() -> str:
        plc = OpcUaPlc(settings.endpoint, settings.namespace_uri, settings.root)
        try:
            return await generate(plc, policy, ZoneInfo(settings.timezone), settings.alarm_folder)
        finally:
            await plc.disconnect()

    markdown = asyncio.run(run())
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown, encoding="utf-8")
        print(f"Fiche écrite dans {args.output}")
    else:
        print(markdown)


if __name__ == "__main__":
    main()
