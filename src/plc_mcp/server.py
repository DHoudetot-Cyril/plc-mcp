"""Serveur MCP : expose l'automate aux assistants IA (Claude Desktop, Claude Code, agents LangGraph...).

Lancement :
    plc-mcp                      # stdio (Claude Desktop, Claude Code)
    plc-mcp --transport http     # Streamable HTTP sur :8000/mcp (Docker, agents distants)
"""

from __future__ import annotations

import argparse
import functools
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations

from plc_mcp import analysis, docgen
from plc_mcp.config import Settings
from plc_mcp.guards import WritePolicy, WriteRefused
from plc_mcp.plc import OpcUaPlc, PlcError

log = logging.getLogger(__name__)

INSTRUCTIONS = """\
Ce serveur donne accès à un automate industriel (ligne de production) via OPC UA.
- Commence par lister_variables si tu ne connais pas le nom exact d'une variable (format Dossier.Nom).
- Pour expliquer un arrêt, utilise journal_evenements, puis historique sur les variables suspectes.
- Les horodatages sont en heure locale de l'usine. « Cette nuit » = periode="nuit".
- Les écritures sont exceptionnelles : ecrire_variable ne fait que préparer la demande. Montre le
  récapitulatif à l'utilisateur et n'appelle confirmer_ecriture QUE s'il a explicitement accepté.
"""

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)


def _user_errors(fn: Callable) -> Callable:
    """Transforme les erreurs attendues en message lisible pour le modèle (sinon le SDK les masque)."""

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except (PlcError, WriteRefused, ValueError) as exc:
            raise ToolError(str(exc)) from exc

    return wrapper


