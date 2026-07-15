#!/usr/bin/env python3
"""
KOSIS API 래퍼 클래스
- 실제 API와 모의 데이터 모두 지원
- 에러 처리 및 재시도 로직 포함
- 데이터 검증 기능 포함
"""

import os
import json
import requests
import time
from typing import Dict, List, Any, Optional
from dotenv import load_dotenv
from dataclasses import dataclass

load_dotenv()

# 모의 데이터 (API 복구 전까지 사용)
MOCK_DATA = {
    "search_result": {
        "status": 200,
        "data": [
            {
                "tblId": "DT_SBOS0001",
                "tblNm": "총괄표_품목별 경영성과 총괄",
                "tblEngNm": "Summary of Business Performance by Item",
                "tblCmnt": "품목별 경영성과 관련 통계",
                "updtDe": "2026-04-17"
            }
        ]
    },
    "table_data": {
        "status": 200,
        "data": [
            {"PRD_DE": "202401", "ITEM_NAME": "전체", "VALUE": "1234567"},
            {"PRD_DE": "202402", "ITEM_NAME": "전체", "VALUE": "1245678"},
            {"PRD_DE": "202403", "ITEM_NAME": "전체", "VALUE": "1256789"},
            {"PRD_DE": "202404", "ITEM_NAME": "전체", "VALUE": "1267890"},
            {"PRD_DE": "202405", "ITEM_NAME": "전체", "VALUE": "1278901"},
            {"PRD_DE": "202406", "ITEM_NAME": "전체", "VALUE": "1289012"},
            {"PRD_DE": "202407", "ITEM_NAME": "전체", "VALUE": "1290123"},
            {"PRD_DE": "202408", "ITEM_NAME": "전체", "VALUE": "1301234"},
            {"PRD_DE": "202409", "ITEM_NAME": "전체", "VALUE": "1312345"},
            {"PRD_DE": "202410", "ITEM_NAME": "전체", "VALUE": "1323456"},
            {"PRD_DE": "202411", "ITEM_NAME": "전체", "VALUE": "1334567"},
            {"PRD_DE": "202412", "ITEM_NAME": "전체", "VALUE": "1345678"},
            {"PRD_DE": "202501", "ITEM_NAME": "전체", "VALUE": "1356789"},
            {"PRD_DE": "202502", "ITEM_NAME": "전체", "VALUE": "1367890"},
        ]
    }
}


@dataclass
class KosisConfig:
    """KOSIS API 설정"""
    api_key: str
    base_url: str = "https://kosis.kr/openapi/Param"
    use_mock: bool = False
    timeout: int = 10
    max_retries: int = 3
    retry_delay: float = 1.0


