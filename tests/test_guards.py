import json
from pathlib import Path

import pytest

from plc_mcp.guards import WritePolicy, WriteRefused, WriteRule
from plc_mcp.plc import Variable

POLICY_FILE = Path(__file__).parents[1] / "config" / "ecriture.yaml"


def var(path="Four2.Consigne", data_type="Double", plc_writable=True) -> Variable:
    return Variable(path, f"ns=2;s={path}", data_type, "", "°C", 150, 240, plc_writable, True)


@pytest.fixture
def policy(tmp_path) -> WritePolicy:
    rules = {
        "Four2.Consigne": WriteRule(min=180, max=230, max_step=10),
        "Ligne.Recette": WriteRule(min=1, max=5),
        "Ligne.Mode": WriteRule(),
    }
    return WritePolicy(enabled=True, rules=rules, ttl_s=60, audit_path=tmp_path / "audit.jsonl")


def test_read_only_by_default():
    policy = WritePolicy.load(POLICY_FILE, enabled=False)
    with pytest.raises(WriteRefused, match="lecture seule.*figure dans la liste blanche"):
        policy.request(var(), 210.0, 205.0)
    with pytest.raises(WriteRefused, match="ne figure de toute façon pas"):
        policy.request(var("Ligne.CommandeMarche", "Boolean"), True, False)


def test_shipped_policy_blocks_run_command():
    policy = WritePolicy.load(POLICY_FILE, enabled=True)
    assert policy.is_whitelisted("Four2.Consigne")
    assert not policy.is_whitelisted("Ligne.CommandeMarche")


def test_not_whitelisted(policy):
    with pytest.raises(WriteRefused, match="liste blanche"):
        policy.request(var("Ligne.CommandeMarche", "Boolean"), False, True)


def test_plc_read_only_wins_over_whitelist(policy):
    with pytest.raises(WriteRefused, match="lecture seule"):
        policy.request(var(plc_writable=False), 210.0, 205.0)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (170.0, "minimale"),
        (240.0, "maximale"),
        (225.0, "trop brutale"),
        ("abc", "attend un nombre"),
        (True, "booléen"),
        (float("nan"), "non finie"),
    ],
)
def test_bad_values_are_refused(policy, value, message):
    with pytest.raises(WriteRefused, match=message):
        policy.request(var(), 210.0, value)


def test_integer_bounds_are_checked(policy):
    v = var("Ligne.Recette", "Int32")
    with pytest.raises(WriteRefused, match="maximale"):
        policy.request(v, 1, 9)
    with pytest.raises(WriteRefused, match="entier"):
        policy.request(v, 1, 2.5)
    assert policy.request(v, 1, "3").new_value == 3


def test_boolean_coercion(policy):
    v = var("Ligne.Mode", "Boolean")
    assert policy.request(v, False, "vrai").new_value is True
    with pytest.raises(WriteRefused):
        policy.request(v, False, 2)


def test_two_step_confirmation_single_use(policy):
    pending = policy.request(var(), 210.0, "205,5")  # virgule décimale acceptée
    assert pending.new_value == 205.5
    assert policy.confirm(pending.token) is pending
    with pytest.raises(WriteRefused, match="Jeton inconnu"):
        policy.confirm(pending.token)


def test_expired_token_is_refused(policy, monkeypatch):
    pending = policy.request(var(), 210.0, 205.0)
    import plc_mcp.guards as guards

    real = guards.time.monotonic
    monkeypatch.setattr(guards.time, "monotonic", lambda: real() + 3600)
    with pytest.raises(WriteRefused):
        policy.confirm(pending.token)


def test_everything_is_audited(policy):
    with pytest.raises(WriteRefused):
        policy.request(var(), 210.0, 999.0)
    pending = policy.request(var(), 210.0, 205.0)
    policy.confirm(pending.token)
    policy.record_result(pending, ok=True)
    statuses = [json.loads(line)["statut"] for line in policy.audit_path.read_text().splitlines()]
    assert statuses == ["refusee", "demandee", "ecrite"]
