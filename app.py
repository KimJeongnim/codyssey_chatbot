from datetime import datetime
import inspect
import json
import os
from pathlib import Path
import re
from typing import Any

import streamlit as st

st.set_page_config(page_title="코디세이 자료 검색 챗봇", layout="wide")

APP_PATHS = {
    "data_dir": Path("data"),
    "templates_dir": Path("templates"),
    "operations_guide_filename": "operations_guide.md",
}
DATA_DIR = APP_PATHS["data_dir"]
TEMPLATES_DIR = APP_PATHS["templates_dir"]
RULES_FILE = DATA_DIR / "current_rules.json"
TOPIC_FILTER_RULES_FILE = DATA_DIR / "topic_and_filter_rules.json"

from core.rules import (
    DEAD_LINK_URL_PATTERN,
    DEAD_LINK_CONTEXT_PATTERN,
    FALLBACK_FAQ_ITEMS,
    FALLBACK_RULES,
    FAQ_TOPIC_RULES,
    FILE_DOWNLOAD_URL_PATTERN,
    FILE_EMBED_CONTEXT_PATTERN,
    INACTIVE_HINT_PATTERN,
    OPERATIONS_GUIDE_FILE,
    URL_PATTERN,
    BROKEN_LINK_CONTEXT_PATTERN,
    get_document_effective_date,
    is_app_config_file,
    load_current_rules,
    parse_date_from_text,
    save_current_rules,
)
from core.loaders import (
    _cached_document_text,
    _iter_document_files,
    load_knowledge_chunks,
)
from core.search import answer_query

TRACK_OPTIONS = ["전체", "공통", "네이티브", "올인원"]


def _get_admin_passcode() -> str:
    try:
        secret_pw = st.secrets.get("ADMIN_RULES_PASSWORD", "")
        if secret_pw:
            return str(secret_pw)
    except Exception:
        pass
    env_pw = os.environ.get("ADMIN_RULES_PASSWORD", "")
    if env_pw:
        return env_pw
    return "codesey-admin"


