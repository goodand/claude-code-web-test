# 뉴스 수치 주장 검증 파이프라인 (Numeric Claim Verification)

한국어 뉴스 본문에서 **수치가 포함된 주장 문장**을 골라, A형 Gate 시퀀스를 통과시키고,
기계가 조회 가능한 `main_claim` 스키마로 정규화하는 파이프라인이다.
정규화된 주장은 이후 KOSIS(국가통계포털) 공식 통계와 대조해 사실 여부를 검증하도록 설계됐다.

이 저장소는 **KOSIS 대조 직전까지 실제로 성공한 케이스**와, 그 결과를 재현하는 코드를 담는다.

## 판단불가 분류

판단불가는 원인에 따라 A형과 B형으로 구분한다.

| 유형 | 의미 | 담당 단계 |
|---|---|---|
| A형 | 주장 자체가 수치형 검증에 부적합하다 | Gate |
| B형 | 주장은 구조적으로 검증 가능하지만 KOSIS API/DB만으로 데이터셋이나 값을 찾지 못한다 | 후단 KOSIS 조회 |

Gate는 **A형만 판정**한다. KOSIS에서 실제 자료를 찾을 수 있는지, 특정 데이터셋으로
매핑되는지는 Gate 통과 조건이 아니다. 출처 미발견은 향후 KOSIS 조회 단계에서 B형으로 분류한다.

## 역할 분담

| 단계 | 담당 | 하는 일 |
|---|---|---|
| 문장 선별 | 사람/LLM(판단) | 본문을 읽고 검증 가능한 수치 주장 후보를 고른다. 네비게이션·타임스탬프는 버린다. |
| A형 Gate | Gate LLM | 주장 자체가 수치형 검증에 적합한지 판정한다. |
| 수치 추출·정규화 | Gate LLM | `6838억 달러 → 683800000000 USD`처럼 단위 배수를 적용한다. |
| 스키마 고정 | Gate LLM | entity·metric·value·time·region 등 `main_claim` 필드를 채운다. |
| 통계 조회·대조 | (예정) KOSIS | 데이터 검색 실패는 B형으로, 조회 성공 시 일치 여부를 기록한다. **아직 미연결.** |

핵심 설계 원칙은 다음과 같다.

1. 문장을 고르는 판단과 수치 정규화를 분리한다.
2. Gate는 claim 자체의 구조적 검증 가능성만 판정한다.
3. KOSIS 검색 가능성과 데이터 존재 여부는 후단 조회 단계에서 판정한다.

## A형 Gate 구성

각 Gate는 앞 Gate를 통과한 주장에만 순서대로 적용된다.
기존 9개 Gate의 판정 의미를 삭제하지 않고 5개로 통합했다.

| Gate | 이름 | 통과 조건 | 기존 의미 |
|---|---|---|---|
| G010 | 수치형 주장 여부 | 검증 대상 수치가 사실 주장에 사용됐다 | 기존 G010 + G020 |
| G020 | 수치 정규화 가능 여부 | 핵심 값을 value·unit·scale로 구조화할 수 있다 | 기존 G030 |
| G030 | 통계적 검증 대상 여부 | 반복 측정 또는 공식 자료 대조가 가능한 통계 주장이다 | 기존 G040 |
| G040 | 조회 조건 구조화 가능 여부 | 대상·지표·값·기간과 필요한 지역을 조회 키로 만들 수 있다 | 기존 G070 + G050의 구조화 판단 |
| G050 | 비교 및 최종 스키마 구조화 가능 여부 | 비교 기준과 main_claim 핵심 필드를 고정할 수 있다 | 기존 G080 + G090 |

기존 G050의 국내 범위 제한과 G060의 실제 출처 매핑 성공 여부는 B형 영역으로 옮긴다.
기존 G060의 출처 후보 정보는 `main_claim.source_context.candidate_sources`에 계속 남긴다.
다만 후보 출처나 KOSIS 데이터셋을 찾지 못했다는 이유만으로 Gate를 실패시키지 않는다.
`candidate_sources`는 **검색 후보**이며 실제 매칭 완료를 의미하지 않는다.

식별자는 십 단위(G010, G020 …)로 유지해 중간 Gate를 추가하거나 제거해도 번호 변경을 줄인다.

## 상태값

Gate 결과는 기존 호환성을 위해 다음 값을 유지한다.

- `final_status`: `passed | failed | needs_review`
- `judgment_type`: A형 실패/검토 필요이면 `"A"`, 통과이면 `null`
- `failed_gate`: 실패 또는 검토가 발생한 Gate ID

