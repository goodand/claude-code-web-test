"""A형 판단불가만 판정하는 공통 Gate 정책.

Gate는 claim 자체가 수치형 검증에 적합한지만 평가한다.
KOSIS API/DB에서 실제 자료를 찾을 수 있는지는 후단 조회 단계의 B형 판정이다.
"""

from __future__ import annotations

from typing import Dict, List, Optional


GATES: List[Dict[str, str]] = [
    {
        "gate_id": "G010",
        "gate_name": "수치형 주장 여부",
        "goal": "검증 대상 수치가 포함된 사실 주장인지 판정한다.",
        "pass_condition": "검증 대상 수치가 특정 대상·지표·상태에 대한 사실 주장에 사용됐다.",
        "fail_condition": "숫자가 없거나 날짜·전화번호·URL·기자 정보·메뉴 등 메타데이터 또는 장식적 표현뿐이다.",
    },
    {
        "gate_id": "G020",
        "gate_name": "수치 정규화 가능 여부",
        "goal": "주장의 핵심 수치와 단위를 machine-readable 형태로 정규화할 수 있는지 판정한다.",
        "pass_condition": "핵심 수치를 normalized_value, unit, scale로 구조화할 수 있다.",
        "fail_condition": "값의 의미나 단위가 모호하거나 주된 주장 값을 판별할 수 없다.",
    },
    {
        "gate_id": "G030",
        "gate_name": "통계적 검증 대상 여부",
        "goal": "반복 측정 또는 공식 자료 대조가 가능한 통계 주장인지 판정한다.",
        "pass_condition": "집계 대상과 지표가 있는 통계·조사·행정·전망 수치로 반복 측정 또는 공식 자료 대조가 가능하다.",
        "fail_condition": "단일 사고·사건 수치, 개인 속성, 단일 계약·거래 금액, 단순 날짜·시간 등 통계 주장이 아니다.",
    },
    {
        "gate_id": "G040",
        "gate_name": "조회 조건 구조화 가능 여부",
        "goal": "후단 통계 조회에 필요한 대상·지표·값·기간·지역 조건을 구조화할 수 있는지 판정한다.",
        "pass_condition": "대상, 지표, 값, 기간을 구조화할 수 있고 지역이 필요한 지표라면 지역도 구조화할 수 있다.",
        "fail_condition": "핵심 대상·지표·값·기간이 빠져 어떤 통계값을 조회하고 비교해야 하는지 특정할 수 없다.",
    },
    {
        "gate_id": "G050",
        "gate_name": "비교 및 최종 스키마 구조화 가능 여부",
        "goal": "비교 표현을 포함해 claim을 main_claim schema로 안정적으로 고정할 수 있는지 판정한다.",
        "pass_condition": "비교 표현이 없거나 비교 유형과 기준을 구조화할 수 있고, 핵심 entity·metric·value·time을 고정할 수 있다.",
        "fail_condition": "최대·증가·순위 등의 비교 기준이 불명확하거나 핵심 필드를 안정적으로 고정할 수 없다.",
    },
]


SYSTEM_POLICY = """
Gate는 A형 판단불가만 판정한다. A형은 주장 자체가 수치형 검증에 부적합한 경우다.
KOSIS API 또는 KOSIS DB에서 실제 데이터셋이나 값을 찾을 수 있는지는 Gate 판정 대상이 아니다.
출처 후보가 불확실하거나 KOSIS에서 검색되지 않을 가능성만으로 fail 또는 needs_review 처리하지 않는다.
그런 조회 실패는 후단 KOSIS 검증 단계에서 B형 판단불가로 분류한다.
""".strip()


DECISION_RULES = [
    "G020에서 pass일 때는 normalized_patch.extracted_numbers를 반드시 채운다. 단위 배수를 적용한 최종 값을 저장한다. 그 외 Gate에서는 normalized_patch를 null로 둔다.",
    "G030에서 단일 사고·사건 수치, 개인 속성, 단일 계약·거래 금액, 단순 날짜·시간은 fail 처리한다.",
    "G040은 대상·지표·값·기간·지역 등 조회 질의의 구조화 가능성만 판단한다. KOSIS에서 실제로 찾을 수 있는지는 판단하지 않는다.",
    "G050은 비교 기준과 main_claim 핵심 필드의 구조화 가능성을 함께 판단한다.",
    "KOSIS 또는 공식 출처 후보를 제안하지 못했다는 이유만으로 fail하지 않는다.",
    "애매하면 needs_review를 사용하되, claim 자체의 구조적 문제를 구체적으로 설명한다.",
]


def judgment_type_for_status(final_status: Optional[str]) -> Optional[str]:
    """Gate 또는 schema 구조화 실패를 A형으로 표시한다."""
    return "A" if final_status in {"failed", "needs_review"} else None
