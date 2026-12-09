from dataclasses import dataclass, field
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from typing import Any

from .loaders import load_knowledge_chunks
from .rules import *


CLEANED_QA_FILE = Path(__file__).resolve().parent.parent / "data" / "qa" / "qa_cleaned.json"

CORE_FILTER_STOPWORDS = {
    "기준",
    "규정",
    "요건",
    "조건",
    "안내",
    "방법",
    "절차",
    "일정",
    "기간",
    "뭐야",
    "무엇",
    "어떻게",
    "언제",
    "어디",
    "알려줘",
    "알려주세요",
    "궁금해",
    "궁금합니다",
    "대한",
    "관련",
    "질문",
    "문의",
    "확인",
    "처리",
    "제한",
    "불이익",
    "네이티브",
    "올인원",
    "native",
    "allinone",
    "all-in-one",
}


@dataclass
class QueryAnswer:
    query: str = ""
    results: list[tuple[int, dict[str, Any], list[str]]] = field(default_factory=list)
    grouped: dict[str, list[str]] = field(default_factory=dict)
    resolved_track: str | None = None
    not_found: bool = False
    fallback_used: bool = False


AnswerResult = QueryAnswer


def _normalize_cleaned_track(raw_track: Any) -> str:
    val = str(raw_track or "").strip().lower()
    if val in ("native", "네이티브", "ai 네이티브"):
        return "native"
    if val in ("allinone", "all-in-one", "올인원", "ai 올인원"):
        return "allinone"
    return "common"


def load_cleaned_qa_records(qa_file: Path = CLEANED_QA_FILE) -> list[dict[str, Any]]:
    """Load qa_cleaned.json items and adapt them to the search_chunks record schema."""
    if not qa_file.exists():
        return []
    with qa_file.open("r", encoding="utf-8") as f:
        items = json.load(f)
    if not isinstance(items, list):
        return []

    records: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        track_norm = _normalize_cleaned_track(item.get("track"))
        topic = str(item.get("topic") or "문의사항 Q&A").strip()
        question = str(item.get("question") or "").strip()
        answer = str(item.get("answer") or "").strip()
        keywords = item.get("keywords") or []
        if isinstance(keywords, list):
            kw_list = [str(k).strip().lower() for k in keywords if str(k).strip()]
        else:
            kw_list = [str(keywords).strip().lower()] if str(keywords).strip() else []

        content_lines = [part for part in (question, answer) if part]
        records.append(
            {
                "id": item.get("id", f"qa_cleaned_{idx}"),
                "source": f"qa_cleaned.json · {topic}",
                "content": "\n".join(content_lines),
                "keywords": kw_list,
                "track": track_norm,
                "doc_date": str(item.get("updated_at") or ""),
                "recency_bonus": 40,
                "is_cleaned_qa": True,
            }
        )
    return records


def _extract_required_core_terms(query: str) -> list[str]:
    """Extract specific non-generic terms (such as '노쇼') that should appear when present."""
    tokens = extract_keywords(query)
    particles = (
        "에서",
        "으로",
        "까지",
        "부터",
        "이랑",
        "은",
        "는",
        "이",
        "가",
        "을",
        "를",
        "에",
        "와",
        "과",
        "로",
        "도",
        "만",
    )

    def is_generic(token: str) -> bool:
        if token in CORE_FILTER_STOPWORDS:
            return True
        return any(
            token.startswith(stopword) and token[len(stopword) :] in particles
            for stopword in CORE_FILTER_STOPWORDS
        )

    core: list[str] = []
    for tok in tokens:
        if is_generic(tok):
            continue
        if len(tok) >= 2 and tok not in core:
            core.append(tok)
    return core


def resolve_track(query: str, context: dict[str, str] | None = None) -> str | None:
    """Resolve target course track ('native', 'allinone', or None) from query & context."""
    q = (query or "").lower()
    if any(k in q for k in ("네이티브", "native", "n마리너", "final-project", "final project")):
        return "native"
    if any(
        k in q
        for k in (
            "올인원",
            "allinone",
            "all-in-one",
            "입학연수",
            "본과정",
            "루키마리너",
            "마리너1기",
            "발대식",
            "체육대회",
        )
    ):
        return "allinone"

    ctx = context or {}
    combined_ctx = " ".join(
        str(ctx.get(k, "") or "")
        for k in ("track", "channel_name", "category_name", "author_display_name")
    ).lower()
    if "n마리너" in combined_ctx or "네이티브" in combined_ctx or "native" in combined_ctx:
        return "native"
    if (
        "루키마리너" in combined_ctx
        or "마리너1기" in combined_ctx
        or "올인원" in combined_ctx
        or "allinone" in combined_ctx
        or "all-in-one" in combined_ctx
    ):
        return "allinone"
    return None


def _record_track(rec: dict[str, Any]) -> str | None:
    """Extract normalized track ('common', 'native', 'allinone', or None) from a record."""
    raw_track = str(rec.get("track", "") or "").strip().lower()
    if raw_track in ("native", "네이티브"):
        return "native"
    if raw_track in ("allinone", "all-in-one", "올인원"):
        return "allinone"
    if raw_track in ("common", "공통"):
        return "common"
    return _peer_review_course(rec.get("source", "")) or _peer_review_course(rec.get("content", ""))


def _is_comparison_query(query: str) -> bool:
    q = (query or "").lower()
    return any(k in q for k in ("비교", "차이", "동시수강", "둘 다", "각각"))


def extract_keywords(query: str) -> list[str]:
    words = [w.lower() for w in re.findall(r"[가-힣a-zA-Z0-9_-]+", query)]
    filtered = [w for w in words if len(w) > 1]
    return filtered if filtered else words


