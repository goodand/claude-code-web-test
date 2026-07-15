# 뉴스 수치 주장 검증 파이프라인 (Numeric Claim Verification)

한국어 뉴스 본문에서 **수치가 포함된 주장 문장**을 골라, LLM Gate 시퀀스를 통과시키고,
기계가 조회 가능한 `main_claim` 스키마로 정규화하는 파이프라인이다.
정규화된 주장은 이후 KOSIS(국가통계포털) 공식 통계와 대조해 사실 여부를 검증하도록 설계됐다.

이 저장소는 **KOSIS 대조 직전까지 실제로 성공한 케이스**와, 그 결과를 재현하는 코드를 담는다.

## 역할 분담

| 단계 | 담당 | 하는 일 |
|---|---|---|
| 문장 선별 | 사람/LLM(판단) | 본문을 읽고 검증 가능한 수치 주장만 고른다. 네비게이션·타임스탬프는 버린다. |
| 수치 추출·정규화 | Gate LLM | `6838억 달러 → 683800000000 USD` 처럼 단위 배수를 적용해 정규화한다. |
| Gate 검증 | Gate LLM | Gate 관문을 순서대로 통과시킨다. |
| 스키마 고정 | Gate LLM | entity·metric·value·time·region 등 `main_claim` 필드를 채운다. |
| 통계 대조 | (예정) KOSIS | `verification_result`를 채운다. **아직 미연결.** |

핵심 설계 원칙: **문장을 고르는 판단**과 **수치를 다루는 정규화**를 분리한다.
사람/LLM은 "이 문장이 검증할 만한 주장인가"만 판단하고, 수치 추출은 Gate LLM에 위임한다.

## Gate 구성 (현재 스냅샷 — 개수·경계는 조정될 수 있음)

각 Gate는 앞 Gate를 통과한 주장에만 순서대로 적용된다. 아래는 현재 목록이며
앞으로 통합·축소될 수 있다. 구조는 특정 개수에 의존하지 않는다.

| Gate | 이름 | 통과 조건 |
|---|---|---|
| G010 | 수치 포함 여부 | 검증 대상 수치 표현이 있다 |
| G020 | 주장성 여부 | 메타데이터가 아닌 사실 주장이다 |
| G030 | 수치 정규화 가능 여부 | value·unit·scale로 구조화 가능하다 |
| G040 | 통계 정보 여부 | 반복 측정 가능한 통계 지표다 |
| G050 | 국내 범위 여부 | 대한민국/국내 통계 범위다 |
| G060 | 국내 통계 출처 매핑 | 국내 공식 출처 후보를 제안할 수 있다 |
| G070 | 기간·지역·지표 완전성 | 조회 조건을 구성할 수 있다 |
| G080 | 비교 기준 검증 가능 여부 | "역대 최대" 등 비교를 구조화할 수 있다 |
| G090 | 최종 schema 고정 가능 여부 | main_claim으로 변환할 수 있다 |

식별자를 십 단위(G010, G020 …)로 매긴 것은 사이에 Gate를 끼우거나 빼도
나머지 번호가 흔들리지 않게 하기 위한 것이다.

## 두 가지 실행 방식

### 1. 순차 Gate 러너 (`src/clova_gate_schema_agent.py`)
Gate를 하나씩 개별 호출로 순서대로 평가한다. CLOVA(HCX-007)와 Gemini를 모두 지원한다.
정확하지만 Gate마다 호출이 발생해 느리고 무료 티어 한도에 취약하다.

### 2. LangGraph 최소 버전 (`src/langgraph_pipeline.py`)
Gate 시퀀스를 **한 번의 호출**로 일괄 평가한다. 호출 수를 크게 줄여 빠르며
무료 티어에서도 돌아간다. (구체적 속도 비교는 아래 "성공 사례와 측정" 참고)

```
START ──▶ run_gates ──(passed)──▶ build_main_claim ──▶ END
               │
               └──(failed / needs_review)────────────▶ END
```

## 파이프라인 실행

```bash
pip install -r requirements.txt
cp .env.example .env   # 각 API 키를 채운다

# 1) 본문을 문장 단위로 꺼낸다 (판단 없이 번호만 붙임)
python src/emit_article.py --index 2

# 2) 사람/LLM이 고른 문장을 Gate 입력 스키마로 포장한다
#    (선별 예시: examples/inputs/selection_article_03.json)
python src/pack_claims.py --selection selection.json --output gate_input.json

# 3-a) LangGraph로 검증 (빠름, 권장)
python src/langgraph_pipeline.py --input gate_input.json --output result.json --limit 1

# 3-b) 또는 순차 Gate 러너
python src/clova_gate_schema_agent.py --provider gemini --input gate_input.json --output result.json --limit 1
```

## 성공 사례와 측정

`examples/outputs/`에 KOSIS 대조 직전까지 완주한 실제 결과가 있다.

- `langgraph_success.json` — LangGraph 버전
- `gemini_direct_success.json` — 순차 Gate 러너 + Gemini

대상 주장:

> 한국의 2024년 수출이 6838억 달러를 기록해 역대 최대실적을 달성했다고 1일 산업통상자원부가 밝혔다.

결과: **모든 Gate 통과**, `extracted_numbers` 정규화 완료, `main_claim` 필드 전부 충족, `final_status: passed`.

```
6838억 달러 → 683,800,000,000 USD (scale=1억)
entity: 대한민국/KOR   metric: 수출액/amount   comparison: historical_max
```

**측정 메모 (이 실험 한정 수치):**

- 문장 선별 방식 비교 — 정규식 선별은 Gate 평균 통과 1.8/9·최종 통과 0건이었고,
  LLM 선별은 평균 7.5/9로 올라 6건 중 3건이 전체 Gate를 통과했다.
- 실행 방식 비교 — 동일 주장 기준 순차 러너 약 64초 → LangGraph 약 7초.

`verification_result.status`는 `not_started` — KOSIS 대조가 붙을 자리다.
(참고: 관세청 KOSIS 실제값은 683,609,488천불 = 6,836.09억 달러로,
기사값 6838억과 0.028% 차이라 허용오차를 넘긴다. 즉 붙이면 이 주장은 **불일치**로 잡힌다.)

## 디렉토리

```
src/       파이프라인 코드
schema/    main_claim / 출력 JSON 스키마
examples/  재현용 입력과 성공 산출물
```

## 주의

- `.env`(API 키)와 원본 뉴스 데이터는 커밋하지 않는다. `.gitignore` 참고.
- Gemini 무료 티어는 모델·프로젝트당 하루 요청 한도가 있다(예: `gemini-2.5-flash` 20회/일).
  대량 처리는 유료 결제 또는 CLOVA 사용을 권장한다.
