"""Configuration du serveur MCP, lue dans les variables d'environnement ``PLC_MCP_*``."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PLC_MCP_", env_file=".env", extra="ignore")

    endpoint: str = "opc.tcp://localhost:4840/plc-mcp/"
    """Adresse OPC UA de l'automate."""

    namespace_uri: str = "urn:plc-mcp:ligne-production"
    """Espace de noms OPC UA à explorer."""

    root: str = "LigneProduction"
    """Nom du nœud racine de la machine (sous Objects)."""

    alarm_folder: str = "Alarmes"
    """Dossier OPC UA contenant les alarmes (booléens)."""

    run_variable: str = "Ligne.EnMarche"
    """Booléen indiquant que la ligne produit (sert au journal des arrêts)."""

    stop_code_variable: str = "Ligne.CodeArret"
    """Code de cause d'arrêt ; sa description doit lister « 0 = ..., 1 = ... »."""

    timezone: str = "Europe/Paris"
    """Fuseau utilisé pour afficher les horodatages et interpréter « cette nuit »."""

    write_enabled: bool = False
    """Interrupteur général des écritures. Désactivé = lecture seule stricte."""

    write_policy: Path = Path("config/ecriture.yaml")
    """Liste blanche des variables inscriptibles, avec leurs bornes."""

    confirmation_ttl_s: int = 120
    """Durée de validité d'une demande d'écriture en attente de confirmation."""

    audit_log: Path = Path("logs/audit-ecritures.jsonl")
    """Journal de toutes les demandes d'écriture (acceptées, refusées, confirmées)."""

    max_history_points: int = 120
    """Nombre maximal de points renvoyés par l'outil historique (budget de contexte du LLM)."""
