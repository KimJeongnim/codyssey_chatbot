"""Run the shared search core against representative questions.

Run from the repository root with:
    python scripts/check_search_regressions.py
"""

from __future__ import annotations

import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.loaders import load_knowledge_chunks
from core.rules import DATA_DIR, load_current_rules, split_text_at_sentence_boundaries
from core.search import QueryAnswer, answer_query
from discord_bot import format_answer, split_discord_message


RULES = load_current_rules()
MAX_ITEMS_PER_TOPIC = RULES.get("summary_policy", {}).get("max_items_per_topic", 3)
MAX_SENTENCE_CHARS = RULES.get("summary_policy", {}).get("max_sentence_chars", 320)

# (질문, 필수 포함 문자열 튜플, 선택적 context dict)
CASES: list[tuple[str, tuple[str, ...], dict[str, str] | None]] = [
    ("장학금", ("오프라인 출석 월 80시간 이상", "공통으로 적용", "2회 PASS", "4회", "3회 PASS", "6회"), None),
    ("네이티브 장학금", ("오프라인 출석 월 80시간 이상", "공통으로 적용", "2회 PASS", "4회"), None),
    ("올인원 장학금", ("오프라인 출석 월 80시간 이상", "공통으로 적용", "3회 PASS", "6회"), None),
    ("멘토링", (), None),
    ("출입시간", ("22:30", "04:00"), None),
    ("수료증 언제 나와?", ("수료증 발급 시기",), None),
    ("동료평가", ("2회 PASS", "4회", "3회 PASS", "6회"), None),
    ("네이티브 동료평가", ("2회 PASS", "4회"), None),
    ("올인원 동료평가", ("3회 PASS", "6회"), None),
    ("1주차 멘토링 언제야?", (), None),
    ("주차장 자리 있어?", ("주차 불가",), None),
    ("출석 기준", ("80시간",), None),
    ("와이파이", ("비밀번호",), None),
    ("올인원 본과정", ("12월 9일",), None),
    ("소모임", ("11월", "2만 원", "입학연수과정", "12월"), None),
    ("네이티브 소모임", ("11월", "2만 원"), None),
    ("네이티브 소모임 제출 기한", ("12월 4일",), None),
    ("소모임 팀장 변경", ("팀장 변경",), None),
    ("올인원 소모임", ("입학연수과정", "12월"), None),
    ("동료평가 기준 알려줘", ("2회 PASS", "4회"), {"channel_name": "n마리너-질문방"}),
    ("동료평가 기준 알려줘", ("3회 PASS", "6회"), {"category_name": "루키마리너 1기"}),
    ("없는질문_회귀점검_9f31", (), None),
]


def fail(message: str) -> None:
    raise AssertionError(message)


def normalize(text: str) -> str:
    text = re.sub(r"\*\([^)]* 기준\)\*", "", text)
    return re.sub(r"[^가-힣a-zA-Z0-9]", "", text).lower()


