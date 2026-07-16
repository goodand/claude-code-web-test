from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _fake_legacy_module() -> ModuleType:
    module = ModuleType("clova_gate_schema_agent")
    module.MAIN_CLAIM_SCHEMA = {"type": "object"}
    module.SYSTEM_GATE = "legacy system"
    module.GATES = [{"gate_id": "G090"}]

    def build_gate_prompt(article, claim, gate, previous_logs):
        return json.dumps(
            {
                "gate": gate,
                "article": article,
                "claim": claim,
                "previous_gate_logs": previous_logs,
                "decision_rules": ["legacy rule"],
            },
            ensure_ascii=False,
        )

    def run_gates_for_claim(client, article, claim):
        claim["final_status"] = claim.get("final_status", "failed")
        return claim

    module.build_gate_prompt = build_gate_prompt
    module.run_gates_for_claim = run_gates_for_claim
    module.LLMClient = object
    module.LLMConfig = object
    module.build_main_claim_for_passed = lambda *args, **kwargs: None
    module.run_pipeline = lambda *args, **kwargs: None
    module.load_json = lambda *args, **kwargs: None
    module.save_json = lambda *args, **kwargs: None
    module.parse_args = lambda: None
    module.main = lambda: None
    return module


def test_wrapper_uses_saved_legacy_prompt_without_recursion(monkeypatch) -> None:
    fake = _fake_legacy_module()
    monkeypatch.setitem(sys.modules, "clova_gate_schema_agent", fake)
    sys.modules.pop("a_type_gate_schema_agent", None)

    wrapper = importlib.import_module("a_type_gate_schema_agent")
    prompt = json.loads(wrapper.build_gate_prompt({}, {}, wrapper.GATES[0], []))

    assert prompt["judgment_scope"]["gate_scope"] == "A"
    assert prompt["decision_rules"] != ["legacy rule"]
    assert fake.GATES == wrapper.GATES


def test_wrapper_marks_gate_rejection_as_a_type(monkeypatch) -> None:
    fake = _fake_legacy_module()
    monkeypatch.setitem(sys.modules, "clova_gate_schema_agent", fake)
    sys.modules.pop("a_type_gate_schema_agent", None)

    wrapper = importlib.import_module("a_type_gate_schema_agent")
    result = wrapper.run_gates_for_claim(None, {}, {"final_status": "failed"})

    assert result["judgment_type"] == "A"
