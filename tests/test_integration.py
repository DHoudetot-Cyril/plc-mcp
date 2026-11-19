"""Bout en bout : vrai simulateur OPC UA <-> client OPC UA <-> serveur MCP <-> client MCP (en mémoire)."""

import json
import socket
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from mcp import Client

from plc_mcp.config import Settings
from plc_mcp.server import build_server
from plc_mcp.simulator.model import last_night_incident
from plc_mcp.simulator.server import PlcSimulator

TZ = ZoneInfo("Europe/Paris")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
async def simulator():
    endpoint = f"opc.tcp://127.0.0.1:{free_port()}/plc-mcp/"
    sim = PlcSimulator(endpoint, tick=0.2, backfill=timedelta(hours=30), tz="Europe/Paris")
    await sim.start()
    yield sim
    await sim.stop()


@pytest.fixture(scope="module")
async def mcp_server(simulator, tmp_path_factory):
    settings = Settings(
        _env_file=None,
        endpoint=simulator.endpoint,
        write_enabled=True,
        audit_log=tmp_path_factory.mktemp("logs") / "audit.jsonl",
    )
    server = build_server(settings)
    yield server
    await server.plc.disconnect()


class OneShotClient:
    """Ouvre une session MCP par appel.

    Une session gardée ouverte dans une fixture async serait fermée depuis une autre tâche que celle
    qui l'a ouverte, ce qu'anyio refuse. En mémoire, ouvrir une session coûte quelques millisecondes.
    """

    def __init__(self, server) -> None:
        self.server = server

    def __getattr__(self, method):
        async def run(*args, **kwargs):
            async with Client(self.server) as c:
                return await getattr(c, method)(*args, **kwargs)

        return run


@pytest.fixture
def client(mcp_server):
    return OneShotClient(mcp_server)


async def call(client, tool, **args):
    result = await client.call_tool(tool, args)
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def call_error(client, tool, **args) -> str:
    result = await client.call_tool(tool, args)
    assert result.is_error
    return result.content[0].text


async def test_tools_are_exposed(client):
    names = {t.name for t in (await client.list_tools()).tools}
    assert {
        "lire_variable",
        "lister_alarmes",
        "historique",
        "journal_evenements",
        "ecrire_variable",
        "confirmer_ecriture",
        "generer_documentation",
    } <= names


async def test_variables_are_discovered_by_browsing(client):
    data = await call(client, "lister_variables")
    paths = {v["path"]: v for v in data["variables"]}
    assert len(paths) == 21
    temp = paths["Four2.Temperature"]
    assert temp["unit"] == "°C" and temp["low"] == 0 and temp["high"] == 300 and not temp["plc_writable"]
    assert paths["Four2.Consigne"]["ecriture_mcp_possible_maintenant"] is True
    run_cmd = paths["Ligne.CommandeMarche"]
    assert run_cmd["plc_writable"] and not run_cmd["en_liste_blanche_mcp"]


async def test_read_oven_temperature(client):
    data = await call(client, "lire_variable", chemin="four2.temperature")  # casse tolérée
    assert data["variable"] == "Four2.Temperature"
    assert 195 < data["valeur"] < 225 and data["unite"] == "°C" and data["qualite"] == "Good"


async def test_unknown_variable_suggests_close_names(client):
    text = await call_error(client, "lire_variable", chemin="Four2.Temprature")
    assert "Variable inconnue" in text and "Four2.Temperature" in text


async def test_no_active_alarm_now(client):
    data = await call(client, "lister_alarmes")
    assert data["nb_actives"] == 0 and len(data["inactives"]) == 5


async def test_why_did_the_line_stop_last_night(client):
    incident = last_night_incident(datetime.now(TZ).replace(tzinfo=None))
    data = await call(
        client,
        "journal_evenements",
        debut=(incident - timedelta(hours=1)).isoformat(),
        fin=(incident + timedelta(hours=2)).isoformat(),
    )
    assert data["nb_arrets"] == 1
    stop = data["arrets"][0]
    assert stop["cause"] == "sur-température four"
    assert "1 h" in stop["duree"]
    assert any("ALARME Four2_SurTemperature apparue" in line for line in data["chronologie"])
    assert stop["alarmes_declenchantes"] == ["Alarmes.Four2_SurTemperature"]
    assert "Four2.PuissanceChauffe" in stop["variables_a_examiner"]


async def test_history_shows_the_temperature_spike(client):
    incident = last_night_incident(datetime.now(TZ).replace(tzinfo=None))
    data = await call(
        client,
        "historique",
        chemin="Four2.Temperature",
        debut=incident.isoformat(),
        fin=(incident + timedelta(minutes=30)).isoformat(),
    )
    assert data["max"]["valeur"] > 225
    assert len(data["points"]) <= 120


async def test_constant_setpoint_history(client):
    # Fenêtre passée sans écriture : l'historique n'a aucun point, la valeur doit être déduite
    now = datetime.now(TZ).replace(tzinfo=None)
    window = {"debut": (now - timedelta(hours=20)).isoformat(), "fin": (now - timedelta(hours=19)).isoformat()}
    data = await call(client, "historique", chemin="Four1.Consigne", **window)
    assert data["nb_points"] == 0 and data["valeur_constante"] == 180.0


async def test_discrete_history(client):
    data = await call(client, "historique", chemin="Ligne.EnMarche", periode="30h")
    assert data["nb_changements"] >= 2  # au moins l'arrêt de la nuit et la reprise


async def test_guarded_write_flow(client, simulator):
    refused = await call_error(client, "ecrire_variable", chemin="Ligne.CommandeMarche", valeur=False)
    assert "liste blanche" in refused
    too_hot = await call_error(client, "ecrire_variable", chemin="Four2.Consigne", valeur=260)
    assert "maximale" in too_hot

    pending = await call(client, "ecrire_variable", chemin="Four2.Consigne", valeur=205)
    assert pending["statut"] == "en_attente_de_confirmation"
    assert simulator.line.oven2.setpoint == 210.0  # rien n'est écrit avant confirmation

    done = await call(client, "confirmer_ecriture", jeton=pending["jeton"])
    assert done["valeur_relue"] == 205.0
    # Le jeton est à usage unique
    assert "Jeton inconnu" in await call_error(client, "confirmer_ecriture", jeton=pending["jeton"])


async def test_resources(client):
    result = await client.read_resource("plc://variables/Four1.Consigne")
    data = json.loads(result.contents[0].text)
    assert data["path"] == "Four1.Consigne" and data["valeur"] == 180.0
    policy = json.loads((await client.read_resource("plc://politique-ecriture")).contents[0].text)
    assert policy["ecriture_activee"] is True and "Four2.Consigne" in policy["liste_blanche"]


async def test_generated_documentation(client):
    result = await client.call_tool("generer_documentation", {})
    md = result.content[0].text
    assert md.startswith("# Fiche des variables : LigneProduction")
    assert "## Four2" in md and "`Four2.Temperature`" in md and "bloquées par le serveur MCP" in md