B형 상태는 KOSIS 조회 기능을 구현할 때 `verification_result`에 추가한다.

## 두 가지 실행 방식

### 1. A형 순차 Gate 러너 (`src/a_type_gate_schema_agent.py`)

기존 `clova_gate_schema_agent.py`의 API 클라이언트, main_claim schema, schema repair 로직을
그대로 재사용하고 Gate 정책만 A형 전용 5개로 교체한다. CLOVA와 Gemini를 모두 지원한다.
Gate마다 호출이 발생하므로 상세 로그가 필요할 때 사용한다.

기존 `src/clova_gate_schema_agent.py`는 이전 9-Gate 스냅샷 재현용으로 남겨 둔다.
신규 실행에는 A형 entrypoint를 사용한다.

### 2. LangGraph 최소 버전 (`src/langgraph_pipeline.py`)

5개 Gate를 **한 번의 호출**로 일괄 평가한다. 호출 수를 줄여 빠르며 무료 티어에서도 돌아간다.

```text
START ──▶ run_gates ──(passed)──▶ build_main_claim ──▶ END
               │
               └──(failed / needs_review)────────────▶ END
```

KOSIS 조회 단계가 연결되면 다음 흐름으로 확장한다.

```text
claim
  ↓
A형 Gate
  ├─ failed / needs_review → 판단불가 A형
  └─ passed
       ↓
main_claim 생성
       ↓
KOSIS 조회
  ├─ matched / mismatched
  └─ not found → 판단불가 B형
```

## 파이프라인 실행

```bash
pip install -r requirements.txt
cp .env.example .env   # 각 API 키를 채운다

# 1) 본문을 문장 단위로 꺼낸다
python src/emit_article.py --index 2

# 2) 고른 문장을 Gate 입력 스키마로 포장한다
python src/pack_claims.py --selection selection.json --output gate_input.json

# 3-a) LangGraph로 검증 (빠름, 권장)
python src/langgraph_pipeline.py --input gate_input.json --output result.json --limit 1

# 3-b) 또는 A형 순차 Gate 러너
python src/a_type_gate_schema_agent.py --provider gemini --input gate_input.json --output result.json --limit 1
```

## 테스트

A형 Gate의 개수·ID와 A/B 경계를 외부 API 호출 없이 검사한다.

```bash
python -m unittest tests/test_gate_policy.py
```

LLM 회귀 테스트에서는 다음을 확인한다.

- 기자 연락처·메타데이터는 G010에서 A형 실패
- 단일 사고 피해자 수는 G030에서 A형 실패
- 대상·지표·값·기간을 구조화할 수 있으면 KOSIS 검색 가능성과 무관하게 Gate 통과
- 기존 수출액 성공 사례의 `6838억 달러 → 683800000000 USD` 정규화 유지

## 성공 사례와 측정

`examples/outputs/`에는 KOSIS 대조 직전까지 완주한 실제 결과가 있다.
기존 `langgraph_success.json`, `gemini_direct_success.json`은 9-Gate 시점의 실행 스냅샷이며,
새 구조의 정적 출력 형태는 `a_type_gate_shape_example.json`에서 확인할 수 있다.

대상 주장:

> 한국의 2024년 수출이 6838억 달러를 기록해 역대 최대실적을 달성했다고 1일 산업통상자원부가 밝혔다.

기존 결과는 모든 Gate 통과, `extracted_numbers` 정규화 완료, `main_claim` 필드 충족이었다.

```text
6838억 달러 → 683,800,000,000 USD (scale=1억)
entity: 대한민국/KOR   metric: 수출액/amount   comparison: historical_max
```

`verification_result.status`는 `not_started`이며 실제 KOSIS 대조가 붙을 자리다.

## 디렉토리

```text
src/       파이프라인 코드와 공통 Gate 정책
schema/    main_claim / 출력 JSON 스키마
examples/  재현용 입력과 성공 산출물
tests/     외부 API 없이 실행하는 정책 테스트
```

## 주의

- `.env`와 원본 뉴스 데이터는 커밋하지 않는다. `.gitignore`를 따른다.
- Gemini 무료 티어는 모델·프로젝트별 요청 한도가 있으므로 대량 처리에는 유료 결제 또는 CLOVA를 고려한다.
- KOSIS에서 데이터가 검색되지 않는다는 이유를 A형 Gate 실패로 기록하지 않는다.