def build_server(settings: Settings, plc: OpcUaPlc | None = None, policy: WritePolicy | None = None) -> MCPServer:
    tz = ZoneInfo(settings.timezone)
    plc = plc or OpcUaPlc(settings.endpoint, settings.namespace_uri, settings.root)
    policy = policy or WritePolicy.load(
        settings.write_policy, settings.write_enabled, settings.confirmation_ttl_s, settings.audit_log
    )
    mcp = MCPServer("plc-mcp", title="Automate industriel (OPC UA)", instructions=INSTRUCTIONS)

    def now() -> str:
        return datetime.now(tz).isoformat(timespec="seconds")

    async def reading_dict(paths: list[str]) -> list[dict[str, Any]]:
        catalog = await plc.catalog()
        out = []
        for r in await plc.read(paths):
            var = catalog[r.path]
            out.append(
                {
                    "variable": r.path,
                    "valeur": r.value,
                    "unite": var.unit,
                    "horodatage": analysis.fmt(r.timestamp, tz),
                    "qualite": r.quality,
                    "description": var.description,
                }
            )
        return out

    # ================================================================== lecture
    @mcp.tool(annotations=READ_ONLY)
    @_user_errors
    async def lister_variables(dossier: str | None = None) -> dict[str, Any]:
        """Liste les variables de l'automate (chemin, type, unité, plage, description, droits).

        Args:
            dossier: filtre optionnel sur un groupe (ex. « Four2 », « Alarmes »).
        """
        catalog = await plc.catalog()
        variables = [
            {
                **v.to_dict(),
                "en_liste_blanche_mcp": policy.is_whitelisted(v.path),
                "ecriture_mcp_possible_maintenant": policy.enabled and policy.is_whitelisted(v.path),
            }
            for v in catalog.values()
            if dossier is None or v.folder.lower() == dossier.lower()
        ]
        if not variables:
            folders = sorted({v.folder for v in catalog.values()})
            raise ToolError(f"Aucun dossier « {dossier} ». Dossiers disponibles : {', '.join(folders)}.")
        return {"automate": plc.endpoint, "nb_variables": len(variables), "variables": variables}

    @mcp.tool(annotations=READ_ONLY)
    @_user_errors
    async def lire_variable(chemin: str) -> dict[str, Any]:
        """Lit la valeur actuelle d'une variable (ex. « Four2.Temperature »), avec unité, horodatage et qualité."""
        var = await plc.variable(chemin)
        return (await reading_dict([var.path]))[0]

    @mcp.tool(annotations=READ_ONLY)
    @_user_errors
    async def lire_variables(chemins: list[str]) -> dict[str, Any]:
        """Lit plusieurs variables en une seule requête à l'automate."""
        paths = [(await plc.variable(c)).path for c in chemins]
        return {"lu_a": now(), "valeurs": await reading_dict(paths)}

    @mcp.tool(annotations=READ_ONLY)
    @_user_errors
    async def lister_alarmes() -> dict[str, Any]:
        """Liste les alarmes de l'automate, actives en premier, avec l'heure de leur dernier changement."""
        catalog = await plc.catalog()
        paths = [p for p, v in catalog.items() if v.folder == settings.alarm_folder]
        readings = await reading_dict(paths)
        active = [r for r in readings if r["valeur"] is True]
        inactive = [r["variable"] for r in readings if r["valeur"] is not True]
        return {
            "lu_a": now(),
            "nb_actives": len(active),
            "actives": [
                {"alarme": r["variable"], "depuis": r["horodatage"], "description": r["description"]} for r in active
            ],
            "inactives": inactive,
        }

    @mcp.tool(annotations=READ_ONLY)
    @_user_errors
    async def historique(
        chemin: str, periode: str = "24h", debut: str | None = None, fin: str | None = None
    ) -> dict[str, Any]:
        """Historique d'une variable sur une période, résumé pour rester lisible.

        Variables numériques : min, max (avec horodatage), moyenne et une courbe sous-échantillonnée qui
        conserve les pics. Booléens et codes : liste des changements d'état.

        Args:
            chemin: variable, ex. « Four2.Temperature ».
            periode: durée glissante jusqu'à maintenant (« 30min », « 8h », « 2j ») ou « nuit » (22 h → 6 h).
            debut: date ISO 8601 de début (heure locale), prioritaire sur periode. Ex. « 2026-11-19T02:30 ».
            fin: date ISO 8601 de fin (défaut : maintenant).
        """
        var = await plc.variable(chemin)
        start, end = analysis.parse_period(periode, debut, fin, tz)
        initial, points = await plc.history(var.path, start, end)
        base = {
            "variable": var.path,
            "unite": var.unit,
            "debut": analysis.fmt(start, tz),
            "fin": analysis.fmt(end, tz),
        }
        if var.data_type in {"Double", "Float"}:
            return {**base, **analysis.summarize_numeric(points, settings.max_history_points, tz, initial)}
        return {**base, **analysis.summarize_discrete(initial, points, start, end, tz)}

    @mcp.tool(annotations=READ_ONLY)
    @_user_errors
    async def journal_evenements(
        periode: str = "24h", debut: str | None = None, fin: str | None = None
    ) -> dict[str, Any]:
        """Chronologie des alarmes et des arrêts de la ligne, avec la cause et la durée de chaque arrêt.

        C'est l'outil à utiliser pour répondre à « pourquoi la ligne s'est-elle arrêtée ? ».

        Args:
            periode: « 30min », « 8h », « 2j » ou « nuit » (22 h → 6 h, la plus récente).
            debut: date ISO 8601 de début (heure locale), prioritaire sur periode.
            fin: date ISO 8601 de fin.
        """
        catalog = await plc.catalog()
        start, end = analysis.parse_period(periode, debut, fin, tz)

        async def signal(path: str) -> analysis.Signal | None:
            if path not in catalog or not catalog[path].historized:
                return None
            initial, points = await plc.history(path, start, end)
            return analysis.Signal(path, initial, points)

        alarms = [await signal(p) for p, v in catalog.items() if v.folder == settings.alarm_folder]
        stop_var = catalog.get(settings.stop_code_variable)
        labels = analysis.parse_code_labels(stop_var.description) if stop_var else {}
        journal = analysis.build_journal(
            [a for a in alarms if a],
            await signal(settings.run_variable),
            await signal(settings.stop_code_variable),
            labels,
            start,
            end,
            tz,
        )
        for stop in journal["arrets"]:
            related = analysis.related_variables(stop["alarmes_declenchantes"], list(catalog))
            if related:
                stop["variables_a_examiner"] = related
        if journal["nb_arrets"]:
            journal["conseil"] = (
                "La cause listée est le symptôme (l'alarme). Pour la cause racine, appelle historique sur "
                "variables_a_examiner autour de l'heure d'arrêt : une commande (puissance, vitesse) "
                "qui sature avant l'alarme indique un défaut d'actionneur ou de régulation."
            )
        return journal

    # ================================================================== écriture
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    @_user_errors
    async def ecrire_variable(chemin: str, valeur: float | int | bool | str) -> dict[str, Any]:
        """PRÉPARE l'écriture d'une variable, sans rien écrire. Renvoie un jeton de confirmation.

        Contrôles : serveur en mode écriture, variable en liste blanche, inscriptible par l'automate,
        type et bornes respectés, variation limitée. Montre ensuite le récapitulatif à l'utilisateur
        et attends son accord explicite avant d'appeler confirmer_ecriture.
        """
        var = await plc.variable(chemin)
        current = (await plc.read([var.path]))[0].value
        pending = policy.request(var, current, valeur)
        return {
            "statut": "en_attente_de_confirmation",
            "jeton": pending.token,
            "recapitulatif": pending.summary(var.unit),
            "expire_dans_s": int(policy.ttl_s),
            "consigne": "Demande l'accord explicite de l'utilisateur, puis appelle confirmer_ecriture(jeton).",
        }

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True))
    @_user_errors
    async def confirmer_ecriture(jeton: str) -> dict[str, Any]:
        """ÉCRIT réellement dans l'automate une demande préparée par ecrire_variable.

        À n'appeler qu'après l'accord explicite de l'utilisateur. Le jeton est à usage unique.
        """
        pending = policy.confirm(jeton)
        var = await plc.variable(pending.path)
        try:
            await plc.write(pending.path, pending.new_value)
        except PlcError as exc:
            policy.record_result(pending, ok=False, detail=str(exc))
            raise
        readback = (await plc.read([pending.path]))[0]
        policy.record_result(pending, ok=True, detail=f"relu : {readback.value}")
        return {
            "statut": "ecrite",
            "recapitulatif": pending.summary(var.unit),
            "valeur_relue": readback.value,
            "horodatage": analysis.fmt(readback.timestamp, tz),
        }

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    @_user_errors
    async def annuler_ecriture(jeton: str) -> dict[str, Any]:
        """Annule une demande d'écriture en attente."""
        pending = policy.cancel(jeton)
        if pending is None:
            raise ToolError("Jeton inconnu ou déjà expiré : rien à annuler.")
        return {"statut": "annulee", "recapitulatif": pending.summary()}

    # ================================================================== documentation
    @mcp.tool(annotations=READ_ONLY)
    @_user_errors
    async def generer_documentation() -> str:
        """Parcourt l'automate et génère la fiche Markdown de toutes ses variables (type, unité, plage,
        droits, valeur actuelle, description), ainsi que la politique d'écriture."""
        return await docgen.generate(plc, policy, tz, settings.alarm_folder)

    # ================================================================== resources
    @mcp.resource(
        "plc://variables",
        mime_type="application/json",
        description="Catalogue des variables découvertes sur l'automate",
    )
    async def resource_variables() -> list[dict[str, Any]]:
        try:
            return [v.to_dict() for v in (await plc.catalog()).values()]
        except PlcError as exc:
            raise ResourceError(str(exc)) from exc

    @mcp.resource(
        "plc://variables/{chemin}",
        mime_type="application/json",
        description="Fiche d'une variable avec sa valeur actuelle",
    )
    async def resource_variable(chemin: str) -> dict[str, Any]:
        try:
            var = await plc.variable(chemin)
            return {**var.to_dict(), **(await reading_dict([var.path]))[0]}
        except PlcError as exc:
            raise ResourceError(str(exc)) from exc

    @mcp.resource(
        "plc://documentation", mime_type="text/markdown", description="Fiche Markdown des variables, générée à la volée"
    )
    async def resource_documentation() -> str:
        try:
            return await docgen.generate(plc, policy, tz, settings.alarm_folder)
        except PlcError as exc:
            raise ResourceError(str(exc)) from exc

    @mcp.resource(
        "plc://politique-ecriture",
        mime_type="application/json",
        description="Garde-fous d'écriture : interrupteur, liste blanche et bornes",
    )
    def resource_policy() -> dict[str, Any]:
        return policy.describe()

    # ================================================================== prompts
    @mcp.prompt(title="Diagnostiquer un arrêt de ligne")
    def diagnostic_arret(periode: str = "nuit") -> str:
        """Guide l'assistant pour expliquer les arrêts de la ligne sur une période."""
        return (
            f"Explique les arrêts de la ligne de production sur la période « {periode} ».\n"
            f'1. Appelle journal_evenements(periode="{periode}") pour obtenir les arrêts et leurs causes.\n'
            "2. Pour chaque arrêt, appelle historique sur les variables liées à la cause (température "
            "et puissance du four concerné, courant moteur, pression d'air...) autour de l'heure d'arrêt.\n"
            "3. Rédige un compte rendu court : heure, durée, cause racine probable, enchaînement des faits, "
            "impact (pièces et rebuts via Ligne.CompteurPieces et Ligne.CompteurRebuts) et une "
            "recommandation. Distingue ce que les données montrent de ce que tu en déduis."
        )

    mcp.plc = plc  # accès pour les tests et l'arrêt propre
    mcp.policy = policy
    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Serveur MCP pour automate OPC UA")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    # En stdio, stdout est réservé au protocole : les journaux partent sur stderr (défaut de logging).
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    settings = Settings()
    mcp = build_server(settings)
    log.info(
        "plc-mcp : automate %s, écriture %s",
        settings.endpoint,
        "ACTIVÉE (liste blanche + confirmation)" if settings.write_enabled else "désactivée",
    )
    if args.transport == "stdio":
        mcp.run("stdio")
    else:
        security = TransportSecuritySettings(
            allowed_hosts=["localhost:*", "127.0.0.1:*", "plc-mcp:*"],
            allowed_origins=["http://localhost:*", "http://127.0.0.1:*"],
        )
        mcp.run("streamable-http", host=args.host, port=args.port, transport_security=security)


if __name__ == "__main__":
    main()
