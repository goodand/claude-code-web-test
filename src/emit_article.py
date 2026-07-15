#!/usr/bin/env python3
"""
기사 본문을 한 건씩 꺼내 LLM 컨텍스트에 주입 가능한 형태로 출력한다.

문장 선별은 하지 않는다. LLM이 읽고 판단할 수 있도록 본문을 문장 단위로
번호를 붙여 내보내기만 한다. 선별된 문장은 pack_claims.py가 Gate 입력
스키마로 포장한다.

Usage:
  python emit_article.py --index 0                 # 0번 기사 전체
  python emit_article.py --index 0 --max-chars 6000  # 앞부분만
  python emit_article.py --list                    # 기사 목록만
"""

from __future__ import annotations

import argparse
import json
import re
from typing import Any, Dict, List

DEFAULT_SOURCE = "news_data_clean.json"

TITLE_KEY = "기사제목"
DATE_KEY = "작성일"
URL_KEY = "URL"
BODY_KEY = "기사 본문 전체"


def split_sentences(text: str) -> List[str]:
    """본문을 문장 단위로 나눈다. 판단 없이 기계적으로만 나눈다."""
    parts = re.split(r"(?<=[.!?。！？])\s+|\n+", text)
    return [p.strip() for p in parts if p and p.strip()]


def load_articles(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def print_list(articles: List[Dict[str, Any]]) -> None:
    for i, article in enumerate(articles):
        print(f"[{i}] {article.get(TITLE_KEY, '')} ({article.get(DATE_KEY, '')})")


def print_article(article: Dict[str, Any], index: int, max_chars: int | None) -> None:
    body = article.get(BODY_KEY, "")
    sentences = split_sentences(body)

    print(f"article_index: {index}")
    print(f"article_id: article_{index + 1:02d}")
    print(f"title: {article.get(TITLE_KEY, '')}")
    print(f"published_date: {article.get(DATE_KEY, '')}")
    print(f"url: {article.get(URL_KEY, '')}")
    print(f"body_chars: {len(body)}")
    print(f"sentence_count: {len(sentences)}")
    print("-" * 70)

    used = 0
    for sent_idx, sentence in enumerate(sentences):
        if max_chars is not None and used + len(sentence) > max_chars:
            print(f"... (이후 {len(sentences) - sent_idx}개 문장 생략, --max-chars 조정)")
            break
        print(f"[{sent_idx}] {sentence}")
        used += len(sentence)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="기사 본문을 한 건씩 문장 번호와 함께 출력")
    parser.add_argument("--source", default=DEFAULT_SOURCE)
    parser.add_argument("--index", type=int, help="출력할 기사 인덱스 (0부터)")
    parser.add_argument("--max-chars", type=int, default=None, help="출력 본문 길이 상한")
    parser.add_argument("--list", action="store_true", help="기사 목록만 출력")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    articles = load_articles(args.source)

    if args.list or args.index is None:
        print_list(articles)
        return

    if not 0 <= args.index < len(articles):
        raise SystemExit(f"index는 0~{len(articles) - 1} 범위여야 한다")

    print_article(articles[args.index], args.index, args.max_chars)


if __name__ == "__main__":
    main()