def _clean_question_snippet(raw_line: str) -> str:
    s = URL_PATTERN.sub("", raw_line)
    s = re.sub(r"^\[\d{4}-\d{2}-\d{2}[^\]]*\]\s*[a-zA-Z0-9_.-]*\s*", "", s)
    s = re.sub(r"^(?:문의사항\s*\d*\s*번\s*[-:]?\s*|질문\s*[:：]\s*|\d+\s*번\s*[-:]?\s*)", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -·:|")
    if len(s) > 54:
        return s[:54].rstrip() + "…"
    return s


@st.cache_data
def extract_top_qa_faqs(data_dir: Path, refresh_token: float = 0.0, limit: int = 6) -> list[dict[str, str]]:
    _ = refresh_token
    if not data_dir.exists():
        return FALLBACK_FAQ_ITEMS[:limit]

    topic_counts: dict[str, int] = {t: 0 for t, _, _ in FAQ_TOPIC_RULES}
    topic_samples: dict[str, list[str]] = {t: [] for t, _, _ in FAQ_TOPIC_RULES}

    for file_path in _iter_document_files(data_dir, "primary"):
        is_qa_doc = "qa" in file_path.name.lower() or "문의" in file_path.name.lower()
        raw_text = _cached_document_text(file_path, refresh_token)
        if not raw_text.strip():
            continue

        for raw_line in raw_text.splitlines():
            line = raw_line.strip()
            if len(line) < 6:
                continue

            looks_like_q = (
                is_qa_doc
                or "?" in line
                or "문의사항" in line
                or line.startswith("질문:")
                or bool(re.search(r"(어떻게|궁금|알려주세요|가능한가요|언제인가요|되나요)", line))
            )
            if not looks_like_q:
                continue

            lower_line = line.lower()
            for topic_key, default_q, keywords in FAQ_TOPIC_RULES:
                if any(kw.lower() in lower_line for kw in keywords):
                    topic_counts[topic_key] += 1
                    cleaned = _clean_question_snippet(line)
                    if len(cleaned) >= 8 and cleaned not in topic_samples[topic_key]:
                        topic_samples[topic_key].append(cleaned)

    ranked_topics = sorted(
        FAQ_TOPIC_RULES,
        key=lambda item: topic_counts.get(item[0], 0),
        reverse=True,
    )

    faqs: list[dict[str, str]] = []
    for topic_key, default_q, _ in ranked_topics:
        cnt = topic_counts.get(topic_key, 0)
        if cnt > 0:
            sample_q = topic_samples[topic_key][0] if topic_samples[topic_key] else default_q
            faqs.append({
                "topic": topic_key,
                "question": f"{sample_q} ({cnt}건)",
                "query": topic_key,
            })
        if len(faqs) >= limit:
            break

    if not faqs:
        return FALLBACK_FAQ_ITEMS[:limit]

    for fb in FALLBACK_FAQ_ITEMS:
        if len(faqs) >= limit:
            break
        if all(existing["query"] != fb["query"] for existing in faqs):
            faqs.append(fb)

    return faqs[:limit]


def _clean_url(raw_url: str) -> str:
    return raw_url.rstrip(".,);]}>\"'~`")


def _is_valid_http_url(url: str) -> bool:
    u = url.strip().strip("{}[]<>\"'`").rstrip(".,);]}>\"'~`")
    if "attachments" in u.lower() and "{" in url:
        return False
    if not u.lower().startswith(("http://", "https://")):
        return False
    if any(ch in u for ch in ["{", "}", "<", ">", "\"", "'", " ", "\n", "\r", "\t"]):
        return False
    if re.search(r"[가-힣()\[\]]", u):
        return False

    m = re.match(r"^https?://([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?:/[^\s]*)?$", u)
    if not m:
        return False

    host = m.group(1)
    if "." not in host or host.startswith(".") or host.endswith("."):
        return False
    return True


def _is_expired_or_invalid_link(url: str, context_block: str, doc_date_str: str) -> bool:
    _ = doc_date_str
    combined = f"{context_block} {url}".strip()
    if DEAD_LINK_CONTEXT_PATTERN.search(combined) or BROKEN_LINK_CONTEXT_PATTERN.search(combined):
        return True
    if DEAD_LINK_URL_PATTERN.search(url):
        return True
    if FILE_DOWNLOAD_URL_PATTERN.search(url):
        return True
    if FILE_EMBED_CONTEXT_PATTERN.search(combined):
        return True

    has_event_or_survey_cue = bool(
        re.search(
            r"(설문|만족도|조사|신청|예약|접수|모집|특강|행사|설명회|웨비나|초대|간담회|네트워킹|참석)",
            combined,
            flags=re.IGNORECASE,
        )
    )
    if has_event_or_survey_cue:
        ctx_dt = parse_date_from_text(context_block)
        if ctx_dt is not None and ctx_dt.date() < datetime.now().date():
            return True

    return False


def _classify_link_category(context_text: str, url: str) -> str:
    combined = f"{context_text} {url}".lower()
    if any(k in combined for k in ["멘토링", "멘토", "상담", "1:1", "예약"]):
        return "멘토링 신청 링크"
    if any(k in combined for k in ["만족도", "설문", "survey", "forms", "피드백", "평가"]):
        return "만족도조사 링크"
    if any(k in combined for k in ["행사", "특강", "세미나", "설명회", "참석", "웨비나", "이벤트", "event", "meet", "zoom", "간담회", "네트워킹"]):
        return "행사 참석 링크"
    return "기타 안내 링크"


def _make_link_title(context_text: str, category: str, idx: int) -> str:
    cleaned = URL_PATTERN.sub("", context_text)
    cleaned = re.sub(r"^\[[^\]]+\]\s*", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -·:|")
    if len(cleaned) >= 6:
        return cleaned[:38] + ("…" if len(cleaned) > 38 else "")
    return f"{category} #{idx}"


@st.cache_data
def extract_action_links(data_dir: Path, refresh_token: float = 0.0) -> list[dict[str, Any]]:
    _ = refresh_token
    if not data_dir.exists():
        return []

    raw_items: list[dict[str, Any]] = []

    for file_path in _iter_document_files(data_dir, "primary"):
        raw_text = _cached_document_text(file_path, refresh_token)
        if not raw_text.strip():
            continue

        eff_dt, _ = get_document_effective_date(file_path, raw_text)
        doc_date_str = eff_dt.strftime("%Y-%m-%d")
        lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        short_source = file_path.name

        for idx, line in enumerate(lines):
            urls = [_clean_url(u) for u in URL_PATTERN.findall(line)]
            if not urls:
                continue

            start_i = max(0, idx - 6)
            end_i = min(len(lines), idx + 7)
            context_block = " ".join(lines[start_i:end_i]).strip()
            is_inactive = bool(INACTIVE_HINT_PATTERN.search(context_block))

            for u in urls:
                if not _is_valid_http_url(u):
                    continue
                if _is_expired_or_invalid_link(u, context_block, doc_date_str):
                    continue
                category = _classify_link_category(context_block, u)
                title = _make_link_title(line if "http" in line else context_block, category, len(raw_items) + 1)
                raw_items.append({
                    "url": u,
                    "title": title,
                    "category": category,
                    "source": short_source,
                    "doc_date": doc_date_str,
                    "is_inactive": is_inactive,
                    "context": context_block,
                })

    aggregated: dict[str, dict[str, Any]] = {}
    for item in raw_items:
        u = item["url"]
        if u not in aggregated:
            aggregated[u] = {
                **item,
                "count": 1,
            }
        else:
            existing = aggregated[u]
            existing["count"] += 1
            if item["doc_date"] >= existing["doc_date"]:
                existing["doc_date"] = item["doc_date"]
                existing["source"] = item["source"]
                existing["title"] = item["title"]
                existing["category"] = item["category"]
                existing["is_inactive"] = item["is_inactive"]

    result = list(aggregated.values())
    result.sort(key=lambda x: (not x["is_inactive"], x["doc_date"], x["count"]), reverse=True)
    return result


def filter_relevant_links(query: str, links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not links:
        return []

    q = query.strip().lower()
    selected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add_link(item: dict[str, Any]) -> None:
        if item["url"] not in seen_urls:
            seen_urls.add(item["url"])
            selected.append(item)

    if q:
        for lnk in links:
            if (
                q in lnk["title"].lower()
                or q in lnk["category"].lower()
                or q in lnk["context"].lower()
                or q in lnk["url"].lower()
            ):
                _add_link(lnk)
            if len(selected) >= 6:
                break

    for target_cat in ["멘토링 신청 링크", "만족도조사 링크", "행사 참석 링크"]:
        cat_items = [lnk for lnk in links if lnk["category"] == target_cat]
        for item in cat_items[:2]:
            if len(selected) < 9:
                _add_link(item)

    for lnk in links:
        if len(selected) >= 9:
            break
        _add_link(lnk)

    return selected[:9]


def render_quick_links_panel(links: list[dict[str, Any]], key_prefix: str) -> None:
    if not links:
        st.caption("문서나 공지·Q&A에서 추출된 링크가 아직 없습니다.")
        return

    for idx, lnk in enumerate(links, start=1):
        status_badge = "⚠️ 마감/비활성 가능성" if lnk.get("is_inactive") else "✅ 활성 확인 가능"
        st.markdown(f"**{lnk['category']}** · `{status_badge}`")
        st.caption(f"{lnk['title']} ({lnk['source']} · {lnk['doc_date']} · {lnk['count']}회)")
        st.link_button(
            label=f"🔗 바로 열기 ({idx})",
            url=lnk["url"],
            use_container_width=True,
            key=f"{key_prefix}_{idx}_{abs(hash(lnk['url'])) % 100000}",
        )
        if idx < len(links):
            st.markdown("---")


def find_matching_templates(query: str, templates_dir: Path) -> list[Path]:
    if not templates_dir.exists():
        return []

    all_files = sorted([f for f in templates_dir.rglob("*") if f.is_file()])
    if not all_files:
        return []

    form_triggers = ["양식", "신청서", "서식", "템플릿", "양식지", "제출용", "한글"]
    words = [w.lower() for w in re.findall(r"[가-힣a-zA-Z0-9_]+", query) if w not in form_triggers]

    matched: list[Path] = []
    for file_path in all_files:
        stem_lower = file_path.stem.lower()
        if any(w in stem_lower for w in words):
            matched.append(file_path)

    if matched:
        return matched

    if any(t in query for t in form_triggers):
        return all_files

    return []


def _filter_records_by_track(records: list[dict[str, Any]], selected_track: str) -> list[dict[str, Any]]:
    if selected_track == "전체":
        return records
    if selected_track == "공통":
        return [r for r in records if r.get("track") in (None, "common", "공통")]
    target = "native" if selected_track == "네이티브" else "allinone"
    return [r for r in records if r.get("track") in (target, "common", "공통", None)]


def _call_answer_query(
    question: str,
    *,
    records: list[dict[str, Any]],
    rules: dict[str, Any],
    data_dir: Path,
    refresh_token: float,
    prioritize_latest: bool,
    top_k: int,
    allow_fallback: bool,
    context: dict[str, str],
):
    kwargs: dict[str, Any] = {
        "records": records,
        "rules": rules,
        "data_dir": data_dir,
        "refresh_token": refresh_token,
        "prioritize_latest": prioritize_latest,
        "top_k": top_k,
        "allow_fallback": allow_fallback,
    }
    try:
        sig = inspect.signature(answer_query)
        params = sig.parameters
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()) or "context" in params:
            kwargs["context"] = context
    except (TypeError, ValueError):
        pass
    return answer_query(question, **kwargs)


def _select_query(kw: str) -> None:
    st.session_state["active_query"] = kw


def _clear_query() -> None:
    st.session_state["active_query"] = ""


if "refresh_token" not in st.session_state:
    st.session_state.refresh_token = 0.0
if "active_query" not in st.session_state:
    st.session_state.active_query = ""
if "selected_track" not in st.session_state:
    st.session_state.selected_track = "전체"
if "rules_admin_unlocked" not in st.session_state:
    st.session_state.rules_admin_unlocked = False

rules = load_current_rules(RULES_FILE)

st.title("코디세이 공지·첨부자료 기준 검색 챗봇")
st.caption("공통·네이티브·올인원 트랙 및 최신 날짜 자료를 우선 반영하고, 외부 설정(`data/current_rules.json`) 기준과 접이식 사이드바(1. 주요 링크 · 2. 주요 양식 · 3. 참고 자료)를 제공합니다.")

records = load_knowledge_chunks(DATA_DIR, st.session_state.refresh_token, tier="primary")
all_links = extract_action_links(DATA_DIR, st.session_state.refresh_token)
extracted_faqs = extract_top_qa_faqs(DATA_DIR, st.session_state.refresh_token, limit=6)

track_col, input_col, clear_col = st.columns([1.4, 4.6, 1], vertical_alignment="bottom")
with track_col:
    selected_track = st.selectbox(
        "트랙 선택",
        options=TRACK_OPTIONS,
        index=TRACK_OPTIONS.index(st.session_state.selected_track),
        key="track_selector",
    )
    st.session_state.selected_track = selected_track
with input_col:
    query = st.text_input(
        "궁금한 기준이나 항목을 입력하세요",
        value=st.session_state.active_query,
        placeholder="예: 와이파이 비밀번호, 출입시간, 주차, 멘토링 신청, 만족도조사, 행사",
    )
with clear_col:
    st.button(
        "초기화",
        key="clear_query_btn",
        use_container_width=True,
        on_click=_clear_query,
        disabled=not bool(st.session_state.active_query),
    )

st.session_state.active_query = query

test_keywords = ["장학금", "수료기준", "출입시간", "주차", "와이파이 비밀번호"]
st.caption("빠른 테스트 키워드:")
btn_cols = st.columns(len(test_keywords))
for idx, kw in enumerate(test_keywords):
    btn_cols[idx].button(
        kw,
        key=f"test_kw_{idx}",
        use_container_width=True,
        on_click=_select_query,
        args=(kw,),
    )

with st.expander("💡 Q&A 기반 자주 묻는 질문 (FAQ)", expanded=False):
    st.caption("Q&A·문의사항 문서에서 자주 등장하는 주제를 추렸습니다. 누르면 해당 기준 검색이 바로 실행됩니다.")
    faq_cols = st.columns(2)
    for idx, faq in enumerate(extracted_faqs):
        with faq_cols[idx % 2]:
            st.button(
                f"Q. {faq['question']}",
                key=f"qa_faq_btn_{idx}",
                use_container_width=True,
                on_click=_select_query,
                args=(faq["query"],),
            )

relevant_links = filter_relevant_links(query, all_links) if query.strip() else all_links[:9]

file_meta: dict[str, str] = {}
for r in records:
    if r["source"] not in file_meta:
        file_meta[r["source"]] = r.get("doc_date_label", "")
unique_files = list(file_meta.keys())
supported_exts = {".md", ".txt", ".json", ".pdf", ".docx", ".ppt", ".pptx"}
all_available_files = sorted({
    str(path.relative_to(DATA_DIR))
    for path in DATA_DIR.rglob("*")
    if path.is_file() and not is_app_config_file(path) and path.suffix.lower() in supported_exts
}) if DATA_DIR.exists() else []

with st.sidebar:
    with st.expander("1. 주요 링크", expanded=False):
        render_quick_links_panel(relevant_links, key_prefix="sidebar_link")

    with st.expander("2. 주요 양식", expanded=False):
        if TEMPLATES_DIR.exists():
            template_files = sorted([f for f in TEMPLATES_DIR.rglob("*") if f.is_file()])
            if template_files:
                for tf in template_files:
                    st.download_button(
                        label=f"📥 {tf.name}",
                        data=tf.read_bytes(),
                        file_name=tf.name,
                        key=f"sidebar_{tf.as_posix()}",
                        use_container_width=True,
                    )
            else:
                st.caption("`templates` 폴더가 비어 있습니다.")
        else:
            st.caption("`templates` 폴더를 만들면 양식을 내려받을 수 있습니다.")

    with st.expander("3. 참고 자료", expanded=False):
        prioritize_latest = st.checkbox("최신 날짜 자료 우선 반영", value=True)
        selected_files = st.multiselect(
            "검색 대상 파일 선택 (기본: 전체)",
            options=all_available_files,
            default=unique_files,
        )

        if records:
            st.success(f"총 {len(unique_files)}개 파일 / {len(records)}개 구간 로드됨")
            for fname in unique_files:
                st.caption(f"• `{fname}` — *{file_meta[fname]}*")
        else:
            st.warning("`data` 폴더에서 읽을 수 있는 문서를 찾지 못했습니다.")

        if st.button("자료 다시 불러오기", use_container_width=True):
            st.cache_data.clear()
            st.session_state.refresh_token = datetime.now().timestamp()
            st.rerun()

        st.markdown("---")
        st.caption(f"외부 기준 파일 (`{RULES_FILE}`) · 수정 권한 잠금")

        if not st.session_state.rules_admin_unlocked:
            st.info("기준 JSON 편집과 저장은 관리자 인증 후에만 가능합니다.")
            pw_input = st.text_input("관리자 암호", type="password", key="rules_admin_pw_input")
            if st.button("관리자 편집 잠금 해제", use_container_width=True):
                if pw_input == _get_admin_passcode():
                    st.session_state.rules_admin_unlocked = True
                    st.success("관리자 편집 모드가 열렸습니다.")
                    st.rerun()
                else:
                    st.error("관리자 암호가 일치하지 않습니다.")
        else:
            if st.button("편집 잠금", use_container_width=True):
                st.session_state.rules_admin_unlocked = False
                st.rerun()

            if st.button("초기 기준 파일 생성", use_container_width=True):
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                save_current_rules(FALLBACK_RULES, RULES_FILE)
                guide_file = OPERATIONS_GUIDE_FILE
                guide_file.parent.mkdir(parents=True, exist_ok=True)
                guide_text = """
# 운영 기준 안내

## 와이파이 안내
- 현재 기준은 data/current_rules.json에서 관리합니다. 층수가 늘어나면 해당 파일과 공지 문서를 함께 갱신합니다.

## 수료기준 안내
- 과정별 출석·과제·수료증 기준을 문서에 적어 두면 검색 결과와 근거 원문에 함께 반영됩니다.
""".strip()
                guide_file.write_text(guide_text, encoding="utf-8")
                st.cache_data.clear()
                st.session_state.refresh_token = datetime.now().timestamp()
                st.success(f"`{RULES_FILE}`과 `{guide_file}`를 생성했습니다.")
                st.rerun()

            editable_json = st.text_area(
                "기준 JSON 편집",
                value=json.dumps(rules, ensure_ascii=False, indent=2),
                height=220,
            )
            if st.button("기준 저장하기", use_container_width=True):
                try:
                    parsed = json.loads(editable_json)
                    if not isinstance(parsed, dict):
                        st.error("최상위 구조는 JSON 객체({})여야 합니다.")
                    else:
                        save_current_rules(parsed, RULES_FILE)
                        st.cache_data.clear()
                        st.session_state.refresh_token = datetime.now().timestamp()
                        st.success("`data/current_rules.json`에 저장되었습니다.")
                        st.rerun()
                except Exception as exc:
                    st.error(f"JSON 형식 오류: {exc}")

selected_all_primary = set(selected_files) == set(unique_files)
if selected_all_primary:
    active_records = records
else:
    active_records = [r for r in records if r["source"] in selected_files]
    selected_fallback_files = set(selected_files) - set(unique_files)
    if selected_fallback_files:
        selected_fallback_records = load_knowledge_chunks(
            DATA_DIR, st.session_state.refresh_token, tier="fallback"
        )
        active_records.extend(
            r for r in selected_fallback_records if r["source"] in selected_fallback_files
        )

track_filtered_records = _filter_records_by_track(active_records, selected_track)

if query:
    matched_templates = find_matching_templates(query, TEMPLATES_DIR)
    if matched_templates:
        st.subheader("관련 양식 다운로드")
        for tf in matched_templates:
            st.download_button(
                label=f"📥 {tf.name} 다운로드",
                data=tf.read_bytes(),
                file_name=tf.name,
                key=f"main_{tf.as_posix()}",
            )

    query_context = {
        "track": "" if selected_track == "전체" else selected_track,
        "channel_name": "",
        "category_name": "",
        "author_display_name": "",
    }
    answer = _call_answer_query(
        query,
        records=track_filtered_records,
        rules=rules,
        data_dir=DATA_DIR,
        refresh_token=st.session_state.refresh_token,
        prioritize_latest=prioritize_latest,
        top_k=8,
        allow_fallback=selected_all_primary,
        context=query_context,
    )
    results = answer.results
    grouped = answer.grouped
    st.subheader("핵심 기준 요약")
    if selected_track != "전체":
        st.caption(f"적용 트랙 필터: **{selected_track}** (공통 규정 포함)")
    if not results and not grouped:
        st.info("입력한 내용과 일치하는 기준을 자료에서 찾지 못했습니다. 다른 키워드로 검색해 보시거나 운영진에게 문의해 주세요.")
    else:
        if grouped:
            for topic, items in grouped.items():
                with st.container(border=True):
                    st.markdown(f"**📌 {topic}**")
                    st.markdown("\n".join(f"- {item}" for item in items))
        else:
            st.caption("소주제로 자동 분류할 항목이 없어 '근거 구간 원문 보기'를 확인하시거나 운영진에게 문의해 주세요.")

        if results:
            st.divider()
            with st.expander(f"근거 구간 원문 보기 ({len(results)}건)", expanded=False):
                for rank, (score, rec, matched_kws) in enumerate(results, start=1):
                    tier_label = " · 2차 폴백 자료" if rec.get("tier") == "fallback" else ""
                    track_label = f" · 트랙: `{rec.get('track')}`" if rec.get("track") else ""
                    st.markdown(
                        f"**{rank}. `{rec['source']}`** ({rec.get('doc_date_label', '')}){track_label}{tier_label} · 관련어: `{', '.join(matched_kws)}` · 점수: {score}"
                    )
                    st.text(rec["content"])
                    st.markdown("---")
else:
    st.info("검색어를 입력하거나 빠른 테스트 키워드·Q&A 기반 FAQ를 누르면 핵심 기준 요약이 표시됩니다.")