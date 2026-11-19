from datetime import datetime

from plc_mcp.docgen import render_markdown
from plc_mcp.guards import WritePolicy, WriteRule
from plc_mcp.plc import Reading, Variable

VARS = [
    Variable("Four2.Temperature", "ns=2;s=a", "Double", "Température four 2", "°C", 0, 300, False, True),
    Variable("Four2.Consigne", "ns=2;s=b", "Double", "Consigne | four 2", "°C", 150, 240, True, True),
    Variable("Ligne.CommandeMarche", "ns=2;s=c", "Boolean", "", None, None, None, True, True),
    Variable("Alarmes.Bourrage", "ns=2;s=d", "Boolean", "Bourrage", None, None, None, False, True),
]
READINGS = {
    "Four2.Temperature": Reading("Four2.Temperature", 209.5, None, "Good"),
    "Alarmes.Bourrage": Reading("Alarmes.Bourrage", True, None, "Good"),
}


def render(enabled=True) -> str:
    policy = WritePolicy(enabled=enabled, rules={"Four2.Consigne": WriteRule(min=180, max=230, reason="Cuisson")})
    return render_markdown(VARS, READINGS, policy, "opc.tcp://plc:4840", datetime(2026, 11, 19, 10, 0))


def test_one_section_per_folder_and_every_variable_listed():
    md = render()
    for title in ("## Four2", "## Ligne", "## Alarmes"):
        assert title in md
    for v in VARS:
        assert f"`{v.path}`" in md


def test_access_column_distinguishes_plc_and_mcp_rights():
    md = render()
    assert "écriture (liste blanche)" in md
    assert "écriture automate, bloquée MCP" in md
    assert "bloquées par le serveur MCP** : `Ligne.CommandeMarche`" in md


def test_values_ranges_and_escaping():
    md = render()
    assert "| 209.5 |" in md and "150 … 240" in md
    assert "Consigne \\| four 2" in md  # le « | » ne casse pas le tableau


def test_active_alarms_and_undocumented_variables_are_flagged():
    md = render()
    assert "Alarmes actives | 1 : Alarmes.Bourrage" in md
    assert "Variables sans description" in md and "- `Ligne.CommandeMarche`" in md


def test_read_only_mode_is_visible():
    assert "(serveur en lecture seule)" in render(enabled=False)
