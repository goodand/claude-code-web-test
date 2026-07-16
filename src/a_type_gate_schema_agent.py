#!/usr/bin/env python3
"""A형 판단불가 전용 5-Gate 순차 러너.

기존 clova_gate_schema_agent의 API 클라이언트, 출력 schema, repair 로직은 그대로
재사용하고 Gate 정의와 판정 프롬프트만 A형 정책으로 교체한다.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import clova_gate_schema_agent as legacy
from gate_policy import DECISION_RULES, GATES, SYSTEM_POLICY, judgment_type_for_status


# 기존 실행 엔진이 참조하는 module global을 공통 A형 정책으로 교체한다.
legacy.GATES = GATES
legacy.SYSTEM_GATE = f"{legacy.SYSTEM_GATE}\n\n{SYSTEM_POLICY}"


def build_gate_prompt(
    article: Dict[str, Any],
    claim: Dict[str, Any],
    gate: Dict[str, str],
    previous_logs: List[Dict[str, Any]],
) -> str:
    """기존 출력 형식을 유지하면서 A형 전용 판정 규칙을 전달한다."""
    safe_article = {
        "article_id": article.get("article_id"),
        "title": article.get("title"),
        "published_date": article.get("published_date"),
        "url": article.get("url"),
        "section": article.get("section"),
    }
    payload = {
        "gate": gate,
        "article": safe_article,
        "claim": {
            "claim_id": claim.get("claim_id"),
            "claim_original": claim.get("claim_original"),
            "extracted_numbers": claim.get("extracted_numbers", []),
            "claim_context_before": claim.get("claim_context_before"),
            "claim_context_after": claim.get("claim_context_after"),
        },
        "previous_gate_logs": previous_logs,
        "judgment_scope": {
            "handled_here": "A형: 주장 자체가 수치형 검증에 부적합",
            "handled_later": "B형: KOSIS API/DB만으로 데이터셋 또는 값을 찾지 못함",
        },
        "required_output_schema": {
            "gate_id": gate["gate_id"],
            "gate_name": gate["gate_name"],
            "decision": "pass | fail | needs_review",
            "reason_code": "UPPER_SNAKE_CASE",
            "reason_detail": "claim 자체의 구조적 통과/실패 이유",
            "evidence_span": "판정 근거가 되는 원문 일부",
            "confidence": "0.0~1.0 number",
            "normalized_patch": {
                "extracted_numbers": [
                    {
                        "raw": "원문 그대로의 수치 표현",
                        "normalized_value": "number. 단위 배수를 적용한 최종 값",
                        "unit": "string. 예: USD, KRW, percent, count",
                        "scale": "number 또는 null",
                        "role": "main_value | comparison_value | period_value | context",
                    }
                ]
            },
        },
        "decision_rules": DECISION_RULES,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


legacy.build_gate_prompt = build_gate_prompt

_original_run_gates_for_claim = legacy.run_gates_for_claim
_original_build_main_claim_for_passed = legacy.build_main_claim_for_passed


def run_gates_for_claim(client, article, claim):
    result = _original_run_gates_for_claim(client, article, claim)

    # 각 호출은 GATES 순서대로 수행되므로 모델이 잘못 돌려준 ID/이름은 코드 값으로 고정한다.
    for gate, log in zip(GATES, result.get("gate_logs", [])):
        log["gate_id"] = gate["gate_id"]
        log["gate_name"] = gate["gate_name"]

    blocked = next(
        (log for log in result.get("gate_logs", []) if log.get("decision") != "pass"),
        None,
    )
    result["failed_gate"] = blocked.get("gate_id") if blocked else None
    result["judgment_type"] = judgment_type_for_status(result.get("final_status"))
    return result


def build_main_claim_for_passed(client, article, claim, max_repair=5):
    result = _original_build_main_claim_for_passed(
        client,
        article,
        claim,
        max_repair=max_repair,
    )
    result["judgment_type"] = judgment_type_for_status(result.get("final_status"))
    return result


# legacy.run_pipeline이 module global을 조회하므로 wrapper를 주입하면 기존 CLI 전체가 재사용된다.
legacy.run_gates_for_claim = run_gates_for_claim
legacy.build_main_claim_for_passed = build_main_claim_for_passed


def main() -> None:
    legacy.main()


if __name__ == "__main__":
    main()