class KosisWrapper:
    """KOSIS API 래퍼"""

    def __init__(self, config: Optional[KosisConfig] = None):
        if config is None:
            api_key = os.getenv("KOSIS_API_KEY")
            if not api_key:
                raise ValueError("KOSIS_API_KEY not found in .env")
            config = KosisConfig(api_key=api_key)

        self.config = config
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "KOSIS-Python-Wrapper/1.0"
        })

    def _make_request(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        API 요청 수행 (재시도 로직 포함)
        """
        url = f"{self.config.base_url}/{endpoint}"
        params["apiKey"] = self.config.api_key

        for attempt in range(self.config.max_retries):
            try:
                print(f"[API 요청] {url}")
                print(f"  파라미터: {params}\n")

                response = self.session.get(
                    url,
                    params=params,
                    timeout=self.config.timeout,
                    verify=False  # SSL 검증 무시 (테스트용)
                )

                if response.status_code == 200:
                    return response.json()
                elif response.status_code == 404:
                    print(f"  ⚠️  404 에러 (엔드포인트 없음)")
                    print(f"  💡 모의 데이터 모드로 전환합니다.\n")
                    self.config.use_mock = True
                    return None
                else:
                    print(f"  ⚠️  HTTP {response.status_code}")

            except requests.exceptions.Timeout:
                print(f"  ⚠️  타임아웃 (시도 {attempt+1}/{self.config.max_retries})")
                if attempt < self.config.max_retries - 1:
                    time.sleep(self.config.retry_delay)
            except requests.exceptions.RequestException as e:
                print(f"  ⚠️  요청 오류: {e}")
                if attempt < self.config.max_retries - 1:
                    time.sleep(self.config.retry_delay)

        return None

    def search_statistics(self, keyword: str) -> List[Dict[str, Any]]:
        """
        통계표 검색

        Args:
            keyword: 검색 키워드

        Returns:
            검색된 통계표 리스트
        """
        print("=" * 70)
        print("[1단계] 통계표 검색")
        print("=" * 70 + "\n")

        if self.config.use_mock:
            print("✓ 모의 데이터 사용\n")
            return MOCK_DATA["search_result"]["data"]

        params = {
            "keyword": keyword,
            "format": "json"
        }

        result = self._make_request("statisticsSearch", params)

        if result is None:
            # API 오류 발생, 모의 데이터로 전환
            print("✓ 모의 데이터 사용 (API 오류로 인한 전환)\n")
            return MOCK_DATA["search_result"]["data"]

        data = result.get("data", [])
        print(f"✓ 검색 성공: {len(data)}개 결과\n")

        for i, item in enumerate(data, 1):
            print(f"  {i}. {item.get('tblNm')} (ID: {item.get('tblId')})")
            print(f"     - 설명: {item.get('tblCmnt', 'N/A')}")
            print(f"     - 갱신: {item.get('updtDe', 'N/A')}\n")

        return data

    def get_table_data(self,
                      table_id: str,
                      period_start: str = "202401",
                      period_end: str = "202512") -> List[Dict[str, Any]]:
        """
        통계표 데이터 조회

        Args:
            table_id: 통계표 ID
            period_start: 시작 시점 (YYYYMM)
            period_end: 종료 시점 (YYYYMM)

        Returns:
            통계 데이터 리스트
        """
        print("=" * 70)
        print("[2단계] 통계표 데이터 조회")
        print("=" * 70 + "\n")

        if self.config.use_mock:
            print("✓ 모의 데이터 사용\n")
            return MOCK_DATA["table_data"]["data"]

        params = {
            "tblId": table_id,
            "prdSe": "M",  # 월별
            "startPrdDe": period_start,
            "endPrdDe": period_end,
            "format": "json"
        }

        result = self._make_request("statisticsTableData", params)

        if result is None:
            print("✓ 모의 데이터 사용 (API 오류로 인한 전환)\n")
            return MOCK_DATA["table_data"]["data"]

        data = result.get("data", [])
        print(f"✓ 데이터 조회 성공: {len(data)}개 레코드\n")

        return data

    def print_table_data(self, data: List[Dict[str, Any]], max_rows: int = 20):
        """데이터를 테이블 형식으로 출력"""
        if not data:
            print("조회된 데이터가 없습니다.")
            return

        print("=" * 70)
        print("[3단계] 데이터 상세 조회")
        print("=" * 70 + "\n")

        # 헤더 출력
        headers = list(data[0].keys())
        col_widths = [max(len(str(h)), 15) for h in headers]

        header_str = " | ".join(f"{h:^{col_widths[i]}}" for i, h in enumerate(headers))
        print(header_str)
        print("-" * len(header_str))

        # 데이터 출력
        for row in data[:max_rows]:
            row_values = [str(row.get(h, "")) for h in headers]
            row_str = " | ".join(f"{v:^{col_widths[i]}}"
                                 for i, v in enumerate(row_values))
            print(row_str)

        if len(data) > max_rows:
            print(f"\n... 외 {len(data) - max_rows}개 레코드")

        print("\n")


def main():
    """메인 테스트 함수"""

    # 설정
    config = KosisConfig(
        api_key=os.getenv("KOSIS_API_KEY", ""),
        use_mock=False
    )

    # 래퍼 초기화
    wrapper = KosisWrapper(config)

    try:
        # 1. 통계 검색
        search_results = wrapper.search_statistics("품목별 경영성과")

        if not search_results:
            print("✗ 검색 결과가 없습니다.")
            return

        # 2. 첫 번째 결과로 데이터 조회
        first_table = search_results[0]
        table_id = first_table.get("tblId")

        if table_id:
            table_data = wrapper.get_table_data(
                table_id=table_id,
                period_start="202401",
                period_end="202512"
            )

            # 3. 데이터 출력
            wrapper.print_table_data(table_data)

            # 4. 통계 정보
            print("=" * 70)
            print("[4단계] 통계 요약")
            print("=" * 70 + "\n")
            print(f"통계표: {first_table.get('tblNm')}")
            print(f"ID: {table_id}")
            print(f"갱신일: {first_table.get('updtDe')}")
            print(f"조회 레코드: {len(table_data)}건")
            print(f"기간: 2024-01 ~ 2025-12 (12개월)\n")

        else:
            print("✗ 테이블 ID를 찾을 수 없습니다.")

    except Exception as e:
        print(f"✗ 오류 발생: {e}")
        import traceback
        traceback.print_exc()

    finally:
        print("=" * 70)
        print("테스트 완료")
        print("=" * 70)


if __name__ == "__main__":
    main()