def main() -> None:
    if "streamlit" in sys.modules:
        fail("core/discord_bot import 과정에서 Streamlit이 로드됐습니다.")
    discord_parts = split_discord_message("출입은 22:30부터 익일 04:00까지 제한됩니다.\n" * 100)
    if not discord_parts or any(len(part) > 2000 for part in discord_parts):
        fail("Discord 메시지 분할이 2,000자 제한을 지키지 못했습니다.")
    if any(not part.rstrip().endswith(".") for part in discord_parts):
        fail("Discord 메시지가 문장 중간에서 분할됐습니다.")
    sentence_parts = split_text_at_sentence_boundaries(
        "2026년 12월 9일입니다. 22:30부터 익일 04:00까지 출입 제한입니다.",
        max_chars=30,
    )
    if sentence_parts != [
        "2026년 12월 9일입니다.",
        "22:30부터 익일 04:00까지 출입 제한입니다.",
    ]:
        fail(f"날짜·시간 숫자가 중간에서 잘렸습니다: {sentence_parts}")

    capped = format_answer(
        QueryAnswer(
            "",
            [],
            {f"토픽 {topic}": [f"완결된 문장 {item}입니다." for item in range(5)] for topic in range(5)},
        )
    )
    cap_sections = re.findall(r"(?m)^\*\*(.+?)\*\*$", capped)
    cap_items = [line[2:] for line in capped.splitlines() if line.startswith("• ")]
    if len(cap_sections) > 3 or len(cap_items) > 9 or any(len(item) > 320 for item in cap_items):
        fail("Discord 출력이 공통 토픽·항목·문장 상한을 지키지 못했습니다.")

    primary = load_knowledge_chunks(DATA_DIR, tier="primary")
    if load_knowledge_chunks.cache_info().currsize != 1:
        fail("초기 자료 로드에서 1차 티어 외의 로더 캐시가 생성됐습니다.")
    primary_only_queries = {
        "장학금", "네이티브 장학금", "올인원 장학금", "출입시간", "수료증 언제 나와?", "동료평가",
        "네이티브 동료평가", "올인원 동료평가", "주차장 자리 있어?", "출석 기준", "와이파이",
        "올인원 본과정", "소모임", "네이티브 소모임", "네이티브 소모임 제출 기한",
        "소모임 팀장 변경", "올인원 소모임", "동료평가 기준 알려줘",
    }

    for query, required_terms, context in CASES:
        response = answer_query(query, records=primary, rules=RULES, data_dir=DATA_DIR, context=context)
        cache_key = (query, tuple(sorted((context or {}).items())))
        if query in primary_only_queries and load_knowledge_chunks.cache_info().currsize != 1:
            fail(f"1차에서 답을 찾은 {query!r} 검색이 폴백 자료까지 로드했습니다.")
        if query == "없는질문_회귀점검_9f31" and load_knowledge_chunks.cache_info().currsize < 2:
            fail("없는 질문에서 2차 폴백 자료가 지연 로드되지 않았습니다.")

        visible_summary = "\n".join(
            f"{topic}\n" + "\n".join(f"- {item}" for item in items)
            for topic, items in response.grouped.items()
        )

        if query == "없는질문_회귀점검_9f31":
            if not response.not_found or visible_summary:
                fail("없는 질문에서 빈 결과 대신 불일치 기준이 노출됐습니다.")
        elif not visible_summary.strip():
            fail(f"{query!r} (context={context})의 요약 결과가 비어 있습니다.")

        for term in required_terms:
            if term not in visible_summary:
                fail(f"{query!r} (context={context}) 결과에서 핵심 기준 {term!r}을 찾지 못했습니다.")

        if query == "올인원 소모임":
            allinone_somoim_evidence = any(
                str(record.get("track", "")).lower() in {"allinone", "올인원"}
                and "소모임" in str(record.get("content", ""))
                and "12월" in str(record.get("content", ""))
                for _, record, _ in response.results
            )
            if not allinone_somoim_evidence:
                fail("'올인원 소모임'의 12월 근거가 올인원 트랙 문서에서 검색되지 않았습니다.")

        if query in {"장학금", "네이티브 장학금", "올인원 장학금"}:
            if "오프라인 출석 월 80시간 이상" not in visible_summary or "공통으로 적용" not in visible_summary:
                fail("장학금 결과에서 양 과정 공통 오프라인 출석 80시간 기준이 보이지 않습니다.")
        if query == "네이티브 장학금" and ("3회 PASS" in visible_summary or "6회" in visible_summary):
            fail("네이티브 장학금 결과에 올인원 동료평가/PASS 기준이 섞였습니다.")
        if query == "올인원 장학금" and ("2회 PASS" in visible_summary or "4회" in visible_summary):
            fail("올인원 장학금 결과에 네이티브 동료평가/PASS 기준이 섞였습니다.")

        if query == "멘토링":
            mentoring_text = normalize(visible_summary)
            for marker in ("멘토링lms", "초기id", "초기pw", "퍼실리테이터휴무일"):
                if mentoring_text.count(marker) > 1:
                    fail(f"멘토링 결과에 동일 안내가 중복 노출됐습니다: {marker}")

        for topic, items in response.grouped.items():
            if len(items) > MAX_ITEMS_PER_TOPIC:
                fail(f"{query!r}의 {topic!r} 항목 상한 초과: {len(items)}")
            for item in items:
                plain_item = re.sub(r"\*\([^)]* 기준\)\*|[*_`]", "", item).strip()
                if len(plain_item) > MAX_SENTENCE_CHARS:
                    fail(f"{query!r} 요약 문장 상한 초과: {len(plain_item)}자")
                if re.match(r"^(?:[)\]}]|…|\.{2,}|[,;:])", item):
                    fail(f"{query!r}에 문장 앞부분이 잘린 조각이 있습니다: {item}")
                if re.search(
                    r"(?:이|가|을|를|은|는|및|또는|과|와|에|의|로|으로|하고|하며|되거나|때)$",
                    plain_item.rstrip(".!? "),
                ):
                    fail(f"{query!r} 문장이 조사·연결 어미에서 끊겼습니다: {item}")
                normalized_marker = re.sub(r"[*_`]", "", item)
                if re.search(r"\(?\s*2026\s*[-./]\s*08\s*[-./]\s*07\s*기준\s*\)?", normalized_marker):
                    fail(f"{query!r}에 구버전 기준일 표기가 노출됐습니다: {item}")
                if re.search(r"기존\s*연속\s*3회\s*PASS", item):
                    fail(f"{query!r}에 구버전 PASS 기준이 노출됐습니다: {item}")

            normalized = [normalize(item) for item in items]
            for index, current in enumerate(normalized):
                for previous in normalized[:index]:
                    if current and previous and SequenceMatcher(None, current, previous).ratio() >= 0.93:
                        fail(f"{query!r}의 {topic!r}에 유사 중복 문장이 있습니다.")

        if query == "출입시간":
            if re.search(r"스터디룸|매칭|평가\s*슬롯|슬롯\s*개방|동료평가", visible_summary):
                fail("출입 요약에 스터디룸·동료평가 문장이 섞였습니다.")
            if any(
                "교육장 이용" in topic and ("AI 네이티브" in topic or "AI 올인원" in topic)
                for topic in response.grouped
            ):
                fail("공통 출입 안내가 과정별 토픽으로 나뉘었습니다.")
        if query == "1주차 멘토링 언제야?" and any("주차 안내" in topic for topic in response.grouped):
            fail("회차 주차 질문에 차량 주차 토픽이 섞였습니다.")
        if query == "주차장 자리 있어?" and re.search(r"\d+\s*주차|주차별|주차\s*멘토링", visible_summary):
            fail("차량 주차 질문에 회차 안내가 섞였습니다.")
        if query == "네이티브 동료평가" and ("3회 PASS" in visible_summary or "6회" in visible_summary):
            fail("네이티브 질문에 올인원 기준이 섞였습니다.")
        if query == "올인원 동료평가" and ("2회 PASS" in visible_summary or "4회" in visible_summary):
            fail("올인원 질문에 네이티브 기준이 섞였습니다.")
        if context == {"channel_name": "n마리너-질문방"} and ("3회 PASS" in visible_summary or "6회" in visible_summary):
            fail("네이티브 채널 context에서 올인원 기준이 섞였습니다.")
        if context == {"category_name": "루키마리너 1기"} and ("2회 PASS" in visible_summary or "4회" in visible_summary):
            fail("올인원 카테고리 context에서 네이티브 기준이 섞였습니다.")
        if query in {"소모임", "네이티브 소모임", "네이티브 소모임 제출 기한", "소모임 팀장 변경", "올인원 소모임"} and re.search(
            r"사물함|수료증|퍼실리테이터|동료평가|안면인식", visible_summary
        ):
            fail(f"{query!r} 요약에 무관한 토픽이 섞였습니다.")
        if query in {"장학금", "멘토링", "1주차 멘토링 언제야?"} and re.search(
            r"사물함|수료증|노쇼|팀\s*구성|미션데이|특강", visible_summary
        ):
            fail(f"{query!r} 요약에 무관한 보조 토픽이 섞였습니다.")

        ctx_suffix = f" ({context})" if context else ""
        print(f"PASS  {query}{ctx_suffix}")

    print(f"\n통과: {len(CASES)}개 대표 질문 (cache_key_check={bool(cache_key)})")


if __name__ == "__main__":
    main()