def expand_keywords_with_synonyms(keywords: list[str]) -> list[str]:
    expanded = set(keywords)
    weekly_only_query = _matches_any(
        " ".join(keywords), FILTER_RULES["parking"]["weekly_context_patterns"]
    ) and not _matches_any(" ".join(keywords), FILTER_RULES["parking"]["vehicle_context_patterns"])
    for kw in keywords:
        for group in SYNONYM_GROUPS:
            if weekly_only_query and any(term in group for term in ("주차장", "주차등록", "parking")):
                continue
            if any(kw in term or term in kw for term in group):
                expanded.update(group)
    return list(expanded)


def _record_searchable_text(rec: dict[str, Any]) -> str:
    kw_part = " ".join(str(k) for k in (rec.get("keywords") or []))
    return f"{rec.get('source', '')} {rec.get('content', '')} {kw_part}".lower()


def search_chunks(
    query: str,
    records: list[dict],
    prioritize_latest: bool = True,
    top_k: int = 8,
    context: dict[str, str] | None = None,
) -> list[tuple[int, dict, list[str]]]:
    base_keywords = extract_keywords(query)
    core_terms = _extract_required_core_terms(query)
    search_terms = expand_keywords_with_synonyms(base_keywords)
    resolved_track = resolve_track(query, context=context)
    comparison_q = _is_comparison_query(query)
    is_completion_q = any(k in query.lower() for k in QUERY_TERMS["completion"])
    is_access_q = _is_access_query(query)
    is_parking_q = _is_parking_query(query)
    is_peer_review_q = _is_peer_review_query(query)
    requested_peer_course = _peer_review_course(query) or (
        resolved_track if resolved_track in ("native", "allinone") and not comparison_q else None
    )
    is_wifi_q = any(k in query.lower() for k in QUERY_TERMS["wifi"])
    scored: list[tuple[int, dict, list[str]]] = []

    has_direct_core_match = any(
        any(term in _record_searchable_text(rec) for term in core_terms)
        for rec in records
    ) if core_terms else False

    for rec in records:
        haystack = _record_searchable_text(rec)
        rec_track = _record_track(rec)

        if has_direct_core_match and core_terms:
            if not any(term in haystack for term in core_terms):
                continue

        if requested_peer_course:
            source_course = _peer_review_course(rec.get("source", ""))
            record_courses = _peer_review_courses(rec.get("source", "")) | _peer_review_courses(
                rec.get("content", "")
            )
            if source_course and source_course != requested_peer_course:
                continue
            if not source_course and record_courses and requested_peer_course not in record_courses:
                continue

        if resolved_track in ("native", "allinone") and not comparison_q:
            opposite_track = "allinone" if resolved_track == "native" else "native"
            if rec_track == opposite_track:
                continue

        matched_base = [kw for kw in dict.fromkeys(base_keywords) if kw in haystack]
        matched_rel = [t for t in dict.fromkeys(search_terms) if t in haystack]

        if not matched_base and not matched_rel:
            continue

        base_score = sum(haystack.count(kw) for kw in matched_base) * 8
        rel_score = sum(haystack.count(t) for t in matched_rel) * 4
        latest_bonus = rec.get("recency_bonus", 0) if prioritize_latest else 0
        cleaned_bonus = 30 if rec.get("is_cleaned_qa") else 0
        track_bonus = 0
        if resolved_track in ("native", "allinone"):
            if rec_track == resolved_track:
                track_bonus = 20
            elif rec_track == "common":
                track_bonus = 8

        total_score = (
            base_score
            + rel_score
            + (len(matched_base) * 10)
            + latest_bonus
            + cleaned_bonus
            + track_bonus
        )

        if is_completion_q and _matches_any(haystack, FILTER_RULES["overseas_training_noise_patterns"]):
            total_score -= 45
        if (
            is_parking_q
            and _matches_any(haystack, FILTER_RULES["parking"]["weekly_context_patterns"])
            and not _matches_any(haystack, FILTER_RULES["parking"]["vehicle_context_patterns"])
        ):
            continue
        if is_access_q and _matches_any(haystack, FILTER_RULES["access"]["search_penalty_patterns"]):
            total_score -= 35
        if is_wifi_q and any(w not in haystack for w in FILTER_RULES["wifi"]["search_presence_terms"]):
            total_score -= 30

        matched_display = matched_base if matched_base else matched_rel
        scored.append((total_score, rec, matched_display))

    scored.sort(key=lambda item: (item[0], item[1].get("doc_date", "")), reverse=True)
    selected = scored[:top_k]

    def result_course(item: tuple[int, dict, list[str]]) -> str | None:
        track = _record_track(item[1])
        if track in ("native", "allinone"):
            return track
        return _peer_review_course(item[1].get("source", "")) or _peer_review_course(
            item[1].get("content", "")
        )

    if (
        not has_direct_core_match
        and requested_peer_course is None
        and resolved_track is None
        and top_k >= 2
        and selected
    ):
        for course in ("native", "allinone"):
            selected_courses = {result_course(item) for item in selected}
            if course in selected_courses:
                continue
            course_match = next(
                (item for item in scored if result_course(item) == course),
                None,
            )
            if course_match:
                course_counts: dict[str | None, int] = {}
                for item in selected:
                    item_course = result_course(item)
                    course_counts[item_course] = course_counts.get(item_course, 0) + 1
                replace_idx = next(
                    (
                        idx
                        for idx in range(len(selected) - 1, -1, -1)
                        if result_course(selected[idx]) is None
                        or course_counts.get(result_course(selected[idx]), 0) > 1
                    ),
                    len(selected) - 1,
                )
                selected[replace_idx] = course_match
    return selected


