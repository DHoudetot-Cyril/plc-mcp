"""Client automate OPC UA : découverte des variables, lecture, historique, écriture.

Ce module ne connaît rien du simulateur. Il découvre les variables en parcourant
l'espace d'adresses (browse), comme il le ferait sur un vrai automate.
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import logging
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from asyncua import Client, Node, ua

log = logging.getLogger(__name__)


class PlcError(Exception):
    """Erreur présentable telle quelle à l'utilisateur (variable inconnue, automate injoignable...)."""


@dataclass(frozen=True)
class Variable:
    path: str  # "Four2.Temperature"
    node_id: str  # "ns=2;s=Four2.Temperature"
    data_type: str  # "Double", "Boolean", "Int32"...
    description: str
    unit: str | None
    low: float | None
    high: float | None
    plc_writable: bool  # droit d'écriture accordé par l'automate lui-même
    historized: bool

    @property
    def folder(self) -> str:
        return self.path.split(".", 1)[0]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Reading:
    path: str
    value: Any
    timestamp: datetime | None
    quality: str  # "Good", "Bad..." (nom du StatusCode OPC UA)


class OpcUaPlc:
    """Connexion paresseuse et réutilisable à un automate OPC UA."""

    def __init__(self, endpoint: str, namespace_uri: str, root: str, timeout: float = 5.0) -> None:
        self.endpoint = endpoint
        self.namespace_uri = namespace_uri
        self.root = root
        self.timeout = timeout
        self._client: Client | None = None
        self._ns: int | None = None
        self._catalog: dict[str, Variable] = {}
        self._nodes: dict[str, Node] = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ connexion
    async def connect(self) -> None:
        async with self._lock:
            if self._client is not None:
                return
            client = Client(self.endpoint, timeout=self.timeout)
            try:
                await client.connect()
            except (OSError, TimeoutError, ua.UaError) as exc:
                raise PlcError(f"Automate injoignable sur {self.endpoint} : {exc}") from exc
            self._client = client
            try:
                try:
                    self._ns = await client.get_namespace_index(self.namespace_uri)
                except ValueError as exc:
                    raise PlcError(f"Espace de noms {self.namespace_uri} absent de l'automate.") from exc
                await self._browse()
            except Exception:
                await self._drop()
                raise
            log.info("Connecté à %s : %d variables découvertes", self.endpoint, len(self._catalog))

    async def disconnect(self) -> None:
        async with self._lock:
            await self._drop()

    async def _drop(self) -> None:
        if self._client is not None:
            with contextlib.suppress(Exception):  # connexion déjà perdue
                await self._client.disconnect()
        self._client = None
        self._catalog = {}
        self._nodes = {}

    async def _call(self, fn, *args, **kwargs):
        """Exécute une opération ; en cas de coupure, se reconnecte une fois et réessaie."""
        await self.connect()
        try:
            return await fn(*args, **kwargs)
        except (ConnectionError, OSError, TimeoutError, ua.UaError) as exc:
            if isinstance(exc, ua.UaStatusCodeError) and not _is_connection_error(exc):
                raise
            log.warning("Connexion perdue (%s), reconnexion...", exc)
            await self.disconnect()
            await self.connect()
            return await fn(*args, **kwargs)

    # ------------------------------------------------------------------ découverte
    async def _browse(self) -> None:
        assert self._client is not None
        objects = self._client.nodes.objects
        try:
            root = await objects.get_child(f"{self._ns}:{self.root}")
        except ua.UaStatusCodeError as exc:
            raise PlcError(f"Nœud « {self.root} » introuvable sous Objects dans {self.namespace_uri}.") from exc
        catalog: dict[str, Variable] = {}
        nodes: dict[str, Node] = {}

        async def walk(node: Node, prefix: str) -> None:
            for child in await node.get_children(refs=ua.ObjectIds.HierarchicalReferences):
                node_class = await child.read_node_class()
                name = (await child.read_browse_name()).Name
                path = f"{prefix}.{name}" if prefix else name
                if node_class == ua.NodeClass.Object:
                    await walk(child, path)
                elif node_class == ua.NodeClass.Variable:
                    catalog[path] = await self._describe(child, path)
                    nodes[path] = child

        await walk(root, "")
        self._catalog = dict(sorted(catalog.items()))
        self._nodes = nodes

    async def _describe(self, node: Node, path: str) -> Variable:
        description = (await node.read_description()).Text or ""
        data_type = await node.read_data_type_as_variant_type()
        access = (await node.read_attribute(ua.AttributeIds.UserAccessLevel)).Value.Value
        historizing = (await node.read_attribute(ua.AttributeIds.Historizing)).Value.Value
        unit = low = high = None
        for prop in await node.get_properties():
            name = (await prop.read_browse_name()).Name
            if name == "EngineeringUnits":
                unit = (await prop.read_value()).DisplayName.Text
            elif name == "EURange":
                rng = await prop.read_value()
                low, high = rng.Low, rng.High
        return Variable(
            path=path,
            node_id=node.nodeid.to_string(),
            data_type=data_type.name,
            description=description,
            unit=unit,
            low=low,
            high=high,
            plc_writable=bool(access & ua.AccessLevel.CurrentWrite.mask),
            historized=bool(historizing),
        )

    async def catalog(self) -> dict[str, Variable]:
        await self.connect()
        return self._catalog

    async def variable(self, path: str) -> Variable:
        catalog = await self.catalog()
        if path in catalog:
            return catalog[path]
        # Tolérance : casse et séparateurs (« four2/temperature »).
        normalized = path.replace("/", ".").replace(" ", "").lower()
        for known in catalog:
            if known.lower() == normalized:
                return catalog[known]
        suggestions = difflib.get_close_matches(path, list(catalog), n=3, cutoff=0.4)
        hint = f" Vouliez-vous dire : {', '.join(suggestions)} ?" if suggestions else ""
        raise PlcError(f"Variable inconnue : « {path} ».{hint} Utilisez lister_variables pour la liste.")

    # ------------------------------------------------------------------ lecture
    async def read(self, paths: list[str]) -> list[Reading]:
        variables = [await self.variable(p) for p in paths]

        async def do() -> list[Reading]:
            assert self._client is not None
            nodes = [self._nodes[v.path] for v in variables]
            values = await self._client.read_attributes(nodes, ua.AttributeIds.Value)
            return [
                Reading(v.path, dv.Value.Value if dv.Value else None, dv.SourceTimestamp, dv.StatusCode.name)
                for v, dv in zip(variables, values, strict=True)
            ]

        return await self._call(do)

    async def history(self, path: str, start: datetime, end: datetime) -> tuple[Any, list[tuple[datetime, Any]]]:
        """Historique brut sur [start, end] + la dernière valeur connue avant ``start``."""
        var = await self.variable(path)
        if not var.historized:
            raise PlcError(f"La variable {var.path} n'est pas historisée par l'automate.")

        async def do():
            node = self._nodes[var.path]
            values = await node.read_raw_history(start, end)
            before = await node.read_raw_history(start, start - timedelta(days=30), numvalues=1)
            initial = before[0].Value.Value if before else None
            points = [
                (
                    dv.SourceTimestamp.replace(tzinfo=UTC) if dv.SourceTimestamp.tzinfo is None else dv.SourceTimestamp,
                    dv.Value.Value,
                )
                for dv in values
            ]
            return initial, points

        return await self._call(do)

    # ------------------------------------------------------------------ écriture
    async def write(self, path: str, value: Any) -> None:
        """Écriture brute. Les garde-fous sont dans ``guards.py`` : ne pas appeler directement."""
        var = await self.variable(path)
        variant_type = getattr(ua.VariantType, var.data_type)

        async def do() -> None:
            await self._nodes[var.path].write_value(ua.Variant(value, variant_type))

        try:
            await self._call(do)
        except ua.UaStatusCodeError as exc:
            raise PlcError(f"L'automate a refusé l'écriture de {var.path} : {exc}") from exc


def _is_connection_error(exc: ua.UaStatusCodeError) -> bool:
    return exc.code in {
        ua.StatusCodes.BadConnectionClosed,
        ua.StatusCodes.BadSessionClosed,
        ua.StatusCodes.BadSessionIdInvalid,
        ua.StatusCodes.BadSecureChannelClosed,
        ua.StatusCodes.BadServerNotConnected,
        ua.StatusCodes.BadCommunicationError,
    }
