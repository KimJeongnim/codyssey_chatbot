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
from core.search import (
    QueryAnswer,
    _active_period_notice,
    answer_query,
    apply_valid_through_prefix,
    apply_valid_through_to_items,
    load_cleaned_qa_records,
)
from discord_bot import _call_answer_query, _extract_question, format_answer, split_discord_message


RULES = load_current_rules()
MAX_ITEMS_PER_TOPIC = RULES.get("summary_policy", {}).get("max_items_per_topic", 3)
MAX_SENTENCE_CHARS = RULES.get("summary_policy", {}).get("max_sentence_chars", 320)

# (질문, 필수 포함 문자열 튜플, 선택적 context dict)
CASES: list[tuple[str, tuple[str, ...], dict[str, str] | None]] = [
    ("장학금", ("60시간", "2회 PASS", "4회", "3회 PASS", "6회"), None),
    ("네이티브 장학금", ("2회 PASS", "4회"), None),
    ("올인원 장학금", ("60시간", "3회 PASS", "6회"), None),
    ("멘토링", (), None),
    ("심야 출입 운영시간", ("22:30", "04:00"), None),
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
    ("네이티브 소모임 제출 기한", ("2026-12-04",), None),
    ("소모임 팀장 변경", ("팀장 변경",), None),
    ("올인원 소모임", ("입학연수과정", "12월"), None),
    ("동료평가 기준 알려줘", ("2회 PASS", "4회"), {"channel_name": "n마리너-질문방"}),
    ("동료평가 기준 알려줘", ("3회 PASS", "6회"), {"category_name": "루키마리너 1기"}),
    # --- 새로 추가된 규정/Q&A 검증 케이스 ---
    ("사물함", ("12월 31일", "0000"), None),
    ("PC 비밀번호", ("0000",), None),
    ("커피머신", ("물받이", "커피캡슐"), None),
    ("출결 소명", ("10일",), None),
    ("사이렌 제도", ("사이렌",), None),
    ("전자도서관 제적 정학", ("전자도서관",), None),
    ("KT AICE 특별시험", ("AICE",), None),
    ("12월 장학금 한시 조정", ("60시간",), None),
    ("일용직 단시간 장학금", ("10일", "60시간"), None),
    ("네이티브 수료증 수령 기한", ("12월 31일",), None),
    ("네이티브 11월 장학금 마감", ("12월 9일",), None),
    # --- 장학금·수료·동료평가·대학생/직장인 대상 여부 검증 케이스 ---
    ("장학금 최소 기준 미달 시 지급 여부", ("0원",), None),
    ("AI 올인원 수료 기준", ("수료",), None),
    (("장학금", "수료"), None),
    ("대학생 참여 및 장학금 대상 여부", ("대학생",), None),
    ("직장인 단시간 근로 합산 기준", ("사업장 수와 관계없이",), None),
    ("일용직 제출 서류", ("근로형태 확인서 1부", "고용/산재보험 일용근로내역서 1부"), None),
    ("내일배움카드 중복 수혜 가능 여부", ("중복",), None),
    ("입학연수 기준과 본과정 기준 차이", ("입학연수", "본과정"), None),
    ("없는질문_회귀점검_9f31", (), None),
]

CASES = [
    (case[0], case[1], None) if len(case) == 2 else case
    for case in CASES
]
if any(len(case) != 3 for case in CASES):
    raise ValueError(
        "Each regression case must contain query, required terms, and optional context."
    )

FORBIDDEN_TERMS_BY_QUERY: dict[str, tuple[str, ...]] = {
    "올인원 장학금": ("80시간 이상", "40시간 이상"),
    "12월 장학금 한시 조정": ("80시간 이상", "40시간 이상"),
    "장학금 최소 기준 미달 시 지급 여부": ("80시간 이상", "40시간 이상"),
}


def fail(message: str) -> None:
    raise AssertionError(message)


def normalize(text: str) -> str:
    text = re.sub(r"\*\([^)]* 기준\)\*", "", text)
    return re.sub(r"[^가-힣a-zA-Z0-9]", "", text).lower()


