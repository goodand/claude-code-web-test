#!/usr/bin/env python3
"""뉴스 수치 주장 검증 파이프라인의 최소 LangGraph 버전.

그래프:
    START ──▶ run_gates ──(passed)──▶ build_main_claim ──▶ END
                   │
                   └──(failed / needs_review)──────────────▶ END

Gate 시퀀스를 한 번의 LLM 호출로 평가한다. Gate는 claim 자체의 수치형 검증
가능성(A형 판단불가)만 다루며, KOSIS 조회 실패(B형)는 후단 검증 단계의 책임이다.
main_claim schema는 기존 순차 러너에서 가져와 중복을 피한다.

Run:
  python langgraph_pipeline.py --input gate_input_article_03.json \
      --output langgraph_output.json --limit 1
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, TypedDict

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph

from clova_gate_schema_agent import MAIN_CLAIM_SCHEMA
from gate_policy import GATES, SYSTEM_POLICY, judgment_type_for_status

KST = timezone(timedelta(hours=9))


# -----------------------------
# State
# -----------------------------

class ClaimState(TypedDict, total=False):
    """그래프를 따라 흐르는 단일 주장의 상태."""

    article: Dict[str, Any]
    claim_id: str
    claim_original: str
    extracted_numbers: List[Dict[str, Any]]
    gate_logs: List[Dict[str, Any]]
    final_status: str
    judgment_type: Optional[str]
    failed_gate: Optional[str]
    main_claim: Optional[Dict[str, Any]]


# -----------------------------
# 출력 스키마 (structured output으로 강제)
# -----------------------------

GATE_RUN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "gate_logs": {
            "type": "array",
            "description": "G010부터 G050까지 순서대로 평가한 로그. 처음 통과하지 못한 Gate에서 멈춘다.",
            "items": {
                "type": "object",
                "properties": {
                    "gate_id": {"type": "string"},
                    "decision": {"type": "string", "enum": ["pass", "fail", "needs_review"]},
                    "reason_code": {"type": "string"},
                    "reason_detail": {"type": "string"},
                    "evidence_span": {"type": ["string", "null"]},
                },
                "required": ["gate_id", "decision", "reason_code", "reason_detail"],
            },
        },
        "extracted_numbers": {
            "type": "array",
            "description": "G020을 통과했다면 정규화된 수치. 아니면 빈 배열.",
            "items": {
                "type": "object",
                "properties": {
                    "raw": {"type": "string"},
                    "normalized_value": {"type": "number"},
                    "unit": {"type": "string"},
                    "scale": {"type": ["number", "null"]},
                    "role": {
                        "type": "string",
                        "enum": ["main_value", "comparison_value", "period_value", "context"],
                    },
                },
                "required": ["raw", "normalized_value", "unit", "role"],
            },
        },
        "final_status": {"type": "string", "enum": ["passed", "failed", "needs_review"]},
        "failed_gate": {"type": ["string", "null"]},
    },
    "required": ["gate_logs", "extracted_numbers", "final_status"],
}


SYSTEM_GATES = f"""
너는 한국어 뉴스의 수치형 주장을 검증 가능한지 판정하는 엄격한 판정기다.
주어진 Gate를 G010부터 순서대로 평가한다.
어떤 Gate에서 fail 또는 needs_review가 나오면 거기서 멈추고, 그 이후 Gate는 평가하지 않는다.
모든 Gate를 통과하면 final_status를 passed로 둔다.
G020을 통과했다면 extracted_numbers를 반드시 채운다. 단위 배수를 모두 적용한 최종 값을 넣는다.
예: "6838억 달러" → normalized_value 683800000000, unit USD, scale 100000000

