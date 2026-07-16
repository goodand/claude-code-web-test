# 뉴스 수치 주장 검증 파이프라인

한국어 뉴스에서 **수치가 포함된 주장 문장**을 골라 구조화하고, 후단의 공식 통계 조회가 사용할 수 있는 `main_claim`으로 정규화하는 파이프라인이다.

현재 구현 범위는 다음과 같다.

1. 사람이거나 별도 LLM이 수치 주장 후보 문장을 고른다.
2. A형 Gate가 주장 자체의 수치형 검증 가능성을 판정한다.
3. Gate를 통과한 주장을 `main_claim`으로 정규화한다.
4. KOSIS API/DB 대조는 후단 단계로 분리한다.

## 판단불가 분류

### A형: 주장 자체가 수치형 검증에 부적합

Gate가 담당한다.

예:

- 검증할 수치가 없는 문장
- 날짜·전화번호·URL 같은 메타데이터
- 단위나 주값을 정규화할 수 없는 수치
- 단일 사고 피해자 수, 개인 속성, 단일 계약 금액
- 기간이나 지표가 빠져 조회 조건을 구성할 수 없는 주장
- 비교 기준이 모호해 하나의 `main_claim`으로 고정할 수 없는 주장

### B형: KOSIS API/DB만으로 자료를 찾지 못함

Gate가 담당하지 않는다.

주장 자체가 구조적으로 검증 가능하면 Gate를 통과시킨다. 이후 KOSIS 조회 단계에서 데이터셋 미발견, 소스 범위 밖, API 조회 실패 등을 B형으로 분류한다.

핵심 원칙:

> Gate는 “이 주장이 검증 가능한 형태인가”만 본다.  
> KOSIS에서 실제 자료를 찾을 수 있는지는 후단 조회 단계가 본다.

## A형 전용 5개 Gate

| Gate | 이름 | 통과 조건 |
|---|---|---|
| G010 | 수치형 주장 여부 | 검증 대상 수치가 포함된 사실 주장이다 |
| G020 | 수치 정규화 가능 여부 | 주값을 `normalized_value`, `unit`, `scale`로 구조화할 수 있다 |
| G030 | 통계적 검증 대상 여부 | 반복 측정 또는 공식 자료 대조가 가능한 통계형 주장이다 |
| G040 | 조회 조건 구조화 가능 여부 | 대상·지표·값·기간과 필요한 지역 조건을 구조화할 수 있다 |
| G050 | 비교 및 최종 스키마 구조화 가능 여부 | 비교 기준을 포함해 `main_claim` 핵심 의미 필드를 고정할 수 있다 |

기존 Gate의 의미는 다음과 같이 흡수됐다.

| 기존 의미 | 새 위치 |
|---|---|
| 수치 포함 + 주장성 | G010 |
| 수치 정규화 | G020 |
| 통계 정보 여부 | G030 |
| 국내 범위 | G040에서 지역/범위 메타데이터로 구조화하되 통과 조건으로 사용하지 않음 |
| 공식 출처 후보 | `main_claim.source_context.candidate_sources`에 검색 후보로 유지 |
| 기간·지역·지표 완전성 | G040 |
| 비교 기준 + 최종 schema 고정 | G050 |

`candidate_sources`는 실제 매칭 완료 출처가 아니라 **후단 검색 후보**다. 후보를 확정하지 못했다는 이유만으로 Gate에서 fail 처리하지 않는다.

## 실행 방식

### 1. 순차 A형 Gate 러너

`src/a_type_gate_schema_agent.py`가 권장 entrypoint다. 기존 LLM 클라이언트와 schema 검증/repair 로직을 재사용하면서 Gate 정책만 A형 5개로 교체한다.

```bash
pip install -r requirements.txt
cp .env.example .env

python src/a_type_gate_schema_agent.py \
  --provider gemini \
  --input gate_input.json \
  --output result.json \
  --limit 1
```

기존 `src/clova_gate_schema_agent.py`는 최초 9-Gate 실험 재현용 레거시 구현으로 남겨 둔다.

### 2. LangGraph 일괄 평가

```bash
python src/langgraph_pipeline.py \
  --input gate_input.json \
  --output result.json \
  --limit 1
```

그래프:

```text
START ──▶ run_gates ──(passed)──▶ build_main_claim ──▶ END
               │
               └──(failed / needs_review)────────────▶ END
```

## 출력 상태

Gate 결과는 기존 호환 상태와 A/B 구분을 함께 저장한다.

```json
{
  "final_status": "failed",
  "judgment_type": "A",
  "failed_gate": "G030",
  "failed_reason_code": "SINGLE_EVENT_COUNT",
  "main_claim": null
}
```

모든 Gate를 통과한 경우:

```json
{
  "final_status": "passed",
  "judgment_type": null,
  "failed_gate": null
}
```

향후 KOSIS 조회 단계에서는 `verification_result`에 B형 상태를 추가한다.

예정 예시:

- `not_found`
- `source_unavailable`
- `query_failed`
- `needs_review`

## 입력 준비

```bash
# 기사 본문을 문장 단위로 출력
python src/emit_article.py --index 2

# 선별된 문장을 Gate 입력 형식으로 포장
python src/pack_claims.py \
  --selection selection.json \
  --output gate_input.json
```

## 기존 성공 사례

`examples/outputs/`의 파일은 최초 9-Gate 실험 당시 생성한 스냅샷이다.

대상 주장:

> 한국의 2024년 수출이 6838억 달러를 기록해 역대 최대실적을 달성했다고 1일 산업통상자원부가 밝혔다.

정규화 결과의 핵심 값:

```text
6838억 달러 → 683,800,000,000 USD
entity: 대한민국/KOR
metric: 수출액/amount
comparison: historical_max
```

새 5-Gate 정책으로 다시 실행하면 Gate 로그 개수와 ID는 달라지지만 `main_claim`의 핵심 의미는 유지돼야 한다.

## 테스트

```bash
pytest -q
```

현재 정책 테스트는 다음을 확인한다.

- Gate가 정확히 G010~G050의 5개인지
- KOSIS 데이터 미발견 가능성이 Gate fail 사유가 아닌지
- 국내·해외 여부 자체가 G040 통과 조건이 아닌지
- Gate 비통과 결과만 `judgment_type: A`로 표시되는지

## 디렉토리

```text
src/
  gate_policy.py                 A형 5-Gate 정의와 공통 규칙
  a_type_gate_schema_agent.py    순차 A형 Gate 러너
  langgraph_pipeline.py          A형 Gate 일괄 평가
  clova_gate_schema_agent.py     최초 9-Gate 레거시 구현
  emit_article.py
  pack_claims.py
  kosis_wrapper.py
schema/
examples/
tests/
```

## 주의

- `.env`와 실제 API 키는 커밋하지 않는다.
- 원본 뉴스 데이터는 저장소에 커밋하지 않는다.
- Gate 통과는 실제 통계값 일치나 KOSIS 데이터 존재를 의미하지 않는다.