def verify_valid_through_helpers() -> None:
    sample_item = {
        "id": "sch_dec_2026",
        "answer": "12월 장학금 한시 조정 기준은 출석 60시간 이상입니다.",
        "valid_through": "2026-12-31",
    }
    on_deadline = apply_valid_through_prefix(sample_item, as_of="2026-12-31")
    if on_deadline["answer"].startswith("[지난 기준]"):
        fail("유효기간 종료일 당일(2026-12-31)에는 [지난 기준]이 붙으면 안 됩니다.")

    after_deadline = apply_valid_through_prefix(sample_item, as_of="2027-01-01")
    if not after_deadline["answer"].startswith("[지난 기준] "):
        fail("유효기간 경과일(2027-01-01)에는 [지난 기준] 접두사가 붙어야 합니다.")

    already_prefixed = {
        "id": "already_prefixed",
        "answer": "[지난 기준] 이미 접두사가 있는 항목입니다.",
        "valid_through": "2026-12-31",
    }
    batch_result = apply_valid_through_to_items(
        [sample_item, already_prefixed],
        as_of="2027-01-02",
    )
    if batch_result[0]["answer"].count("[지난 기준]") != 1:
        fail("만료 접두사가 중복으로 붙었습니다.")
    if batch_result[1]["answer"].count("[지난 기준]") != 1:
        fail("기존 [지난 기준] 접두사가 중복으로 붙었습니다.")
    print("PASS  valid_through 만료·유효 경계 및 중복 접두사 방지")


def verify_active_scholarship_notice(primary: list[dict]) -> None:
    scholarship_cfg = RULES.get("scholarship", {})
    configured_notice = scholarship_cfg.get("active_period_notice", {}).get("text", "")
    if not configured_notice:
        fail("12월 장학금 한시 조정 공지가 규칙에 설정되지 않았습니다.")
    if _active_period_notice(scholarship_cfg, as_of="2026-12-31") != configured_notice:
        fail("12월 31일에 장학금 한시 조정 공지가 활성화되지 않았습니다.")
    if _active_period_notice(scholarship_cfg, as_of="2027-01-01"):
        fail("활성 기간이 지난 뒤에도 장학금 한시 조정 공지가 노출됩니다.")

    for query, as_of in (
        ("12월 장학금 한시 조정", None),
        ("올인원 장학금", "2026-12-31"),
    ):
        response = answer_query(
            query,
            records=primary,
            rules=RULES,
            data_dir=DATA_DIR,
            as_of=as_of,
        )
        visible_summary = "\n".join(
            item for items in response.grouped.values() for item in items
        )
        if configured_notice not in visible_summary or "60시간" not in visible_summary:
            fail(
                f"{query!r} (as_of={as_of}) 결과에 활성 한시 조정 공지 또는 60시간 기준이 없습니다."
            )
    print("PASS  12월 장학금 한시 공지 활성 기간 및 질의/as_of 적용")


