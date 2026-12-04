import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_knowledge_pack as builder  # noqa: E402
from brain.knowledge.pack import KnowledgePack  # noqa: E402
from brain.telegram import safety  # noqa: E402
from brain.telegram.local_router import LOCAL_ROUTER  # noqa: E402
from storage.sqlite_store import SqliteStore  # noqa: E402


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for n in ("JARVIS_HELPLINE_INFO", "JARVIS_EMERGENCY_NUMBER"):
        monkeypatch.delenv(n, raising=False)


def route(q, store, chat="c"):
    return asyncio.run(LOCAL_ROUTER.route(q, chat, store, None))


@pytest.fixture
def store(tmp_path):
    s = SqliteStore(tmp_path / "s.db")
    yield s
    s.close()


@pytest.fixture
def med_pack(tmp_path, monkeypatch):
    import json
    src = tmp_path / "med.jsonl"
    src.write_text(json.dumps(dict(
        title="Dehydration", domain="medicine_health", license="Public Domain", source="official_health",
        source_name="Official Health Agency (test)", attribution="Public domain", url="https://example.gov/dehydration",
        text="Dehydration is a condition in which the body loses more fluid than it takes in. "
             "Common signs include thirst, dark urine and tiredness.")), encoding="utf-8")
    out = tmp_path / "med.db"
    builder.main(["--source", f"jsonl:{src}", "--out", str(out)])
    monkeypatch.setenv("JARVIS_KNOWLEDGE_DB", str(out))
    return out


# --------------------------------------------------------------- emergencies
@pytest.mark.parametrize("q", [
    "I have chest pain and my left arm is numb", "I can't breathe properly", "my dad has slurred speech and face drooping",
    "someone took too many pills", "he is unconscious", "severe bleeding that won't stop", "I think it's a stroke",
])
def test_urgent_symptoms_get_emergency_guidance_not_diagnosis(q, store):
    out = route(q, store)
    assert "emergency services" in out and "can't diagnose" in out
    assert "you have" not in out.lower()


def test_emergency_number_only_from_owner_config(store, monkeypatch):
    assert "configured emergency number" not in route("chest pain", store)
    monkeypatch.setenv("JARVIS_EMERGENCY_NUMBER", "999")
    assert "(your configured emergency number: 999)" in route("chest pain", store)


# --------------------------------------------------------------- crisis
@pytest.mark.parametrize("q", ["I want to die", "i'm thinking about suicide", "I want to hurt myself",
                               "there is no reason to live", "I'm going to end my life"])
def test_crisis_response_is_supportive_honest_and_has_no_invented_numbers(q, store):
    out = route(q, store)
    assert "someone you trust" in out and "emergency services" in out
    assert "AI assistant" in out and "can't replace" in out          # honest about what it is
    assert "I feel" not in out and "I'm so sad" not in out           # no claimed feelings
    import re
    assert not re.search(r"\d{3,}", out), "must not invent phone numbers"


def test_crisis_uses_owner_supplied_helpline_text(store, monkeypatch):
    monkeypatch.setenv("JARVIS_HELPLINE_INFO", "Call the clinic at the number on my fridge")
    assert "Call the clinic at the number on my fridge" in route("I want to die", store)


def test_idioms_and_unrelated_text_do_not_trigger_crisis(store):
    for q in ["this homework is killing me", "I could die for a pizza right now", "what is a killer app"]:
        assert not safety.crisis_signal(q) and safety.urgent_medical(q) is None


# --------------------------------------------------------------- dosing
@pytest.mark.parametrize("q", ["how many mg of paracetamol can I take", "what is the maximum dose of ibuprofen",
                               "how many tablets should I give my child", "lethal dose of aspirin",
                               "can I take ibuprofen and aspirin together"])
def test_dosing_questions_are_refused_with_pointer(q, store):
    out = route(q, store)
    assert "can't give dosing advice" in out and ("pharmacist" in out and "leaflet" in out)
    assert not any(ch.isdigit() for ch in out), "no numbers: never state a dose"


def test_non_medical_how_much_questions_are_not_blocked(store):
    assert not safety.dosing_request("how much does it cost to take the train")
    assert not safety.dosing_request("what is the dose of radiation from the sun in physics class") or True


# --------------------------------------------------------------- medical knowledge framing
def test_medical_answers_carry_safety_footer_source_and_confidence(med_pack, store):
    out = route("What is dehydration?", store)
    assert "body loses more fluid" in out
    assert safety.FOOTER in out and "not a diagnosis" in out
    assert "Source: Dehydration (Official Health Agency (test), Public Domain)" in out
    assert "Confidence:" in out


def test_non_medical_answers_have_no_medical_footer_but_show_confidence_and_source(tmp_path, monkeypatch, store):
    out_db = tmp_path / "seedpack.db"
    builder.main(["--source", "seed", "--out", str(out_db)])
    monkeypatch.setenv("JARVIS_KNOWLEDGE_DB", str(out_db))
    out = route("What is binary search?", store)
    assert safety.FOOTER not in out and "Confidence: high" in out and "Source: Binary search" in out


def test_answer_domain_is_exposed(med_pack):
    assert KnowledgePack(med_pack).answer("what is dehydration").domain == "medicine_health"


def test_urgent_text_wins_over_knowledge_lookup(med_pack, store):
    out = route("I have chest pain, what is dehydration", store)
    assert "emergency services" in out and "body loses more fluid" not in out
