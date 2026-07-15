"""
CLOVA 기반 순차 Gate Runner + Main Claim Schema Normalizer

Input:
  - 이전 단계에서 생성한 JSON
  - articles[].numeric_claim_candidates[] 형태 권장

Output:
  - 모든 claim 후보 + gate_logs 포함 JSON
  - Gate를 통과한 claim의 main_claim 포함

Environment variables:
  CLOVA_API_KEY   필수
  CLOVA_MODEL     선택, 기본값 HCX-003
  CLOVA_BASE_URL  선택, 기본값 https://clovastudio.stream.ntruss.com

Install:
  pip install requests python-dotenv jsonschema

Run:
  python clova_gate_schema_agent.py \
    --input numeric_claim_candidates.json \
    --output gate_schema_output.json
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests

try:
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    load_dotenv = None

try:
    from jsonschema import Draft202012Validator
except Exception:  # pragma: no cover
    Draft202012Validator = None


KST = timezone(timedelta(hours=9))


# -----------------------------
# 1) Gate definitions
# -----------------------------

GATES: List[Dict[str, str]] = [
    {
        "gate_id": "G010",
        "gate_name": "수치 포함 여부",
        "goal": "주장 원문에 숫자, 금액, 비율, 순위, 증감률, 배수, 기간 수치 등이 포함되어 있는지 판정한다.",
        "pass_condition": "검증 대상이 될 수 있는 수치 표현이 하나 이상 있다.",
        "fail_condition": "숫자가 없거나, 숫자가 전부 의미 없는 장식적 표현이다.",
    },
    {
        "gate_id": "G020",
        "gate_name": "주장성 여부",
        "goal": "문장이 기사 메타데이터, 날짜, 기자명, 전화번호, 주소, URL, 회사 소개가 아니라 사실 주장인지 판정한다.",
        "pass_condition": "수치가 특정 대상/지표/상태에 대해 주장으로 쓰였다.",
        "fail_condition": "입력 시각, 기자 연락처, 메뉴, 푸터, 광고, URL, 단순 날짜 등이다.",
    },
    {
        "gate_id": "G030",
        "gate_name": "수치 정규화 가능 여부",
        "goal": "수치와 단위를 machine-readable 형태로 정규화할 수 있는지 판정한다.",
        "pass_condition": "value, unit, scale 중 핵심 정보를 구조화할 수 있다.",
        "fail_condition": "단위가 없거나 의미가 모호해 수치 정규화가 불가능하다.",
    },
    {
        "gate_id": "G040",
        "gate_name": "통계 정보 여부",
        "goal": "수치형 정보가 반복 측정 가능한 통계 지표인지, 단일 사건 수치인지 구분한다.",
        "pass_condition": "집계 대상, 지표, 기간/범위가 있고 반복 측정 또는 공식 자료 대조가 가능하다.",
        "fail_condition": "단일 사건의 인원/피해/사고 수치, 개인 속성, 단일 계약/거래 금액, 단순 날짜/시간이다.",
    },
    {
        "gate_id": "G050",
        "gate_name": "국내 범위 여부",
        "goal": "검증 대상이 대한민국, 국내 지역, 국내 산업, 국내 제도, 국내 통계 범위에 속하는지 판정한다.",
        "pass_condition": "한국/국내/대한민국/국내 지역/국내 산업 또는 국내 통계로 대체 확인 가능한 주장이다.",
        "fail_condition": "해외 단독 통계이거나 국내 통계 출처와 무관하다.",
    },
    {
        "gate_id": "G060",
        "gate_name": "국내 통계 출처 매핑 가능 여부",
        "goal": "통계청, 한국은행, 산업통상자원부, 관세청, 고용노동부, 국토교통부 등 국내 공식 출처 후보와 매핑 가능한지 판정한다.",
        "pass_condition": "후보 출처와 데이터셋명을 최소 1개 이상 제안할 수 있다.",
        "fail_condition": "공식 통계 출처 후보가 불분명하거나 언론 자체 추정에 가깝다.",
    },
    {
        "gate_id": "G070",
        "gate_name": "기간·지역·지표 완전성",
        "goal": "통계 조회에 필요한 기간, 지역/범위, 지표, 대상이 충분히 있는지 판정한다.",
        "pass_condition": "기간, 지역/범위, 지표, 값이 main schema로 고정 가능하다.",
        "fail_condition": "기간 또는 지역 또는 지표가 빠져 공식 자료 조회 조건을 구성하기 어렵다.",
    },
    {
        "gate_id": "G080",
        "gate_name": "비교 기준 검증 가능 여부",
        "goal": "역대 최대, 전년 대비, 순위, 전망치 조정 등 비교 표현이 검증 가능한 형태인지 판정한다.",
        "pass_condition": "비교 표현이 없거나, 비교 대상과 기준을 구조화할 수 있다.",
        "fail_condition": "비교 표현은 있으나 기준 기간/대상/지표가 불명확하다.",
    },
    {
        "gate_id": "G090",
        "gate_name": "최종 schema 고정 가능 여부",
        "goal": "claim을 main_claim JSON schema로 안정적으로 변환할 수 있는지 최종 판정한다.",
        "pass_condition": "entity, metric, value, time, region, classification, source_context를 채울 수 있다.",
        "fail_condition": "필수 필드가 너무 많이 불명확하다.",
    },
]


# -----------------------------
# 2) Main claim JSON schema
# -----------------------------

MAIN_CLAIM_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": [
        "claim_id",
        "article_id",
        "claim_original",
        "entity",
        "metric",
        "value",
        "time",
        "region",
        "comparison",
        "classification",
        "source_context",
        "verification_policy",
    ],
    "properties": {
        "claim_id": {"type": "string"},
        "article_id": {"type": "string"},
        "claim_original": {"type": "string"},
        "entity": {
            "type": "object",
            "required": ["raw", "normalized", "entity_type"],
            "properties": {
                "raw": {"type": "string"},
                "normalized": {"type": "string"},
                "entity_type": {
                    "type": "string",
                    "enum": [
                        "country",
                        "region",
                        "industry",
                        "company",
                        "product",
                        "population_group",
                        "institution",
                        "unknown",
                    ],
                },
                "entity_code": {"type": ["string", "null"]},
            },
            "additionalProperties": False,
        },
        "metric": {
            "type": "object",
            "required": ["raw", "normalized", "metric_type"],
            "properties": {
                "raw": {"type": "string"},
                "normalized": {"type": "string"},
                "metric_code": {"type": ["string", "null"]},
                "metric_type": {
                    "type": "string",
                    "enum": ["count", "amount", "rate", "ratio", "index", "rank", "growth_rate"],
                },
            },
            "additionalProperties": False,
        },
        "value": {
            "type": "object",
            "required": ["raw", "normalized_value", "unit"],
            "properties": {
                "raw": {"type": "string"},
                "normalized_value": {"type": "number"},
                "unit": {"type": "string"},
                "scale": {"type": ["number", "null"]},
                "precision": {"type": ["string", "null"]},
            },
            "additionalProperties": False,
        },
        "time": {
            "type": "object",
            "required": ["raw", "normalized_period", "period_type", "comparison_basis"],
            "properties": {
                "raw": {"type": "string"},
                "normalized_period": {"type": "string"},
                "period_type": {
                    "type": "string",
                    "enum": ["day", "month", "quarter", "half_year", "year", "multi_year", "unknown"],
                },
                "comparison_basis": {
                    "type": "string",
                    "enum": [
                        "daily",
                        "monthly",
                        "quarterly",
                        "semiannual",
                        "annual",
                        "cumulative",
                        "point_in_time",
                        "unknown",
                    ],
                },
            },
            "additionalProperties": False,
        },
        "region": {
            "type": "object",
            "required": ["raw", "normalized", "region_level"],
            "properties": {
                "raw": {"type": "string"},
                "normalized": {"type": "string"},
                "region_code": {"type": ["string", "null"]},
                "region_level": {
                    "type": "string",
                    "enum": ["country", "province", "city", "district", "global", "unknown"],
                },
            },
            "additionalProperties": False,
        },
        "comparison": {
            "type": "object",
            "required": ["has_comparison", "comparison_type"],
            "properties": {
                "has_comparison": {"type": "boolean"},
                "comparison_type": {
                    "type": "string",
                    "enum": [
                        "none",
                        "yoy",
                        "mom",
                        "qoq",
                        "historical_max",
                        "historical_min",
                        "ranking",
                        "target_vs_actual",
                        "forecast_revision",
                        "other",
                    ],
                },
                "comparison_value": {"type": ["number", "null"]},
                "comparison_unit": {"type": ["string", "null"]},
                "comparison_period": {"type": ["string", "null"]},
                "comparison_original": {"type": ["string", "null"]},
            },
            "additionalProperties": False,
        },
        "classification": {
            "type": "object",
            "required": ["claim_time_type", "measurement_type", "verification_scope"],
            "properties": {
                "claim_time_type": {
                    "type": "string",
                    "enum": ["future_forecast", "current_or_past_event", "past_accumulated"],
                },
                "measurement_type": {
                    "type": "string",
                    "enum": [
                        "statistical_aggregate",
                        "survey_statistic",
                        "administrative_statistic",
                        "forecast_statistic",
                        "single_event_count",
                        "individual_attribute",
                        "transaction_amount",
                        "corporate_reported_metric",
                        "date_or_time",
                        "ranking_without_metric",
                        "unknown",
                    ],
                },
                "verification_scope": {
                    "type": "string",
                    "enum": [
                        "domestic_official_statistics",
                        "domestic_public_data",
                        "corporate_disclosure",
                        "not_statistical",
                        "needs_review",
                    ],
                },
            },
            "additionalProperties": False,
        },
        "source_context": {
            "type": "object",
            "required": ["domain", "expected_source_type", "candidate_sources"],
            "properties": {
                "domain": {
                    "type": "string",
                    "enum": [
                        "산업",
                        "경제",
                        "무역",
                        "고용",
                        "인구",
                        "부동산",
                        "교통",
                        "보건",
                        "교육",
                        "금융",
                        "기타",
                    ],
                },
                "subdomain": {"type": ["string", "null"]},
                "expected_source_type": {
                    "type": "string",
                    "enum": [
                        "government_statistics",
                        "public_institution",
                        "central_bank",
                        "corporate_report",
                        "unknown",
                    ],
                },
                "candidate_sources": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["source_name", "priority"],
                        "properties": {
                            "source_name": {"type": "string"},
                            "dataset_name": {"type": ["string", "null"]},
                            "api_or_url_hint": {"type": ["string", "null"]},
                            "priority": {"type": "integer", "minimum": 1},
                        },
                        "additionalProperties": False,
                    },
                },
            },
            "additionalProperties": False,
        },
        "verification_policy": {
            "type": "object",
            "required": ["tolerance_type", "tolerance_value", "tolerance_unit"],
            "properties": {
                "tolerance_type": {
                    "type": "string",
                    "enum": ["exact", "rounding", "relative_error", "absolute_error"],
                },
                "tolerance_value": {"type": "number"},
                "tolerance_unit": {"type": "string"},
                "reason": {"type": ["string", "null"]},
            },
            "additionalProperties": False,
        },
        "verification_result": {
            "type": ["object", "null"],
            "properties": {
                "status": {
                    "type": "string",
                    "enum": [
                        "not_started",
                        "verified",
                        "not_supported",
                        "conflicting",
                        "source_not_found",
                        "needs_review",
                    ],
                },
                "matched_value": {"type": ["number", "null"]},
                "matched_unit": {"type": ["string", "null"]},
                "difference": {"type": ["number", "null"]},
                "within_tolerance": {"type": ["boolean", "null"]},
                "verdict": {
                    "type": ["string", "null"],
                    "enum": [
                        "supported",
                        "unsupported",
                        "partially_supported",
                        "unverifiable",
                        None,
                    ],
                },
                "source_used": {"type": ["string", "null"]},
            },
            "additionalProperties": False,
        },
    },
    "additionalProperties": False,
}


# -----------------------------
# 3) LLM client (CLOVA / Gemini, both OpenAI-compatible)
# -----------------------------

PROVIDERS: Dict[str, Dict[str, str]] = {
    # CLOVA는 OpenAI 호환 경로가 base_url 아래 /v1/openai에 있다.
    "clova": {
        "base_url": "https://clovastudio.stream.ntruss.com",
        "chat_path": "/v1/openai/chat/completions",
        "model": "HCX-007",
        "key_envs": ["CLOVA_API_KEY"],
    },
    # Gemini는 base_url이 이미 /v1beta/openai까지 포함한다.
    # gemini-3.5-flash는 무료 티어 하루 20회라 이 파이프라인(주장당 9회 호출)에 못 쓴다.
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "chat_path": "/chat/completions",
        "model": "gemini-2.5-flash",
        "key_envs": ["GEMINI_API_KEY", "GEMINI_API_SUB_KEY"],
    },
}


# Gate 로그의 출력 스키마. Gemini의 structured output으로 강제해 형식 이탈을 원천 차단한다.
GATE_LOG_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "gate_id": {"type": "string"},
        "gate_name": {"type": "string"},
        "decision": {"type": "string", "enum": ["pass", "fail", "needs_review"]},
        "reason_code": {"type": "string"},
        "reason_detail": {"type": "string"},
        "evidence_span": {"type": ["string", "null"]},
        "confidence": {"type": ["number", "null"]},
        "normalized_patch": {
            "type": ["object", "null"],
            "properties": {
                "extracted_numbers": {
                    "type": "array",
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
                }
            },
            "required": ["extracted_numbers"],
        },
    },
    "required": ["gate_id", "gate_name", "decision", "reason_code", "reason_detail"],
}


@dataclass
class LLMConfig:
    api_keys: List[str]
    model: str
    base_url: str
    chat_path: str
    provider: str = "clova"
    timeout_sec: int = 90
    max_retries: int = 3
    retry_sleep_sec: float = 2.0
    temperature: float = 0.0
    max_tokens: int = 4096
    # 무료 티어는 분당 요청 수가 낮다. 키마다 간격을 벌려 429 자체를 피한다.
    requests_per_minute: int = 0  # 키 1개당. 0이면 pacing 없음
    rate_limit_retries: int = 20


def parse_retry_delay(body_text: str) -> Optional[float]:
    """429 응답에서 서버가 지정한 재시도 대기시간(초)을 꺼낸다."""
    try:
        body = json.loads(body_text)
    except json.JSONDecodeError:
        return None
    if isinstance(body, list):
        body = body[0] if body else {}
    if not isinstance(body, dict):
        return None
    for detail in body.get("error", {}).get("details", []):
        delay = detail.get("retryDelay")
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                return float(delay[:-1])
            except ValueError:
                pass
    return None


class LLMClient:
    """키를 여러 개 받아 번갈아 쓴다. 429가 나면 기다리지 않고 다른 키로 넘어간다."""

    def __init__(self, config: LLMConfig):
        self.config = config
        # 키별로 "이 시각 이후에 쓸 수 있다"를 기록한다.
        self._available_at: List[float] = [0.0] * len(config.api_keys)
        self._next_index = 0

    @property
    def url(self) -> str:
        return f"{self.config.base_url.rstrip('/')}{self.config.chat_path}"

    def _acquire_key(self) -> int:
        """가장 빨리 쓸 수 있는 키를 고르고, 그때까지 기다린다."""
        index = min(range(len(self._available_at)), key=lambda i: self._available_at[i])
        wait = self._available_at[index] - time.monotonic()
        if wait > 0:
            time.sleep(wait)

        # 이 키를 방금 썼으니 다음 사용 가능 시각을 pacing 간격만큼 미뤄둔다.
        rpm = self.config.requests_per_minute
        interval = 60.0 / rpm if rpm > 0 else 0.0
        self._available_at[index] = time.monotonic() + interval
        return index

    def _cooldown_key(self, index: int, seconds: float) -> None:
        self._available_at[index] = time.monotonic() + seconds

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[Dict[str, Any]] = None,
        schema_name: str = "output",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.config.temperature,
        }
        if self.config.provider == "gemini":
            # schema를 주면 structured output으로 형식을 강제한다.
            # 주의: reasoning_effort나 top_p를 response_format과 함께 보내면
            # finish_reason=stop인 채로 JSON이 닫히지 않은 상태로 잘려서 온다(실측).
            if schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "schema": schema},
                }
            else:
                payload["response_format"] = {"type": "json_object"}
            payload["max_tokens"] = self.config.max_tokens
        else:
            payload["top_p"] = 0.8

        last_error: Optional[Exception] = None
        attempt = 0
        rate_limit_hits = 0

        while attempt < self.config.max_retries:
            key_index = self._acquire_key()
            headers = {
                "Authorization": f"Bearer {self.config.api_keys[key_index]}",
                "Content-Type": "application/json",
            }
            try:
                with requests.post(
                    self.url,
                    headers=headers,
                    json=payload,
                    timeout=self.config.timeout_sec,
                    stream=True,
                ) as res:
                    if res.status_code == 429:
                        # 이 키만 잠갔다가 다른 키로 즉시 넘어간다. 재시도 예산에서 차감하지 않는다.
                        rate_limit_hits += 1
                        if rate_limit_hits > self.config.rate_limit_retries:
                            raise RuntimeError(f"rate limited {rate_limit_hits}회. 한도 확인 필요")
                        delay = parse_retry_delay(res.text) or 30.0
                        self._cooldown_key(key_index, delay)
                        print(
                            f"[RATE LIMIT] key#{key_index} {delay:.0f}초 잠금, 다른 키로 전환 "
                            f"(누적 {rate_limit_hits}회)",
                            file=sys.stderr,
                        )
                        continue

                    if res.status_code >= 400:
                        raise RuntimeError(f"LLM HTTP {res.status_code}: {res.text[:500]}")

                    return extract_json_object(self._read_sse_or_json(res))

            except Exception as exc:  # noqa: BLE001
                last_error = exc
                attempt += 1
                if attempt < self.config.max_retries:
                    time.sleep(self.config.retry_sleep_sec * attempt)

        raise RuntimeError(f"LLM call failed after retries: {last_error}")

    @staticmethod
    def _read_sse_or_json(res: requests.Response) -> str:
        content_type = res.headers.get("content-type", "")
        full_text_parts: List[str] = []

        if "text/event-stream" in content_type:
            for raw_line in res.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue
                line = raw_line.strip()
                if not line.startswith("data:"):
                    continue
                data = line.removeprefix("data:").strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                token = find_text_in_clova_event(event)
                if token:
                    full_text_parts.append(token)
            return "".join(full_text_parts).strip()

        # Fallback for non-SSE JSON response variants.
        try:
            body = res.json()
        except Exception:  # noqa: BLE001
            return res.text.strip()

        # 출력 한도에 걸려 JSON이 잘리면 파서가 엉뚱한 에러를 낸다. 원인을 그대로 드러낸다.
        choices = body.get("choices") if isinstance(body, dict) else None
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict) and first.get("finish_reason") == "length":
                raise RuntimeError("Response truncated by max_tokens; raise LLMConfig.max_tokens")

        found = find_text_in_clova_event(body)
        if found:
            return found.strip()
        return json.dumps(body, ensure_ascii=False)


def find_text_in_clova_event(obj: Any) -> str:
    """Handle common CLOVA response shapes without assuming a single exact shape."""
    if isinstance(obj, str):
        return obj
    if not isinstance(obj, dict):
        return ""

    # Common shapes seen in CLOVA Studio responses.
    candidates: List[Any] = [
        obj.get("message", {}).get("content") if isinstance(obj.get("message"), dict) else None,
        obj.get("result", {}).get("message", {}).get("content") if isinstance(obj.get("result"), dict) else None,
        obj.get("result", {}).get("content") if isinstance(obj.get("result"), dict) else None,
        obj.get("content"),
        obj.get("text"),
    ]
    for c in candidates:
        if isinstance(c, str) and c:
            return c

    # Some streaming deltas may include choices[].delta.content.
    choices = obj.get("choices")
    if isinstance(choices, list):
        parts = []
        for ch in choices:
            if not isinstance(ch, dict):
                continue
            delta = ch.get("delta")
            if isinstance(delta, dict) and isinstance(delta.get("content"), str):
                parts.append(delta["content"])
            msg = ch.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                parts.append(msg["content"])
        return "".join(parts)

    return ""


def extract_json_object(text: str) -> Dict[str, Any]:
    """Extract a JSON object from raw LLM output."""
    if not text:
        raise ValueError("Empty CLOVA response")

    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        value = json.loads(cleaned)
        if not isinstance(value, dict):
            raise ValueError("Expected JSON object")
        return value
    except json.JSONDecodeError:
        pass

    # Fallback: find the outermost JSON object.
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"No JSON object found in response: {cleaned[:500]}")
    candidate = cleaned[start : end + 1]
    value = json.loads(candidate)
    if not isinstance(value, dict):
        raise ValueError("Expected JSON object")
    return value


# -----------------------------
# 4) Prompt builders
# -----------------------------

SYSTEM_GATE = """
너는 한국어 뉴스의 수치형 주장 검증 파이프라인에서 Gate 판정만 수행하는 엄격한 판정기다.
반드시 JSON object만 출력한다. 설명 문장, markdown, 코드블록은 출력하지 않는다.
너의 임무는 현재 Gate 하나에 대해서만 pass/fail/needs_review를 판정하고 근거 로그를 남기는 것이다.
사실 검증을 완료하지 말고, Gate 통과 여부만 판단한다.
단일 사건 수치와 반복 측정 가능한 통계 지표를 엄격히 구분한다.
""".strip()

SYSTEM_SCHEMA = """
너는 Gate를 모두 통과한 한국어 뉴스 수치형 주장을 고정 main_claim JSON schema로 변환하는 정규화기다.
반드시 JSON object만 출력한다. 설명 문장, markdown, 코드블록은 출력하지 않는다.
모르는 값은 억지로 만들지 말고 null 또는 unknown enum을 사용한다.
단, schema의 required 필드는 반드시 채운다.
verification_result.status는 아직 실제 외부 통계 대조 전이면 not_started로 둔다.
""".strip()


def build_gate_prompt(article: Dict[str, Any], claim: Dict[str, Any], gate: Dict[str, str], previous_logs: List[Dict[str, Any]]) -> str:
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
        "required_output_schema": {
            "gate_id": gate["gate_id"],
            "gate_name": gate["gate_name"],
            "decision": "pass | fail | needs_review",
            "reason_code": "UPPER_SNAKE_CASE",
            "reason_detail": "구체적 이유. fail이면 왜 제외되는지 반드시 구체적으로 작성",
            "evidence_span": "판정 근거가 되는 원문 일부",
            "confidence": "0.0~1.0 number",
            "normalized_patch": {
                "extracted_numbers": [
                    {
                        "raw": "원문 그대로의 수치 표현. 예: 6838억 달러",
                        "normalized_value": "number. 단위 배수를 모두 적용한 최종 값. 예: 683800000000",
                        "unit": "string. 예: USD, KRW, percent, count",
                        "scale": "number 또는 null. 예: 억이면 100000000",
                        "role": "main_value | comparison_value | period_value | context",
                    }
                ]
            },
        },
        "decision_rules": [
            "G030에서 pass일 때는 normalized_patch.extracted_numbers를 반드시 채운다. 그 외 Gate에서는 normalized_patch를 null로 둔다.",
            "G040에서 단일 사건 수치는 fail 처리한다.",
            "G050에서 국내 통계 범위가 아니면 fail 처리한다.",
            "G060에서 후보 국내 공식 출처를 1개도 제안할 수 없으면 needs_review 또는 fail 처리한다.",
            "애매하면 needs_review를 사용한다. 단, 근거를 반드시 남긴다.",
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def build_schema_prompt(article: Dict[str, Any], claim: Dict[str, Any]) -> str:
    safe_article = {
        "article_id": article.get("article_id"),
        "title": article.get("title"),
        "published_date": article.get("published_date"),
        "url": article.get("url"),
        "section": article.get("section"),
    }
    payload = {
        "article": safe_article,
        "claim": {
            "claim_id": claim.get("claim_id"),
            "claim_original": claim.get("claim_original"),
            "extracted_numbers": claim.get("extracted_numbers", []),
            "gate_logs": claim.get("gate_logs", []),
        },
        "main_claim_schema": MAIN_CLAIM_SCHEMA,
        "normalization_policy": [
            "한국은 대한민국/KOR로 정규화한다.",
            "억 달러는 100000000 USD scale로 정규화한다.",
            "퍼센트는 값이 1.8%라면 normalized_value를 0.018로 저장한다.",
            "수출액, 고용률, 성장률, 물가상승률 등 반복 측정 지표는 statistical_aggregate 또는 survey_statistic으로 분류한다.",
            "미래 전망은 forecast_statistic이며, 발표 사실만 검증 가능하다.",
            "오차 범위는 원문 표시 단위가 반올림이면 rounding으로 둔다.",
        ],
        "required_output": "MAIN_CLAIM_SCHEMA를 만족하는 JSON object 하나만 출력",
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


# -----------------------------
# 5) Sequential pipeline
# -----------------------------

def ensure_claim_id(article_id: str, claim: Dict[str, Any], idx: int) -> None:
    if not claim.get("claim_id"):
        claim["claim_id"] = f"{article_id}_claim_{idx + 1:04d}"


def apply_normalized_patch(claim: Dict[str, Any], patch: Any) -> None:
    """G030이 만든 정규화 결과를 claim.extracted_numbers에 반영한다."""
    if not isinstance(patch, dict):
        return

    numbers = patch.get("extracted_numbers")
    if isinstance(numbers, dict):
        numbers = [numbers]
    if not isinstance(numbers, list) or not numbers:
        return

    cleaned: List[Dict[str, Any]] = []
    for item in numbers:
        if not isinstance(item, dict) or not item.get("raw"):
            continue
        value = item.get("normalized_value")
        if isinstance(value, str):
            try:
                value = float(value.replace(",", ""))
            except ValueError:
                value = None
        cleaned.append({
            "raw": item.get("raw"),
            "normalized_value": value,
            "unit": item.get("unit") or "unknown",
            "scale": item.get("scale"),
            "role": item.get("role") or "context",
        })

    if cleaned:
        claim["extracted_numbers"] = cleaned


def coerce_to_schema(value: Any, subschema: Dict[str, Any]) -> Any:
    """CLOVA 출력의 흔한 형식 이탈을 schema에 맞춰 되돌린다.

    실제로 관측된 이탈: object 자리에 1원소 배열, enum 밖의 값(economic_indicator),
    number 자리에 문자열.
    """
    if not isinstance(subschema, dict):
        return value

    types = subschema.get("type")
    if isinstance(types, str):
        types = [types]
    types = types or []

    if "array" not in types and isinstance(value, list):
        value = value[0] if len(value) == 1 else None

    if "number" in types and isinstance(value, str):
        try:
            value = float(value.replace(",", ""))
        except ValueError:
            pass

    properties = subschema.get("properties")
    if isinstance(value, dict) and isinstance(properties, dict):
        for key, prop in properties.items():
            if key in value:
                value[key] = coerce_to_schema(value[key], prop)
        return value

    enum = subschema.get("enum")
    if enum is not None and value not in enum:
        if "unknown" in enum:
            return "unknown"
        if None in enum:
            return None

    return value


def coerce_main_claim(main_claim: Dict[str, Any]) -> Dict[str, Any]:
    for key, prop in MAIN_CLAIM_SCHEMA["properties"].items():
        if key in main_claim:
            main_claim[key] = coerce_to_schema(main_claim[key], prop)
    return main_claim


def build_repair_prompt(original_prompt: str, broken: Dict[str, Any], errors: List[str]) -> str:
    payload = {
        "original_request": json.loads(original_prompt),
        "your_previous_output": broken,
        "schema_violations": errors[:10],
        "instruction": (
            "위 schema_violations를 모두 해소한 main_claim JSON object 하나만 다시 출력한다. "
            "enum 필드는 MAIN_CLAIM_SCHEMA에 정의된 값만 사용한다. "
            "object를 요구하는 필드에 배열을 넣지 않는다."
        ),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def validate_main_claim(main_claim: Dict[str, Any]) -> Tuple[bool, List[str]]:
    if Draft202012Validator is None:
        return True, []
    validator = Draft202012Validator(MAIN_CLAIM_SCHEMA)
    errors = sorted(validator.iter_errors(main_claim), key=lambda e: list(e.path))
    if not errors:
        return True, []
    messages = []
    for err in errors:
        path = ".".join(map(str, err.path)) or "$"
        messages.append(f"{path}: {err.message}")
    return False, messages


def run_gates_for_claim(client: LLMClient, article: Dict[str, Any], claim: Dict[str, Any]) -> Dict[str, Any]:
    claim.setdefault("gate_logs", [])
    claim.setdefault("main_claim", None)
    claim["final_status"] = "needs_review"
    claim["failed_gate"] = None
    claim["failed_reason_code"] = None

    for gate in GATES:
        prompt = build_gate_prompt(article, claim, gate, claim["gate_logs"])
        log = client.chat_json(SYSTEM_GATE, prompt, schema=GATE_LOG_SCHEMA, schema_name="gate_log")

        # Force essential fields to prevent malformed logs from breaking downstream.
        log["gate_id"] = log.get("gate_id") or gate["gate_id"]
        log["gate_name"] = log.get("gate_name") or gate["gate_name"]
        if log.get("decision") not in {"pass", "fail", "needs_review"}:
            log["decision"] = "needs_review"
        log.setdefault("reason_code", "MISSING_REASON_CODE")
        log.setdefault("reason_detail", None)
        log.setdefault("evidence_span", None)
        log.setdefault("confidence", None)
        log.setdefault("normalized_patch", None)

        claim["gate_logs"].append(log)
        apply_normalized_patch(claim, log.get("normalized_patch"))

        if log["decision"] == "fail":
            claim["final_status"] = "failed"
            claim["failed_gate"] = log["gate_id"]
            claim["failed_reason_code"] = log["reason_code"]
            claim["main_claim"] = None
            return claim

        if log["decision"] == "needs_review":
            # 기본값: needs_review가 나오면 더 이상 main schema로 승격하지 않는다.
            # 더 공격적으로 진행하고 싶으면 CLI 옵션으로 바꿀 수 있게 확장하면 된다.
            claim["final_status"] = "needs_review"
            claim["failed_gate"] = log["gate_id"]
            claim["failed_reason_code"] = log["reason_code"]
            claim["main_claim"] = None
            return claim

    claim["final_status"] = "passed"
    return claim


def finalize_main_claim_ids(main_claim: Dict[str, Any], article: Dict[str, Any], claim: Dict[str, Any]) -> Dict[str, Any]:
    main_claim["claim_id"] = claim["claim_id"]
    main_claim["article_id"] = article.get("article_id") or main_claim.get("article_id")
    main_claim["claim_original"] = claim.get("claim_original") or main_claim.get("claim_original")
    main_claim.setdefault("verification_result", {
        "status": "not_started",
        "matched_value": None,
        "matched_unit": None,
        "difference": None,
        "within_tolerance": None,
        "verdict": None,
        "source_used": None,
    })
    return main_claim


def build_main_claim_for_passed(
    client: LLMClient,
    article: Dict[str, Any],
    claim: Dict[str, Any],
    max_repair: int = 5,
) -> Dict[str, Any]:
    """schema가 전부 채워질 때까지 모델에 위반 내역을 돌려주며 다시 받는다.

    max_repair=0이면 통과할 때까지 무제한 반복한다.
    """
    prompt = build_schema_prompt(article, claim)
    main_claim = client.chat_json(SYSTEM_SCHEMA, prompt, schema=MAIN_CLAIM_SCHEMA, schema_name="main_claim")

    errors: List[str] = []
    attempt = 0
    while True:
        main_claim = coerce_main_claim(finalize_main_claim_ids(main_claim, article, claim))
        valid, errors = validate_main_claim(main_claim)
        if valid:
            if attempt:
                print(f"[REPAIR] {claim['claim_id']}: {attempt}회 만에 schema 충족", file=sys.stderr)
            claim["main_claim"] = main_claim
            return claim

        if max_repair and attempt >= max_repair:
            break

        attempt += 1
        print(f"[REPAIR] {claim['claim_id']} 시도 {attempt}: {errors[0]}", file=sys.stderr)
        main_claim = client.chat_json(
            SYSTEM_SCHEMA,
            build_repair_prompt(prompt, main_claim, errors),
            schema=MAIN_CLAIM_SCHEMA,
            schema_name="main_claim",
        )

    claim["final_status"] = "needs_review"
    claim["failed_gate"] = "SCHEMA_VALIDATION"
    claim["failed_reason_code"] = "MAIN_CLAIM_SCHEMA_INVALID"
    claim["gate_logs"].append({
        "gate_id": "SCHEMA_VALIDATION",
        "gate_name": "main_claim JSON schema 검증",
        "decision": "needs_review",
        "reason_code": "MAIN_CLAIM_SCHEMA_INVALID",
        "reason_detail": "; ".join(errors[:10]),
        "evidence_span": None,
        "confidence": None,
        "normalized_patch": None,
    })
    claim["main_claim"] = None
    return claim


def run_pipeline(
    data: Dict[str, Any],
    client: LLMClient,
    limit: Optional[int] = None,
    max_repair: int = 5,
) -> Dict[str, Any]:
    output = copy.deepcopy(data)
    output.setdefault("schema_version", "1.0.0")
    output.setdefault("pipeline_run_id", f"run_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}")
    output["created_at"] = datetime.now(KST).isoformat(timespec="seconds")

    articles = output.get("articles")
    if not isinstance(articles, list):
        raise ValueError("Input JSON must contain articles[]")

    processed_claims = 0
    for article_index, article in enumerate(articles):
        article_id = article.get("article_id") or f"article_{article_index + 1:06d}"
        article["article_id"] = article_id
        claims = article.get("numeric_claim_candidates", [])
        if not isinstance(claims, list):
            article["numeric_claim_candidates"] = []
            continue

        for claim_index, claim in enumerate(claims):
            if limit is not None and processed_claims >= limit:
                return output

            ensure_claim_id(article_id, claim, claim_index)
            print(f"[RUN] article={article_id} claim={claim['claim_id']}", file=sys.stderr)

            claim = run_gates_for_claim(client, article, claim)
            if claim.get("final_status") == "passed":
                claim = build_main_claim_for_passed(client, article, claim, max_repair=max_repair)

            claims[claim_index] = claim
            processed_claims += 1

    return output


# -----------------------------
# 6) IO helpers and CLI
# -----------------------------

def load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        value = json.load(f)
    if isinstance(value, list):
        # Backward compatibility: raw article list.
        return {
            "schema_version": "1.0.0",
            "pipeline_run_id": f"run_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}",
            "created_at": datetime.now(KST).isoformat(timespec="seconds"),
            "input": {"source_file": path, "source_format": "json"},
            "articles": value,
        }
    if not isinstance(value, dict):
        raise ValueError("Input JSON must be an object or article array")
    return value


def save_json(path: str, data: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sequential Gate Runner + Main Claim Schema Normalizer")
    parser.add_argument("--input", required=True, help="Input JSON path")
    parser.add_argument("--output", required=True, help="Output JSON path")
    parser.add_argument("--limit", type=int, default=None, help="Max number of claims to process")
    parser.add_argument("--provider", choices=sorted(PROVIDERS), default=os.getenv("LLM_PROVIDER", "gemini"))
    parser.add_argument("--model", default=None, help="Override provider default model")
    parser.add_argument("--base-url", default=None, help="Override provider default base URL")
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument(
        "--rpm",
        type=int,
        default=None,
        help="분당 요청 수 상한. 무료 티어 429를 미리 피한다. 0이면 pacing 없음",
    )
    parser.add_argument(
        "--max-repair",
        type=int,
        default=5,
        help="main_claim schema 위반 시 재요청 횟수. 0이면 충족할 때까지 무제한",
    )
    return parser.parse_args()


def build_client(args: argparse.Namespace) -> LLMClient:
    spec = PROVIDERS[args.provider]
    prefix = args.provider.upper()

    # 보조 키가 있으면 함께 쓴다. 429 시 대기 대신 다른 키로 넘어갈 수 있다.
    api_keys = [os.getenv(env) for env in spec["key_envs"]]
    api_keys = [k for k in api_keys if k]
    if not api_keys:
        raise RuntimeError(
            f"{' 또는 '.join(spec['key_envs'])} 중 하나는 있어야 한다 (provider={args.provider})"
        )

    # Gemini 무료 티어는 분당 한도가 낮다. 지정이 없으면 보수적으로 깐다.
    default_rpm = 8 if args.provider == "gemini" else 0
    rpm = default_rpm if args.rpm is None else args.rpm

    config = LLMConfig(
        api_keys=api_keys,
        provider=args.provider,
        model=args.model or os.getenv(f"{prefix}_MODEL") or spec["model"],
        base_url=args.base_url or os.getenv(f"{prefix}_BASE_URL") or spec["base_url"],
        chat_path=spec["chat_path"],
        timeout_sec=args.timeout,
        requests_per_minute=rpm,
    )
    print(
        f"[LLM] provider={config.provider} model={config.model} "
        f"keys={len(api_keys)} rpm={rpm or 'unlimited'}/key",
        file=sys.stderr,
    )
    return LLMClient(config)


def main() -> None:
    if load_dotenv:
        load_dotenv()

    args = parse_args()
    client = build_client(args)
    data = load_json(args.input)
    output = run_pipeline(data, client, limit=args.limit, max_repair=args.max_repair)
    save_json(args.output, output)
    print(f"saved: {args.output}")


if __name__ == "__main__":
    main()
