"""Simulateur d'automate : publie le modèle de ligne de production en OPC UA.

Chaque variable porte les métadonnées qu'un vrai automate OPC UA expose :
description, unité (``EngineeringUnits``), plage (``EURange``), droits d'accès
et historique (HistoryRead). Au démarrage, le simulateur rejoue les dernières
36 heures pour que l'historique contienne déjà des incidents à analyser.

Lancement : ``plc-sim`` (ou ``python -m plc_mcp.simulator.server``).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from asyncua import Node, Server, ua
from asyncua.server.history import HistoryDict

from plc_mcp.simulator.model import VARIABLES, ProductionLine, VarSpec, replay_history

log = logging.getLogger("plc-sim")

NAMESPACE_URI = "urn:plc-mcp:ligne-production"
ROOT_NAME = "LigneProduction"
HISTORY_PERIOD = timedelta(hours=48)

_VARIANT = {bool: ua.VariantType.Boolean, int: ua.VariantType.Int32, float: ua.VariantType.Double}


class PreloadableHistory(HistoryDict):
    """Historique en mémoire auquel on peut injecter des valeurs passées (rejeu du scénario)."""

    async def preload(self, node_id: ua.NodeId, values: list[ua.DataValue]) -> None:
        self._datachanges[node_id][:0] = values


class PlcSimulator:
    def __init__(
        self,
        endpoint: str = "opc.tcp://0.0.0.0:4840/plc-mcp/",
        tick: float = 1.0,
        backfill: timedelta = timedelta(hours=36),
        backfill_step: timedelta = timedelta(seconds=15),
        tz: str = "Europe/Paris",
        seed: int = 42,
    ) -> None:
        self.endpoint = endpoint
        self.tick = tick
        self.backfill = backfill
        self.backfill_step = backfill_step
        self.tz = ZoneInfo(tz)
        self.line = ProductionLine(seed=seed)
        self.server = Server()
        self.nodes: dict[str, Node] = {}
        self._task: asyncio.Task | None = None
        self._published: dict[str, bool | int | float] = {}

    async def start(self) -> None:
        await self.server.init()
        self.server.set_endpoint(self.endpoint)
        self.server.set_server_name("plc-mcp - simulateur de ligne de production")
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        storage = PreloadableHistory()
        self.server.iserver.history_manager.set_storage(storage)
        idx = await self.server.register_namespace(NAMESPACE_URI)

        # Rejeu du passé : l'état final du rejeu devient l'état courant.
        now_local = datetime.now(self.tz).replace(tzinfo=None)
        samples = replay_history(self.line, now_local - self.backfill, now_local, self.backfill_step)

        root = await self.server.nodes.objects.add_object(ua.NodeId(ROOT_NAME, idx), ua.QualifiedName(ROOT_NAME, idx))
        await root.write_attribute(
            ua.AttributeIds.Description,
            ua.DataValue(ua.Variant(ua.LocalizedText("Ligne de production simulée : 2 fours, 1 convoyeur"))),
        )
        folders: dict[str, Node] = {}
        current = self.line.snapshot()
        for spec in VARIABLES:
            folder_name, _ = spec.path.split(".", 1)
            if folder_name not in folders:
                folders[folder_name] = await root.add_folder(
                    ua.NodeId(folder_name, idx), ua.QualifiedName(folder_name, idx)
                )
            self.nodes[spec.path] = await self._add_variable(folders[folder_name], idx, spec, current[spec.path])

        await self.server.start()

        # Historique : on enregistre les nœuds, puis on injecte le passé rejoué.
        for spec in VARIABLES:
            node = self.nodes[spec.path]
            await self.server.historize_node_data_change(node, period=HISTORY_PERIOD)
            await storage.preload(node.nodeid, _to_datavalues(samples, spec, self.tz))

        self._published = dict(current)
        self._task = asyncio.create_task(self._run())
        log.info(
            "Simulateur prêt sur %s (%d variables, %d h d'historique)",
            self.endpoint,
            len(VARIABLES),
            self.backfill.total_seconds() // 3600,
        )

    async def _add_variable(self, folder: Node, idx: int, spec: VarSpec, value) -> Node:
        node = await folder.add_variable(
            ua.NodeId(spec.path, idx),
            ua.QualifiedName(spec.path.split(".", 1)[1], idx),
            ua.Variant(value, _VARIANT[spec.kind]),
        )
        await node.write_attribute(
            ua.AttributeIds.Description, ua.DataValue(ua.Variant(ua.LocalizedText(spec.description)))
        )
        if spec.unit:
            eu = ua.EUInformation(DisplayName=ua.LocalizedText(spec.unit), Description=ua.LocalizedText(spec.unit))
            await node.add_property(idx, "EngineeringUnits", eu)
        if spec.low is not None and spec.high is not None:
            await node.add_property(idx, "EURange", ua.Range(Low=float(spec.low), High=float(spec.high)))
        if spec.writable:
            await node.set_writable()
        return node

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.tick)
            try:
                await self.step()
            except Exception:  # le simulateur ne doit jamais s'arrêter sur une erreur ponctuelle
                log.exception("Erreur pendant un pas de simulation")

    async def step(self) -> None:
        """Un cycle automate : lecture des écritures clients, calcul, publication des sorties."""
        for spec in VARIABLES:
            if not spec.writable:
                continue
            value = await self.nodes[spec.path].read_value()
            if value != self._published[spec.path]:
                log.info("Écriture client : %s = %s (était %s)", spec.path, value, self._published[spec.path])
                self.line.apply_write(spec.path, value)
        self.line.step(self.tick)
        snapshot = self.line.snapshot()
        for spec in VARIABLES:
            value = snapshot[spec.path]
            await self.nodes[spec.path].write_value(ua.Variant(value, _VARIANT[spec.kind]))
        self._published = snapshot

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        await self.server.stop()


def _to_datavalues(samples, spec: VarSpec, tz: ZoneInfo) -> list[ua.DataValue]:
    """Convertit les échantillons rejoués en DataValue, en ne gardant que les changements de valeur."""
    out: list[ua.DataValue] = []
    last = object()
    for t_local, values in samples:
        value = values[spec.path]
        if value == last:
            continue
        last = value
        ts = t_local.replace(tzinfo=tz).astimezone(UTC)
        out.append(ua.DataValue(ua.Variant(value, _VARIANT[spec.kind]), SourceTimestamp=ts, ServerTimestamp=ts))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulateur d'automate OPC UA (ligne de production)")
    parser.add_argument("--endpoint", default=os.getenv("SIM_ENDPOINT", "opc.tcp://0.0.0.0:4840/plc-mcp/"))
    parser.add_argument("--tick", type=float, default=float(os.getenv("SIM_TICK", "1.0")))
    parser.add_argument("--backfill-hours", type=float, default=float(os.getenv("SIM_BACKFILL_HOURS", "36")))
    parser.add_argument("--tz", default=os.getenv("SIM_TZ", "Europe/Paris"))
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)

    async def run() -> None:
        sim = PlcSimulator(args.endpoint, args.tick, timedelta(hours=args.backfill_hours), tz=args.tz)
        await sim.start()
        try:
            await asyncio.Event().wait()
        finally:
            await sim.stop()

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