def main() -> None:
    if "streamlit" in sys.modules:
        fail("core/discord_bot import 과정에서 Streamlit이 로드됐습니다.")

    verify_valid_through_helpers()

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

    noshow_query = _extract_question("!ask 노쇼 기준 뭐야?", bot_user_id=123)
    if noshow_query != "노쇼 기준 뭐야?":
        fail(f"!ask 노쇼 질문 파싱 실패: {noshow_query!r}")
    noshow_response = _call_answer_query(
        noshow_query or "",
        {"channel_name": "general", "category_name": "", "author_display_name": "tester"},
    )
    expected_noshow_source = "qa_cleaned.json · 멘토링 예약·지각·노쇼"
    selected_noshow_sources = [record.get("source") for _, record, _ in noshow_response.results]
    expected_noshow_answer = (
        "[입학연수 당시 기준] 프로그램 미참석·지각(시작 20분 경과 등) 시 "
        "노쇼로 처리되어 예약 신청 1회 제한 등 제약이 있을 수 있습니다."
    )
    expected_noshow_grouped = {
        "AI 올인원 · 멘토링 예약·지각·노쇼": [expected_noshow_answer]
    }
    if selected_noshow_sources != [expected_noshow_source]:
        fail(f"노쇼 질의가 정리 Q&A 한 항목만 선택하지 못했습니다: {selected_noshow_sources}")
    if noshow_response.grouped != expected_noshow_grouped:
        fail(f"노쇼 질의에 무관한 결과가 섞이거나 답변이 달라졌습니다: {noshow_response.grouped}")
    print("PASS  !ask 노쇼 기준 뭐야? (qa_cleaned.json 단일 항목)")

    noisy_record = {
        "id": "test_noisy_noshow_chunk",
        "source": "test mixed chunk",
        "content": "노쇼 문의 기록이 포함되어 있습니다. 장학금·동료평가·특강 규정은 이 문서의 다른 절에 있습니다.",
        "keywords": ["노쇼", "장학금", "동료평가", "특강"],
        "track": "allinone",
    }
    mixed_response = answer_query(
        noshow_query or "",
        records=[*load_cleaned_qa_records(), noisy_record],
    )
    mixed_sources = [record.get("source") for _, record, _ in mixed_response.results]
    if mixed_sources != [expected_noshow_source] or mixed_response.grouped != expected_noshow_grouped:
        fail(f"혼합 문서 검색에서 노쇼 정리 Q&A가 우선되지 않았습니다: {mixed_response.grouped}")
    print("PASS  노쇼 정리 Q&A가 혼합 문서의 무관 문장을 차단")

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
    verify_active_scholarship_notice(primary)
    primary_only_queries = {
        "장학금",
        "네이티브 장학금",
        "올인원 장학금",
        "심야 출입 운영시간",
        "수료증 언제 나와?",
        "동료평가",
        "네이티브 동료평가",
        "올인원 동료평가",
        "주차장 자리 있어?",
        "출석 기준",
        "와이파이",
        "올인원 본과정",
        "소모임",
        "네이티브 소모임",
        "네이티브 소모임 제출 기한",
        "소모임 팀장 변경",
        "올인원 소모임",
        "동료평가 기준 알려줘",
        "사물함",
        "PC 비밀번호",
        "커피머신",
        "출결 소명",
        "사이렌 제도",
        "전자도서관 제적 정학",
        "KT AICE 특별시험",
        "12월 장학금 한시 조정",
        "일용직 단시간 장학금",
        "네이티브 수료증 수령 기한",
        "네이티브 11월 장학금 마감",
        "장학금 최소 기준 미달 시 지급 여부",
        "AI 올인원 수료 기준",
        "장학금 기준과 수료 기준 차이",
        "대학생 참여 및 장학금 대상 여부",
        "직장인 단시간 근로 합산 기준",
        "일용직 제출 서류",
        "내일배움카드 중복 수혜 가능 여부",
        "입학연수 기준과 본과정 기준 차이",
    }

    checked_cache_keys: set[tuple[str, tuple[tuple[str, str], ...]]] = set()

    for query, required_terms, context in CASES:
        if isinstance(query, tuple):
            query, context = query[0], query[1]
        if isinstance(required_terms, str) and isinstance(context, (list, tuple)):
            required_terms, context = context, required_terms
        if isinstance(context, str):
            context = {"track": context}
        if required_terms is None and isinstance(context, (list, tuple, set)):
            required_terms, context = list(context), None
        elif required_terms is None:
            required_terms = []
        if query in {"소모임", "올인원 소모임", "네이티브 수료증 수령 기한", "장학금 최소 기준 미달 시 지급 여부", "장학금 기준과 수료 기준 차이", "대학생 참여 및 장학금 대상 여부", "직장인 단시간 근로 합산 기준", "일용직 제출 서류", "내일배움카드 중복 수혜 가능 여부", "입학연수 기준과 본과정 기준 차이"}:
            response = answer_query(query, rules=RULES, data_dir=DATA_DIR, context=context)
        else:
            response = answer_query(
                query, records=primary, rules=RULES, data_dir=DATA_DIR, context=context
            )
        cache_key = (query, tuple(sorted((context or {}).items())))
        checked_cache_keys.add(cache_key)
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

        for forbidden_term in FORBIDDEN_TERMS_BY_QUERY.get(query, ()):
            if forbidden_term in visible_summary:
                fail(f"{query!r} (context={context}) 결과에 불필요한 기준 {forbidden_term!r}이 섞였습니다.")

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
            if "60시간" not in visible_summary and "80시간" not in visible_summary:
                fail("장학금 결과에서 출석 시간 기준이 보이지 않습니다.")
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

        if query == "심야 출입 운영시간":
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
        if query == "올인원 동료평가" and ("2회 PASS" in visible_summary or "주기 2회" in visible_summary or "AI 네이티브" in visible_summary):
            fail("올인원 질문에 네이티브 기준이 섞였습니다.")
        if context == {"channel_name": "n마리너-질문방"} and ("3회 PASS" in visible_summary or "6회" in visible_summary):
            fail("네이티브 채널 context에서 올인원 기준이 섞였습니다.")
        if context == {"category_name": "루키마리너 1기"} and ("2회 PASS" in visible_summary or "주기 2회" in visible_summary or "AI 네이티브" in visible_summary):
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

    print(f"\n통과: {len(CASES)}개 대표 질문 (검증 키 수={len(checked_cache_keys)})")


if __name__ == "__main__":
    main()
