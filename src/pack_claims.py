#!/usr/bin/env python3
"""
LLM이 직접 골라낸 "수치가 포함된 주장 문장"을 Gate 입력 스키마로 포장한다.

이 도구는 어떤 문장이 주장인지 판단하지 않는다. 판단은 LLM이 이미 끝냈고,
수치 추출·정규화는 clova_gate_schema_agent.py 안의 CLOVA가 담당한다.
따라서 extracted_numbers는 의도적으로 빈 배열로 둔다.

입력 selection 파일 형식:
{
  "articles": [
    {
      "article_index": 0,
      "claims": [
        {"sentence_index": 12, "text": "최저임금이 시간당 1만30원으로 인상된다"},
        {"sentence_index": 14, "text": "..."}
      ]
    }
  ]
}

Usage:
  python pack_claims.py --selection selection.json --output gate_input.json
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

KST = timezone(timedelta(hours=9))

DEFAULT_SOURCE = "news_data_clean.json"

TITLE_KEY = "기사제목"
DATE_KEY = "작성일"
URL_KEY = "URL"
BODY_KEY = "기사 본문 전체"
SECTION_KEY = "URL_1차섹션"


def build_claim(article_id: str, claim_index: int, entry: Dict[str, Any]) -> Dict[str, Any]:
    text = entry["text"].strip()
    if not text:
        raise ValueError(f"{article_id}: 빈 문장은 포장할 수 없다")

    return {
        "claim_id": f"{article_id}_claim_{claim_index + 1:02d}",
        "claim_original": text,
        "claim_sentence_index": entry.get("sentence_index"),
        "claim_context_before": entry.get("context_before"),
        "claim_context_after": entry.get("context_after"),
        # CLOVA가 채운다. LLM도 이 도구도 수치를 건드리지 않는다.
        "extracted_numbers": [],
        "gate_logs": [],
        "final_status": "needs_review",
        "failed_gate": None,
        "failed_reason_code": None,
        "main_claim": None,
    }


def build_article(source: Dict[str, Any], index: int, claims: List[Dict[str, Any]]) -> Dict[str, Any]:
    article_id = f"article_{index + 1:02d}"
    return {
        "article_id": article_id,
        "title": source.get(TITLE_KEY, ""),
        "published_date": source.get(DATE_KEY, ""),
        "url": source.get(URL_KEY, ""),
        "publisher": None,
        "section": source.get(SECTION_KEY),
        "raw_text": source.get(BODY_KEY, ""),
        "numeric_claim_candidates": [
            build_claim(article_id, i, entry) for i, entry in enumerate(claims)
        ],
    }


def pack(source_path: str, selection: Dict[str, Any]) -> Dict[str, Any]:
    with open(source_path, "r", encoding="utf-8") as f:
        source_articles = json.load(f)

    articles: List[Dict[str, Any]] = []
    for item in selection["articles"]:
        index = item["article_index"]
        if not 0 <= index < len(source_articles):
            raise ValueError(f"article_index {index}가 원본 범위를 벗어난다")
        articles.append(build_article(source_articles[index], index, item.get("claims", [])))

    now = datetime.now(KST)
    return {
        "schema_version": "1.0.0",
        "pipeline_run_id": f"run_{now.strftime('%Y%m%d_%H%M%S')}",
        "created_at": now.isoformat(timespec="seconds"),
        "input": {
            "source_file": source_path,
            "source_format": "json",
            "csv_to_json_tool": "csvkit-tool",
            "encoding": "utf-8",
            "row_count": len(articles),
        },
        "articles": articles,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LLM이 고른 문장을 Gate 입력 스키마로 포장")
    parser.add_argument("--selection", required=True, help="LLM 선별 결과 JSON")
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="원본 기사 JSON")
    parser.add_argument("--output", required=True, help="Gate 입력 JSON 출력 경로")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    with open(args.selection, "r", encoding="utf-8") as f:
        selection = json.load(f)

    packed = pack(args.source, selection)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(packed, f, ensure_ascii=False, indent=2)

    claim_count = sum(len(a["numeric_claim_candidates"]) for a in packed["articles"])
    print(f"saved: {args.output}")
    print(f"articles: {len(packed['articles'])}, claims: {claim_count}")


if __name__ == "__main__":
    main()