{SYSTEM_POLICY}
""".strip()

SYSTEM_SCHEMA = """
너는 Gate를 모두 통과한 수치형 주장을 고정된 main_claim schema로 변환하는 정규화기다.
모르는 값은 억지로 만들지 말고 null 또는 unknown을 쓴다. 단 required 필드는 반드시 채운다.
source_context.candidate_sources는 검색 후보일 뿐 실제 KOSIS 매칭 완료를 의미하지 않는다.
verification_result.status는 외부 통계 대조 전이므로 not_started로 둔다.
""".strip()


# -----------------------------
# Nodes
# -----------------------------

def make_run_gates(llm: ChatGoogleGenerativeAI):
    model = llm.with_structured_output(GATE_RUN_SCHEMA)

    def run_gates(state: ClaimState) -> Dict[str, Any]:
        print(f"  [run_gates] {state['claim_id']}", file=sys.stderr)

        prompt = json.dumps(
            {
                "article": {
                    "title": state["article"].get("title"),
                    "published_date": state["article"].get("published_date"),
                },
                "claim_original": state["claim_original"],
                "judgment_scope": {
                    "handled_here": "A형: 주장 자체가 수치형 검증에 부적합",
                    "handled_later": "B형: KOSIS API/DB만으로 데이터셋 또는 값을 찾지 못함",
                },
                "gates": GATES,
            },
            ensure_ascii=False,
            indent=2,
        )
        result = model.invoke([("system", SYSTEM_GATES), ("human", prompt)])

        logs = result.get("gate_logs") or []
        expected_ids = [gate["gate_id"] for gate in GATES]
        actual_ids = [log.get("gate_id") for log in logs]
        valid_prefix = actual_ids == expected_ids[: len(actual_ids)]
        blocked = next((log for log in logs if log.get("decision") != "pass"), None)
        final_status = result.get("final_status", "needs_review")
        failed_gate: Optional[str] = None

        # 모델이 Gate 순서나 final_status를 모순되게 반환해도 코드 쪽에서 일관성을 보장한다.
        if not valid_prefix or len(logs) > len(GATES):
            final_status = "needs_review"
            mismatch_index = next(
                (
                    index
                    for index, gate_id in enumerate(actual_ids)
                    if index >= len(expected_ids) or gate_id != expected_ids[index]
                ),
                min(len(logs), len(expected_ids) - 1),
            )
            failed_gate = expected_ids[mismatch_index]
        elif blocked:
            final_status = "failed" if blocked.get("decision") == "fail" else "needs_review"
            failed_gate = blocked.get("gate_id")
        elif len(logs) != len(GATES):
            final_status = "needs_review"
            failed_gate = expected_ids[len(logs)]
        else:
            final_status = "passed"

        return {
            "gate_logs": logs,
            "extracted_numbers": result.get("extracted_numbers") or [],
            "final_status": final_status,
            "judgment_type": judgment_type_for_status(final_status),
            "failed_gate": failed_gate,
        }

    return run_gates


def make_build_main_claim(llm: ChatGoogleGenerativeAI):
    model = llm.with_structured_output(MAIN_CLAIM_SCHEMA)

    def build_main_claim(state: ClaimState) -> Dict[str, Any]:
        print(f"  [build_main_claim] {state['claim_id']}", file=sys.stderr)

        prompt = json.dumps(
            {
                "article": {
                    "article_id": state["article"].get("article_id"),
                    "title": state["article"].get("title"),
                    "published_date": state["article"].get("published_date"),
                },
                "claim_id": state["claim_id"],
                "claim_original": state["claim_original"],
                "extracted_numbers": state["extracted_numbers"],
                "gate_logs": state["gate_logs"],
            },
            ensure_ascii=False,
            indent=2,
        )
        main_claim = model.invoke([("system", SYSTEM_SCHEMA), ("human", prompt)])

        # 다음 단계가 main_claim만 떼어 써도 되도록 식별자를 원본에 맞춰 고정한다.
        main_claim["claim_id"] = state["claim_id"]
        main_claim["article_id"] = state["article"].get("article_id")
        main_claim["claim_original"] = state["claim_original"]
        main_claim.setdefault(
            "verification_result",
            {
                "status": "not_started",
                "matched_value": None,
                "matched_unit": None,
                "difference": None,
                "within_tolerance": None,
                "verdict": None,
                "source_used": None,
            },
        )
        return {"main_claim": main_claim}

    return build_main_claim


def route_after_gates(state: ClaimState) -> str:
    """A형 Gate를 모두 통과했을 때만 schema 정규화로 넘어간다."""
    return "build_main_claim" if state.get("final_status") == "passed" else END


def build_graph(llm: ChatGoogleGenerativeAI):
    graph = StateGraph(ClaimState)
    graph.add_node("run_gates", make_run_gates(llm))
    graph.add_node("build_main_claim", make_build_main_claim(llm))

    graph.add_edge(START, "run_gates")
    graph.add_conditional_edges("run_gates", route_after_gates, ["build_main_claim", END])
    graph.add_edge("build_main_claim", END)

    return graph.compile()


# -----------------------------
# CLI
# -----------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="뉴스 수치 주장 검증 — A형 5-Gate LangGraph 버전")
    parser.add_argument("--input", required=True, help="pack_claims.py가 만든 Gate 입력 JSON")
    parser.add_argument("--output", required=True)
    parser.add_argument("--limit", type=int, default=None, help="처리할 주장 수 상한")
    parser.add_argument("--model", default=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    parser.add_argument("--mermaid", action="store_true", help="그래프 구조만 출력하고 종료")
    return parser.parse_args()


def main() -> None:
    load_dotenv()
    args = parse_args()

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY가 필요하다")

    llm = ChatGoogleGenerativeAI(model=args.model, google_api_key=api_key, temperature=0.0)
    app = build_graph(llm)

    if args.mermaid:
        print(app.get_graph().draw_mermaid())
        return

    with open(args.input, encoding="utf-8") as file:
        data = json.load(file)

    print(f"[LangGraph] model={args.model}", file=sys.stderr)

    processed = 0
    for article in data.get("articles", []):
        for claim in article.get("numeric_claim_candidates", []):
            if args.limit is not None and processed >= args.limit:
                break

            result = app.invoke(
                {
                    "article": article,
                    "claim_id": claim["claim_id"],
                    "claim_original": claim["claim_original"],
                }
            )

            claim["extracted_numbers"] = result.get("extracted_numbers", [])
            claim["gate_logs"] = result.get("gate_logs", [])
            claim["final_status"] = result.get("final_status", "needs_review")
            claim["judgment_type"] = result.get("judgment_type")
            claim["failed_gate"] = result.get("failed_gate")
            claim["main_claim"] = result.get("main_claim")
            processed += 1

    data["pipeline_run_id"] = f"langgraph_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}"
    data["created_at"] = datetime.now(KST).isoformat(timespec="seconds")

    with open(args.output, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)

    print(f"saved: {args.output} (주장 {processed}개 처리)")


if __name__ == "__main__":
    main()