def unpack_table_like_lines(line: str) -> list[str]:
    s = re.sub(r"\s+", " ", line).strip()
    s = re.sub(r"^(?:ｏ|o|·|•|-\s*|\*\s*)+", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"^(?:[-*•]\s*)?답변\s*[:：]\s*", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(
        r"\s*코디세이\s*멘토\s*운영\s*·\s*학생\s*\(참여자\)\s*사용자\s*매뉴얼\s*\d+\s*/\s*\d+\s*$",
        "",
        s,
    ).strip()
    s = re.sub(r"([.!?다요함음됨임])\d+(?=\s|$)", r"\1", s)

    if ("출입시간" in s and "지급액" in s) or (s.count("만 원") >= 2) or ("0원" in s and "만 원" in s):
        parts = re.split(
            r"\s+(?=(?:월\s*)?\d+만\s*원(?:\s*\([^)]*\))?|0원\s*(?:\([^)]*\))?)", s
        )
        cleaned_parts = [p.strip(" ·-") for p in parts if p.strip(" ·-")]
        if len(cleaned_parts) > 1:
            return [
                sentence
                for part in cleaned_parts
                for sentence in split_text_at_sentence_boundaries(part)
            ]

    return split_text_at_sentence_boundaries(s)


def has_criteria_or_number(text: str, query: str = "") -> bool:
    if _is_completion_issuance_query(query):
        return (
            any(term in text for term in ("수료증", "증명서"))
            and _matches_any(text, [r"발급|수령|나오"])
            and _matches_any(text, [r"20\d{2}|\d{1,2}\s*월|수료\s*후|수료일로부터|공지|예정"])
        )
    if any(k in query.lower() for k in ["수료", "수료기준", "수료요건"]):
        has_completion_cue = any(
            k in text
            for k in [
                "수료기준",
                "수료 기준",
                "수료 요건",
                "수료요건",
                "수료 조건",
                "수료 가능",
                "수료 불가",
                "수료 대상",
                "미수료",
                "이수",
                "출석",
                "과제",
                "기준",
                "요건",
                "조건",
                "충족",
                "달성",
                "이상",
                "미만",
                "이하",
                "초과",
                "%",
                "시간",
                "회",
            ]
        )
        return has_completion_cue

    has_num = bool(
        re.search(r"\d+\s*(?:시간|회|번|일|개월|주|만\s*원|원|%|점|명|시|분|층|월)", text)
    )
    has_cond = any(
        k in text.lower()
        for k in [
            "이상",
            "미만",
            "이하",
            "초과",
            "기준",
            "조건",
            "요건",
            "필수",
            "반드시",
            "제외",
            "예외",
            "미달",
            "차등",
            "환수",
            "중복",
            "의무",
            "절차",
            "비밀번호",
            "암호",
            "와이파이",
            "wi-fi",
            "wifi",
            "이전",
            "개방",
            "운영",
            "제한",
            "동일",
            "접속",
            "공유기",
            "연결",
            "수료",
            "출석",
            "과제",
            "오픈",
            "예약",
            "멘토링",
            "소모임",
        ]
    )
    return has_num or has_cond


def _is_truncated_fragment(text: str) -> bool:
    s = text.strip()
    if re.match(r"^(?:\.{2,}|…+|[,;:|])\s*", s):
        return True
    if re.search(
        r"(?:이|가|을|를|은|는|및|또는|과|와|에|의|로|으로|하고|하며|되거나|시|때)\s*$",
        s,
    ):
        return True
    if s.endswith(":"):
        return True
    if s.count(")") > s.count("(") or s.count("]") > s.count("[") or s.count("}") > s.count("{"):
        return True
    if re.match(r"^(?:[)\]}]|[,，;；:：])", s):
        return True
    return False


def _topic_axis_is_relevant(query: str, sentence: str) -> bool:
    """Keep a sentence when it supports the query's main subject axis."""
    profiles = TOPIC_FILTER_RULES.get("topic_relevance", {})
    q = query.lower()
    s = sentence.lower()
    for profile in profiles.values():
        query_patterns = profile.get("query_patterns", [])
        if not _matches_any(q, query_patterns):
            continue
        for scoped_rule in profile.get("query_scoped_sentence_patterns", []):
            if _matches_any(s, scoped_rule.get("sentence_patterns", [])) and not _matches_any(
                q, scoped_rule.get("query_patterns", [])
            ):
                return False
        anchors = profile.get("sentence_anchor_patterns", [])
        unrelated = profile.get("unrelated_axis_patterns", [])
        if anchors and not _matches_any(s, anchors):
            return False
        if _matches_any(s, unrelated) and (
            profile.get("reject_any_unrelated_axis", False) or not _matches_any(s, anchors)
        ):
            return False
    return True


def is_summary_noise_line(
    line: str, query: str = "", source_name: str = "", rules: dict[str, Any] | None = None
) -> bool:
    s = line.strip()
    if not s:
        return True
    document_noise = FILTER_RULES["document_noise"]
    if _matches_any(s, document_noise["heading_patterns"]):
        return True
    if _matches_any(s, document_noise["filename_patterns"]):
        return True
    if _matches_any(s, document_noise["fragment_patterns"]):
        return True
    if _matches_any(s, document_noise.get("fragment_prefix_patterns", [])):
        return True
    if _matches_any(s, FILTER_RULES["summary_noise_patterns"]):
        return True
    if _is_truncated_fragment(s):
        return True
    peer_rules = FILTER_RULES.get("peer_review", {})
    if (rules or {}).get("summary_policy", {}).get(
        "hide_superseded_historical_versions", True
    ) and _matches_any(s, peer_rules.get("historical_version_patterns", [])):
        return True
    if _matches_any(s, peer_rules.get("stale_patterns", [])) and not _matches_any(
        s, peer_rules.get("current_criteria_patterns", [])
    ):
        return True
    if re.search(r"(어떻게\s*해야|알려주세요|궁금합니다|인가요\?|까요\?)\s*$", s) and not has_criteria_or_number(
        s, query=query
    ):
        return True
    if any(k in query.lower() for k in QUERY_TERMS["completion"]):
        combined = f"{source_name} {s}".lower()
        if _matches_any(combined, FILTER_RULES["overseas_training_noise_patterns"]):
            return True
        if _matches_any(s, FILTER_RULES["completion_off_topic_patterns"]):
            return True
        if _matches_any(s, FILTER_RULES["booking_off_topic_patterns"]):
            return True
        if _matches_any(s, FILTER_RULES["completion"]["off_topic_patterns"]):
            return True
        if not any(k in s for k in FILTER_RULES["completion"]["context_terms"]):
            return True
    q = query.lower()
    if _is_parking_query(query):
        is_weekly_noise = _matches_any(s, FILTER_RULES["parking"]["weekly_context_patterns"])
        if is_weekly_noise and not _matches_any(s, FILTER_RULES["parking"]["vehicle_context_patterns"]):
            return True
    if any(k in q for k in QUERY_TERMS["wifi"]):
        wifi_rules = (rules or {}).get("wifi", {})
        if _matches_any(s, FILTER_RULES["wifi"]["excluded_patterns"]):
            return True
        if _matches_any(s, wifi_rules.get("irrelevant_noise", [])):
            return True
        if not _matches_any(s, FILTER_RULES["wifi"]["context_patterns"]):
            return True
    if _is_access_query(query):
        access_rules = (rules or {}).get("access", {})
        is_access_criteria = _is_access_criteria_sentence(s)
        if _matches_any(s, FILTER_RULES["booking_off_topic_patterns"]):
            return True
        if _matches_any(s, FILTER_RULES["access"]["off_topic_patterns"]) and not is_access_criteria:
            return True
        if _matches_any(s, access_rules.get("off_topic_patterns", [])) and not is_access_criteria:
            return True
        if _matches_any(s, access_rules.get("irrelevant_noise", [])):
            return True
        if not _matches_any(s, FILTER_RULES["access"]["context_patterns"]) and not is_access_criteria:
            return True
    if _is_peer_review_query(query):
        peer_rules = FILTER_RULES.get("peer_review", {})
        if _matches_any(s, peer_rules.get("stale_patterns", [])):
            return True
        if not _matches_any(s, peer_rules.get("context_patterns", [])):
            return True
    return False


def is_clean_summary_line(
    line: str, query: str = "", source_name: str = "", rules: dict[str, Any] | None = None
) -> bool:
    s = line.strip()
    if not s or is_summary_noise_line(s, query=query, source_name=source_name, rules=rules):
        return False
    if s.startswith("[페이지") or s.startswith("[슬라이드") or re.match(r"^-\s*\d+\s*-?$", s):
        return False
    if re.fullmatch(r"\([^()]{2,25}\)", s):
        return False
    if re.match(r"^(?:답변\s*[:：]|[-*•]\s*답변\s*[:：])", s, flags=re.IGNORECASE):
        return False
    if len(s) < 8:
        return False
    if s.endswith(",") and len(s) < 35:
        return False
    return has_criteria_or_number(s, query=query)


def classify_topic(line: str, query: str = "", rules: dict[str, Any] | None = None) -> str:
    def matching_count(text: str, keywords: list[str]) -> int:
        normalized = text.lower()
        return sum(keyword.lower() in normalized for keyword in keywords)

    q = query.lower()
    text = line.lower()
    if _is_peer_review_query(query):
        course = _peer_review_course(query) or _peer_review_course(line)
        if course == "native":
            return "AI 네이티브 · 동료평가 기준"
        if course == "allinone":
            return "AI 올인원 · 동료평가 기준"
        return "동료평가 · 과정별 기준"
    scholarship_profile = TOPIC_FILTER_RULES.get("topic_relevance", {}).get("scholarship", {})
    if _matches_any(query.lower(), scholarship_profile.get("query_patterns", [])) and _matches_any(
        text, scholarship_profile.get("sentence_anchor_patterns", [])
    ):
        return "지급 금액 · 출석/동료학습 기준"
    is_parking_query = _is_parking_query(query)
    vehicle_parking = _matches_any(text, FILTER_RULES["parking"]["vehicle_context_patterns"])
    if is_parking_query and vehicle_parking:
        return "교육장 이용 · 주차 안내"

    is_wifi_query = any(k in q for k in QUERY_TERMS["wifi"])
    wifi_context = _matches_any(text, FILTER_RULES["wifi"]["context_patterns"])
    current_wifi_noise = (rules or {}).get("wifi", {}).get("irrelevant_noise", [])
    if (
        is_wifi_query
        and wifi_context
        and not _matches_any(text, FILTER_RULES["wifi"]["excluded_patterns"])
        and not _matches_any(text, current_wifi_noise)
    ):
        return "교육장 이용 · 와이파이 안내"

    if _is_access_criteria_sentence(text):
        return "교육장 이용 · 출입/이전 안내"

    if _is_access_query(query):
        current_access_noise = (rules or {}).get("access", {})
        if _matches_any(text, FILTER_RULES["booking_off_topic_patterns"]):
            return "기타 관련 기준"
        is_access_criteria = _is_access_criteria_sentence(text)
        if _matches_any(text, FILTER_RULES["access"]["off_topic_patterns"]) and not is_access_criteria:
            return "기타 관련 기준"
        if _matches_any(text, current_access_noise.get("off_topic_patterns", [])) and not is_access_criteria:
            return "기타 관련 기준"
        if _matches_any(text, current_access_noise.get("irrelevant_noise", [])):
            return "기타 관련 기준"
        if _matches_any(text, FILTER_RULES["access"]["context_patterns"]) or is_access_criteria:
            return "교육장 이용 · 출입/이전 안내"
        return "기타 관련 기준"
    if any(k in q for k in QUERY_TERMS["completion"]):
        if _matches_any(text, FILTER_RULES["booking_off_topic_patterns"]):
            return "기타 관련 기준"
        if _matches_any(text, FILTER_RULES["completion"]["off_topic_patterns"]):
            return "기타 관련 기준"
        if any(k in text for k in FILTER_RULES["completion"]["context_terms"]):
            return "수료 요건 · 출석/과제 기준"
        return "기타 관련 기준"

    weekly_only_query = _matches_any(
        q, FILTER_RULES["parking"]["weekly_context_patterns"]
    ) and not _matches_any(q, FILTER_RULES["parking"]["vehicle_context_patterns"])
    sentence_scores = [
        (matching_count(line, keywords), index, topic)
        for index, item in enumerate(TOPIC_KEYWORDS)
        for topic, keywords in [(item["topic"], item["keywords"])]
        if not (weekly_only_query and topic == "교육장 이용 · 주차 안내")
    ]
    best_sentence_score = max((score for score, _, _ in sentence_scores), default=0)
    if not best_sentence_score:
        return "기타 관련 기준"

    query_scores = [
        (matching_count(query, keywords), index, topic)
        for index, item in enumerate(TOPIC_KEYWORDS)
        for topic, keywords in [(item["topic"], item["keywords"])]
        if not (weekly_only_query and topic == "교육장 이용 · 주차 안내")
    ]
    query_score, query_index, query_topic = max(query_scores, default=(0, 0, ""))
    if query_score and matching_count(line, TOPIC_KEYWORDS[query_index]["keywords"]):
        return query_topic

    return max(sentence_scores, key=lambda item: (item[0], -item[1]))[2]


def format_line_with_rules(
    line: str,
    query: str,
    rules: dict[str, Any],
    rec: dict | None = None,
) -> tuple[str, bool, bool]:
    q = query.strip().lower()
    is_parking_q = _is_parking_query(query)
    is_wifi_q = any(k in q for k in QUERY_TERMS["wifi"])
    is_access_q = _is_access_query(query)

    parking_cfg = rules.get("parking", {})
    wifi_cfg = rules.get("wifi", {})
    access_cfg = rules.get("access", {})

    if is_parking_q and _matches_any(line, parking_cfg.get("irrelevant_noise", [])):
        return line, False, True
    if is_wifi_q and _matches_any(line, wifi_cfg.get("irrelevant_noise", [])):
        return line, False, True
    if (
        is_access_q
        and _matches_any(line, access_cfg.get("off_topic_patterns", []))
        and not _is_access_criteria_sentence(line)
    ):
        return line, False, True
    if is_access_q and _matches_any(line, access_cfg.get("irrelevant_noise", [])):
        return line, False, True

    should_strike = False
    strike_label = "과거/변경 기준"
    is_before_cutoff = _is_before_relocation_cutoff(line, rec, rules)

    if _is_past_event_line(line, rules):
        should_strike = True
        strike_label = "지난 일정"

    if not should_strike:
        if is_parking_q and parking_cfg.get("enabled", True):
            if _matches_any(line, parking_cfg.get("always_stale_patterns", [])):
                should_strike = True
            elif is_before_cutoff and _matches_any(line, parking_cfg.get("stale_patterns", [])):
                should_strike = True
        elif is_wifi_q and wifi_cfg.get("enabled", True):
            if _matches_any(line, wifi_cfg.get("always_stale_patterns", [])):
                should_strike = True
            elif is_before_cutoff and _matches_any(line, wifi_cfg.get("stale_patterns", [])):
                should_strike = True
        elif is_access_q and access_cfg.get("enabled", True):
            if is_before_cutoff and _matches_any(line, access_cfg.get("stale_patterns", [])):
                should_strike = True
        else:
            all_stale: list[str] = []
            if parking_cfg.get("enabled", True):
                all_stale.extend(parking_cfg.get("always_stale_patterns", []))
                if is_before_cutoff:
                    all_stale.extend(parking_cfg.get("stale_patterns", []))
            if wifi_cfg.get("enabled", True):
                all_stale.extend(wifi_cfg.get("always_stale_patterns", []))
                if is_before_cutoff:
                    all_stale.extend(wifi_cfg.get("stale_patterns", []))
            if access_cfg.get("enabled", True) and is_before_cutoff:
                all_stale.extend(access_cfg.get("stale_patterns", []))
            if all_stale and _matches_any(line, all_stale):
                should_strike = True

    if should_strike:
        struck = apply_strikethrough(line)
        return f"{struck} *({strike_label})*", True, False

    return line, False, False


def line_priority(
    line: str, terms: list[str], rec: dict, is_struck: bool, query: str = ""
) -> int:
    score = rec.get("recency_bonus", 0)
    if rec.get("is_cleaned_qa"):
        score += 35
    query_tokens = extract_keywords(query)
    normalized_line = re.sub(
        r"\s+", " ", re.sub(r"[^가-힣a-zA-Z0-9\s]", " ", line.lower())
    ).strip()
    query_phrases = [
        " ".join(query_tokens[index : index + 2]) for index in range(len(query_tokens) - 1)
    ]
    phrase_hits = sum(phrase in normalized_line for phrase in query_phrases)
    score += phrase_hits * 25
    if not is_struck:
        score += 12
    else:
        score -= 10
    if re.search(r"\d+\s*(?:시간|회|번|만\s*원|원|일|개월|시|분|층)", line):
        score += 5
    if any(
        k in line.lower()
        for k in [
            "이상",
            "미만",
            "기준",
            "미달",
            "제외",
            "예외",
            "환수",
            "필수",
            "비밀번호",
            "와이파이",
            "wifi",
            "암호",
            "제한",
        ]
    ):
        score += 3
    if any(t in line.lower() for t in terms):
        score += 2
    if "소모임" in query.lower() and re.search(
        r"12월|2만\s*원|만\s*원|올인원|입학연수과정|본과정", line
    ):
        score += 35
    if any(k in query.lower() for k in ["수료", "수료기준", "수료요건"]):
        if any(
            k in line
            for k in ["수료기준", "수료 기준", "수료 요건", "수료요건", "수료 가능", "이수"]
        ):
            score += 8
        if "장학금" in line:
            score -= 6
    if _is_completion_issuance_query(query) and "수료증" in line and _matches_any(
        line, [r"발급|수령|나오|수료\s*후|\d{4}년|\d{1,2}월|\d{1,2}일"]
    ):
        score += 200
    return score


def group_key_sentences(
    query: str,
    results: list[tuple[int, dict, list[str]]],
    base_keywords: list[str],
    search_terms: list[str],
    rules: dict[str, Any],
    context: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    grouped: dict[str, list[tuple[int, str]]] = {}
    seen_normalized: dict[str, set[str]] = {}

    q = query.strip().lower()
    core_terms = _extract_required_core_terms(query)
    has_direct_core_match = any(
        any(term in _record_searchable_text(rec) for term in core_terms)
        for _, rec, _ in results
    ) if core_terms else False

    resolved_track = resolve_track(query, context=context)
    comparison_q = _is_comparison_query(query)
    is_parking_q = _is_parking_query(query)
    is_wifi_q = any(k in q for k in QUERY_TERMS["wifi"])
    is_access_q = _is_access_query(query)
    is_completion_q = any(k in q for k in QUERY_TERMS["completion"])
    is_peer_review_q = _is_peer_review_query(query)
    requested_peer_course = _peer_review_course(query) or (
        resolved_track if resolved_track in ("native", "allinone") and not comparison_q else None
    )
    scholarship_profile = TOPIC_FILTER_RULES.get("topic_relevance", {}).get("scholarship", {})
    is_scholarship_q = _matches_any(query.lower(), scholarship_profile.get("query_patterns", []))

    parking_cfg = rules.get("parking", {})
    wifi_cfg = rules.get("wifi", {})
    access_cfg = rules.get("access", {})
    completion_cfg = rules.get("completion", {})
    peer_review_cfg = rules.get("peer_review", {})
    scholarship_cfg = rules.get("scholarship", {})

    def normalize_sentence(text: str) -> str:
        text = re.sub(r"\*\*|##|~~", "", text)
        text = re.sub(r"\[\s*(?:wifi|wi-fi)[^\]]*\]", "", text, flags=re.IGNORECASE)
        text = re.sub(
            r"\(?\s*20\d{2}[-./년]\s*\d{1,2}[-./월]\s*\d{1,2}일?\s*(?:기준)?\s*\)?", "", text
        )
        return (
            re.sub(r"\s+", " ", re.sub(r"[^가-힣a-zA-Z0-9\s]", " ", text)).strip().lower()
        )

    def is_duplicate_sentence(topic: str, normalized: str) -> bool:
        if not normalized:
            return True
        candidates = set(seen_normalized.get(topic, set()))
        if _matches_any(query.lower(), [r"멘토링|멘토|퍼실리테이터"]) or any(
            term in query.lower() for term in QUERY_TERMS["wifi"]
        ):
            candidates.update(
                existing for values in seen_normalized.values() for existing in values
            )
        for existing in candidates:
            if normalized == existing:
                return True
            if min(len(normalized), len(existing)) >= 36:
                similarity = SequenceMatcher(None, normalized, existing, autojunk=False).ratio()
                if similarity >= 0.86:
                    return True
                short, long = sorted((normalized, existing), key=len)
                if len(short) / len(long) >= 0.62 and short in long:
                    return True
        return False

    def add_entry(topic: str, priority: int, text: str) -> None:
        text = clean_display_text(text)
        normalized = normalize_sentence(text)
        if is_duplicate_sentence(topic, normalized):
            return
        topic_seen = seen_normalized.setdefault(topic, set())
        if normalized in topic_seen:
            return
        topic_seen.add(normalized)
        grouped.setdefault(topic, []).append((priority, text))

    if not has_direct_core_match:
        if is_parking_q and parking_cfg.get("enabled", True) and parking_cfg.get("current_notice"):
            add_entry(
                "교육장 이용 · 주차 안내",
                9999,
                re.sub(r"\*\*|##|~~", "", str(parking_cfg["current_notice"])).strip(),
            )
        if is_wifi_q and wifi_cfg.get("enabled", True) and wifi_cfg.get("current_notice"):
            add_entry(
                "교육장 이용 · 와이파이 안내",
                9998,
                re.sub(r"\*\*|##|~~", "", str(wifi_cfg["current_notice"])).strip(),
            )
        if is_access_q and access_cfg.get("enabled", True) and access_cfg.get("current_notice"):
            add_entry(
                "교육장 이용 · 출입/이전 안내",
                9997,
                re.sub(r"\*\*|##|~~", "", str(access_cfg["current_notice"])).strip(),
            )
        if is_completion_q and completion_cfg.get("enabled", True):
            if _is_completion_issuance_query(query) and completion_cfg.get("issuance_notice"):
                add_entry(
                    "수료 요건 · 출석/과제 기준",
                    9996,
                    re.sub(r"\*\*|##|~~", "", str(completion_cfg["issuance_notice"])).strip(),
                )
            elif completion_cfg.get("current_notice"):
                add_entry(
                    "수료 요건 · 출석/과제 기준",
                    9996,
                    re.sub(r"\*\*|##|~~", "", str(completion_cfg["current_notice"])).strip(),
                )
        if is_peer_review_q:
            if requested_peer_course in (None, "native") and peer_review_cfg.get("native_notice"):
                add_entry(
                    "AI 네이티브 · 동료평가 기준",
                    9999,
                    str(peer_review_cfg["native_notice"]).strip(),
                )
            if requested_peer_course in (None, "allinone") and peer_review_cfg.get("allinone_notice"):
                add_entry(
                    "AI 올인원 · 동료평가 기준",
                    9999,
                    str(peer_review_cfg["allinone_notice"]).strip(),
                )

    # A specific scholarship hit should not hide the shared attendance rule
    # or the applicable course's peer-review threshold. These are configured
    # summary facts, so include them even when the search found detailed rows.
    if is_scholarship_q and not is_peer_review_q:
        if scholarship_cfg.get("common_attendance_notice"):
            add_entry(
                "장학금 · 공통 출석 기준",
                10000,
                str(scholarship_cfg["common_attendance_notice"]).strip(),
            )
        if requested_peer_course in (None, "native") and peer_review_cfg.get("native_notice"):
            add_entry(
                "AI 네이티브 · 동료평가 기준",
                9999,
                str(peer_review_cfg["native_notice"]).strip(),
            )
        if requested_peer_course in (None, "allinone") and peer_review_cfg.get("allinone_notice"):
            add_entry(
                "AI 올인원 · 동료평가 기준",
                9999,
                str(peer_review_cfg["allinone_notice"]).strip(),
            )

    if is_peer_review_q:
        if requested_peer_course in (None, "native") and peer_review_cfg.get("native_notice"):
            add_entry(
                "AI 네이티브 · 동료평가 기준",
                9999,
                str(peer_review_cfg["native_notice"]).strip(),
            )
        if requested_peer_course in (None, "allinone") and peer_review_cfg.get("allinone_notice"):
            add_entry(
                "AI 올인원 · 동료평가 기준",
                9999,
                str(peer_review_cfg["allinone_notice"]).strip(),
            )

    if is_parking_q and parking_cfg.get("enabled", True) and parking_cfg.get("current_notice"):
        add_entry(
            "교육장 이용 · 주차 안내",
            9999,
            re.sub(r"\*\*|##|~~", "", str(parking_cfg["current_notice"])).strip(),
        )

    if is_peer_review_q:
        direct_context_terms = set(FILTER_RULES.get("peer_review", {}).get("context_terms", [])) or {
            "동료평가",
            "동료학습",
            "피어리뷰",
            "pass",
            "패스",
            "과제당",
            "미션당",
            "주고받기",
            "받기",
            "해주기",
        }
    elif is_access_q:
        direct_context_terms = set(FILTER_RULES["access"]["direct_context_terms"])
    elif is_completion_q:
        direct_context_terms = set(FILTER_RULES["completion"]["direct_context_terms"])
    elif is_parking_q:
        direct_context_terms = set(FILTER_RULES["parking"]["direct_context_terms"])
    elif is_wifi_q:
        direct_context_terms = set(FILTER_RULES["wifi"]["direct_context_terms"])
    elif "소모임" in q:
        direct_context_terms = set(search_terms) | {
            "소모임",
            "올인원",
            "네이티브",
            "12월",
            "일정",
            "기간",
            "운영",
            "지원",
            "신청",
            "모집",
            "입학연수",
            "본과정",
            "팀장",
            "제출",
        }
    elif any(term in kw for term in QUERY_TERMS["scholarship"] for kw in base_keywords):
        direct_context_terms = set(search_terms) | set(
            FILTER_RULES["scholarship"]["direct_context_terms"]
        )
    else:
        direct_context_terms = set(search_terms)

    prefer_latest_duplicate = rules.get("summary_policy", {}).get(
        "prefer_latest_dated_duplicate", True
    )
    sorted_results = sorted(
        results,
        key=lambda item: (item[1].get("doc_date", "") if prefer_latest_duplicate else "", item[0]),
        reverse=True,
    )

    for _, rec, _ in sorted_results:
        source_name = rec.get("source", "")
        rec_haystack = _record_searchable_text(rec)
        raw_lines = [ln.strip() for ln in rec.get("content", "").split("\n") if ln.strip()]
        for raw_ln in raw_lines:
            if re.match(r"^\s*#{1,6}\s+", raw_ln):
                continue
            cleaned_line = re.sub(r"\*\*|##|~~", "", raw_ln)
            cleaned_line = re.sub(r"\s*\([^()]*수정일[^()]*\)", "", cleaned_line)
            for piece in unpack_table_like_lines(cleaned_line):
                piece = re.sub(r"\*\*|##|~~", "", piece).strip()
                if not is_clean_summary_line(
                    piece, query=query, source_name=source_name, rules=rules
                ):
                    continue
                if not _topic_axis_is_relevant(query, piece):
                    continue

                piece_lower = piece.lower()
                if has_direct_core_match and core_terms:
                    if not any(term in piece_lower for term in core_terms) and not any(
                        term in rec_haystack for term in core_terms
                    ):
                        continue

                source_courses = _peer_review_courses(source_name)
                piece_courses = _peer_review_courses(piece)
                mentioned_courses = source_courses | piece_courses
                if requested_peer_course and mentioned_courses - {requested_peer_course}:
                    continue
                if (
                    not requested_peer_course
                    and len(piece_courses) > 1
                    and re.search(r"\d+\s*(?:회|번|일|시간|%|원)", piece)
                ):
                    continue
                if is_peer_review_q:
                    peer_rules = FILTER_RULES.get("peer_review", {})
                    if _matches_any(piece, peer_rules.get("stale_patterns", [])):
                        continue
                    if _matches_any(piece, peer_rules.get("scholarship_noise_patterns", [])):
                        continue
                    record_course = (
                        _record_track(rec)
                        if _record_track(rec) in ("native", "allinone")
                        else (_peer_review_course(source_name) or _peer_review_course(piece))
                    )
                    if (
                        requested_peer_course
                        and record_course
                        and record_course != requested_peer_course
                    ):
                        continue
                if direct_context_terms and not any(
                    term in piece_lower for term in direct_context_terms
                ):
                    continue

                if is_wifi_q and not _matches_any(
                    piece_lower, FILTER_RULES["wifi"]["context_patterns"]
                ):
                    continue
                if is_wifi_q and _matches_any(
                    piece_lower, FILTER_RULES["wifi"]["excluded_patterns"]
                ):
                    continue
                if is_wifi_q and _matches_any(
                    piece_lower, FILTER_RULES["wifi"]["irrelevant_patterns"]
                ):
                    continue

                formatted_piece, is_struck, should_skip = format_line_with_rules(
                    piece, query, rules, rec=rec
                )
                if should_skip or not formatted_piece:
                    continue

                if is_peer_review_q:
                    course = (
                        _record_track(rec)
                        if _record_track(rec) in ("native", "allinone")
                        else (
                            _peer_review_course(source_name)
                            or _peer_review_course(piece)
                            or requested_peer_course
                        )
                    )
                    if course == "native":
                        topic = "AI 네이티브 · 동료평가 기준"
                    elif course == "allinone":
                        topic = "AI 올인원 · 동료평가 기준"
                    else:
                        topic = "동료평가 · 일반 원칙"
                else:
                    if rec.get("is_cleaned_qa") and " · " in source_name:
                        topic = source_name.split(" · ", 1)[1].strip()
                    else:
                        topic = classify_topic(piece, query=query, rules=rules)
                    course = (
                        _record_track(rec)
                        if _record_track(rec) in ("native", "allinone")
                        else _peer_review_course(piece)
                    )
                    if course in ("native", "allinone") and topic != "교육장 이용 · 출입/이전 안내":
                        course_label = "AI 네이티브" if course == "native" else "AI 올인원"
                        if not topic.startswith(course_label):
                            topic = f"{course_label} · {topic}"

                prio = line_priority(piece, search_terms, rec, is_struck, query=query)
                add_entry(topic, prio, formatted_piece)

    raw_grouped = {
        topic: [text for _, text in sorted(entries, key=lambda pair: pair[0], reverse=True)]
        for topic, entries in grouped.items()
    }
    limited = enforce_summary_limits(raw_grouped, rules.get("summary_policy"))

    if _matches_any(query.lower(), [r"멘토링|멘토|퍼실리테이터"]):
        seen_mentoring_markers: set[str] = set()
        deduped_grouped: dict[str, list[str]] = {}
        for topic, items in limited.items():
            kept: list[str] = []
            for item in items:
                norm_item = re.sub(r"[^가-힣a-zA-Z0-9]", "", item).lower()
                hit_markers = [
                    m
                    for m in ("멘토링lms", "초기id", "초기pw", "퍼실리테이터휴무일")
                    if m in norm_item
                ]
                if any(m in seen_mentoring_markers for m in hit_markers):
                    continue
                seen_mentoring_markers.update(hit_markers)
                kept.append(item)
            if kept:
                deduped_grouped[topic] = kept
        return deduped_grouped

    return limited


def answer_query(
    query: str,
    records: list[dict[str, Any]] | None = None,
    rules: dict[str, Any] | None = None,
    data_dir: Path = DATA_DIR,
    refresh_token: float = 0.0,
    prioritize_latest: bool = True,
    top_k: int = 8,
    allow_fallback: bool = True,
    context: dict[str, str] | None = None,
) -> QueryAnswer:
    active_rules = rules if rules is not None else load_current_rules(RULES_FILE)
    if records is not None:
        active_records = records
    else:
        cleaned_records = load_cleaned_qa_records()
        active_records = (
            cleaned_records
            if cleaned_records
            else load_knowledge_chunks(data_dir, refresh_token, tier="primary")
        )
    resolved_track = resolve_track(query, context=context)
    fallback_used = False

    base_keywords = extract_keywords(query)
    search_terms = expand_keywords_with_synonyms(base_keywords)

    results = search_chunks(
        query,
        active_records,
        prioritize_latest=prioritize_latest,
        top_k=top_k,
        context=context,
    )

    if not results and allow_fallback and data_dir.exists():
        fallback_records = load_knowledge_chunks(data_dir, refresh_token, tier="fallback")
        if fallback_records:
            results = search_chunks(
                query,
                fallback_records,
                prioritize_latest=prioritize_latest,
                top_k=top_k,
                context=context,
            )
            fallback_used = bool(results)

    grouped = group_key_sentences(
        query,
        results,
        base_keywords=base_keywords,
        search_terms=search_terms,
        rules=active_rules,
        context=context,
    )

    # A cleaned-QA row can score on a generic word (for example, "비밀번호")
    # and then have every line removed by the topic filters. In that case the
    # knowledge-base fallback is still needed; a non-empty raw result list does
    # not mean we found a usable answer.
    if not grouped and records is None and allow_fallback and data_dir.exists():
        fallback_records = load_knowledge_chunks(data_dir, refresh_token, tier="fallback")
        if fallback_records:
            fallback_results = search_chunks(
                query,
                fallback_records,
                prioritize_latest=prioritize_latest,
                top_k=top_k,
                context=context,
            )
            fallback_grouped = group_key_sentences(
                query,
                fallback_results,
                base_keywords=base_keywords,
                search_terms=search_terms,
                rules=active_rules,
                context=context,
            )
            if fallback_grouped:
                results = fallback_results
                grouped = fallback_grouped
                fallback_used = True

    if (
        _is_completion_issuance_query(query)
        and active_rules.get("completion", {}).get("enabled", True)
    ):
        issuance_notice = active_rules.get("completion", {}).get("issuance_notice")
        if issuance_notice:
            notice = re.sub(r"\*\*|##|~~", "", str(issuance_notice)).strip()
            notice_topic = next(
                (topic for topic in grouped if "수료" in topic),
                "수료 요건 · 출석/과제 기준",
            )
            entries = grouped.setdefault(notice_topic, [])
            if notice not in entries:
                entries.insert(0, notice)

    grouped = enforce_summary_limits(grouped, active_rules.get("summary_policy"))

    return QueryAnswer(
        query=query,
        results=results,
        grouped=grouped,
        resolved_track=resolved_track,
        not_found=not bool(grouped),
        fallback_used=fallback_used,
    )
