"""A형 판단불가만 판정하는 5단계 Gate 정책.

A형은 주장 자체가 수치형 검증에 부적합한 경우다.
KOSIS API/DB에서 실제 자료를 찾을 수 없는 B형은 이 Gate에서 판정하지 않는다.
"""

from __future__ import annotations

from typing import Dict, List, Optional

GATES: List[Dict[str, str]] = [
    {
        "gate_id": "G010",
        "gate_name": "수치형 주장 여부",
        "goal": "검증 대상 수치가 포함된 사실 주장인지 판정한다.",
        "pass_condition": (
            "검증 대상이 될 수 있는 수치 표현이 하나 이상 있고, 그 수치가 특정 대상·지표·상태에 "
            "대한 사실 주장에 사용됐다."
        ),
        "fail_condition": (
            "숫자가 없거나, 숫자가 날짜·전화번호·URL·기자 정보·메뉴 등 메타데이터에 불과하거나, "
            "장식적 표현이라 주장 값으로 볼 수 없다."
        ),
    },
    {
        "gate_id": "G020",
        "gate_name": "수치 정규화 가능 여부",
        "goal": "주장의 핵심 수치를 machine-readable 값으로 정규화할 수 있는지 판정한다.",
        "pass_condition": (
            "주된 수치 표현을 normalized_value, unit, scale로 구조화할 수 있고 주값과 보조값의 역할을 "
            "구분할 수 있다."
        ),
        "fail_condition": (
            "값의 의미나 단위가 불명확하거나, 어떤 수치가 주된 주장 값인지 판별할 수 없어 정규화가 "
            "불가능하다."
        ),
    },
    {
        "gate_id": "G030",
        "gate_name": "통계적 검증 대상 여부",
        "goal": "반복 측정 또는 공식 자료 대조가 가능한 통계형 주장인지 판정한다.",
        "pass_condition": (
            "집계 대상과 지표가 있으며 반복 측정 가능한 통계, 조사통계, 행정통계, 전망통계 또는 "
            "기업 공시 지표로 대조할 수 있다."
        ),
        "fail_condition": (
            "단일 사고의 피해·인원 수, 개인 속성, 단일 계약·거래 금액, 단순 날짜·시각 등 반복 측정 "
            "통계로 보기 어렵다."
        ),
    },
    {
        "gate_id": "G040",
        "gate_name": "조회 조건 구조화 가능 여부",
        "goal": "후단 조회를 시도할 수 있도록 대상·지표·값·기간·지역 조건을 구조화할 수 있는지 판정한다.",
        "pass_condition": (
            "대상, 지표, 값, 기간을 구조화할 수 있고, 지역 차원이 필요한 지표라면 지역도 식별할 수 있다. "
            "국내·해외 여부 자체는 통과 조건이 아니다."
        ),
        "fail_condition": (
            "핵심 대상·지표·값·기간 중 필요한 정보가 빠져 어떤 통계값을 조회하고 비교해야 하는지 "
            "특정할 수 없다."
        ),
    },
    {
        "gate_id": "G050",
        "gate_name": "비교 및 최종 스키마 구조화 가능 여부",
        "goal": "비교 표현을 포함해 주장을 main_claim 스키마로 안정적으로 고정할 수 있는지 판정한다.",
        "pass_condition": (
            "비교 표현이 없거나 비교 유형·기준을 구조화할 수 있고, entity·metric·value·time 등 핵심 "
            "main_claim 의미 필드를 고정할 수 있다."
        ),
        "fail_condition": (
            "최대·증가·순위 등의 비교 기준이 불명확하거나, 핵심 의미 필드가 지나치게 모호해 하나의 "
            "main_claim으로 고정할 수 없다."
        ),
    },
]

DECISION_RULES: List[str] = [
    "Gate는 주장 자체의 수치형 검증 가능성(A형)만 판정한다.",
    "KOSIS API 또는 KOSIS DB에서 실제 데이터를 찾을 수 있는지는 Gate 판정 대상이 아니다.",
    "국내 공식 출처 후보가 불확실하거나 KOSIS에서 찾기 어려울 수 있다는 이유만으로 fail 처리하지 않는다.",
    "G020에서 pass일 때는 normalized_patch.extracted_numbers를 반드시 채운다. 단위 배수를 모두 적용한다.",
    "G030에서 단일 사건 수치, 개인 속성, 단일 계약·거래 금액, 단순 날짜·시각은 fail 처리한다.",
    "G040은 실제 조회 성공 여부가 아니라 조회에 필요한 의미 조건을 구조화할 수 있는지만 본다.",
    "G050은 비교 표현의 기준과 main_claim 핵심 의미 필드의 구조화 가능성을 함께 본다.",
    "애매하면 needs_review를 사용하되, 데이터 소스 미발견 가능성만으로 needs_review를 사용하지 않는다.",
]

SYSTEM_SCOPE_APPENDIX = """
판정 범위는 A형 판단불가에 한정한다.
A형은 주장 자체가 수치형 검증에 부적합한 경우다.
KOSIS API 또는 KOSIS DB에서 실제 자료를 찾지 못하는 B형은 후단 조회 단계의 결과이며,
현재 Gate의 fail 또는 needs_review 사유가 아니다.
""".strip()


def judgment_type_for_status(final_status: str) -> Optional[str]:
    """Gate 비통과 상태를 A형으로 표시한다."""
    return "A" if final_status in {"failed", "needs_review"} else None


def validate_gate_policy() -> None:
    """Gate ID 중복이나 순서 회귀를 빠르게 감지한다."""
    expected = ["G010", "G020", "G030", "G040", "G050"]
    actual = [gate["gate_id"] for gate in GATES]
    if actual != expected:
        raise ValueError(f"Unexpected Gate sequence: {actual}")
    if len({gate["gate_id"] for gate in GATES}) != len(GATES):
        raise ValueError("Duplicate Gate ID")


validate_gate_policy()
