import json
from pathlib import Path
import discord

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
FORMS_JSON_PATH = BASE_DIR / "forms.json"

FORM_REQUEST_KEYWORDS = (
    "양식",
    "서식",
    "다운로드",
    "받기",
    "파일",
    "양식지",
    "안내문",
)

DIRECT_FORM_NOUNS = (
    "서식",
    "신청서",
    "일지",
    "지원서",
    "기획안",
    "확인서",
    "안내문",
)

FORM_LIST_KEYWORDS = (
    "양식 목록",
    "서식 목록",
    "양식 리스트",
    "서류 목록",
    "전체 양식",
    "양식 뭐",
    "양식 뭐가",
    "무슨 양식",
    "어떤 양식",
    "양식 종류",
)

_CACHED_FORM_SPECS: list[dict] = []
_LAST_BAD_JSON_SIGNATURE: tuple[str, int | None, int | None] | None = None


def _normalize_specs(data: object) -> list[dict]:
    """파싱된 JSON 데이터를 안전한 양식 스펙 리스트로 정규화합니다."""
    if not isinstance(data, list):
        return []
    specs: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        filename = str(item.get("filename", "")).strip()
        if not filename:
            continue
        guide = str(item.get("guide") or f"{filename} 양식입니다.").strip()
        raw_keywords = item.get("keywords")
        if isinstance(raw_keywords, str):
            keywords = (raw_keywords.strip(),) if raw_keywords.strip() else ()
        elif isinstance(raw_keywords, list):
            keywords = tuple(str(k).strip() for k in raw_keywords if str(k).strip())
        else:
            keywords = ()
        specs.append({
            "filename": filename,
            "guide": guide,
            "keywords": keywords,
        })
    return specs


def load_form_specs() -> list[dict]:
    """forms.json에서 양식 목록을 읽어옵니다. 문법 오류 시 직전 정상 목록을 유지합니다."""
    global _CACHED_FORM_SPECS, _LAST_BAD_JSON_SIGNATURE

    if not FORMS_JSON_PATH.exists():
        return list(_CACHED_FORM_SPECS)

    try:
        raw_text = FORMS_JSON_PATH.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        lineno = getattr(exc, "lineno", None)
        colno = getattr(exc, "colno", None)
        sig = (type(exc).__name__, lineno, colno)
        if sig != _LAST_BAD_JSON_SIGNATURE:
            _LAST_BAD_JSON_SIGNATURE = sig
            loc = f" (줄 {lineno}, 칸 {colno})" if lineno is not None else ""
            print(f"[WARN] forms.json 읽기 실패{loc}: {exc} — 직전 정상 목록을 유지합니다.")
        return list(_CACHED_FORM_SPECS)

    _LAST_BAD_JSON_SIGNATURE = None
    specs = _normalize_specs(data)
    _CACHED_FORM_SPECS = specs
    return list(specs)


def is_form_list_request(query: str) -> bool:
    """전체 양식 목록을 묻는 요청인지 판별합니다."""
    text = (query or "").strip()
    if not text:
        return False
    normalized = " ".join(text.lower().split())
    return any(kw.lower() in normalized for kw in FORM_LIST_KEYWORDS)


def format_form_list() -> str:
    """등록된 양식 목록과 요청 예시 문구를 반환합니다."""
    specs = load_form_specs()
    if not specs:
        return "현재 등록된 양식 목록이 없습니다. `forms.json` 파일과 문법을 확인해 주세요."
    lines = [
        f"**제공 가능한 양식 목록 (총 {len(specs)}종)**",
        "원하는 양식 이름을 넣어 `!ask [양식명] 양식 줘`로 요청해 주세요.\n",
    ]
    for idx, spec in enumerate(specs, start=1):
        lines.append(f"{idx}. {spec['filename']}")
    lines.append("\n예시: `!ask 사물함 이용 신청서 양식 줘`")
    return "\n".join(lines)


def resolve_template_path(filename: str) -> Path | None:
    """정확한 파일명 또는 .hwp / .hwpx 확장자를 붙여 실제 존재하는 경로를 찾습니다."""
    raw = (filename or "").strip()
    if not raw or not TEMPLATES_DIR.exists():
        return None

    candidates = [
        TEMPLATES_DIR / raw,
        TEMPLATES_DIR / f"{raw}.hwp",
        TEMPLATES_DIR / f"{raw}.hwpx",
    ]
    for path in candidates:
        if path.is_file():
            return path

    target_stem = Path(raw).stem
    for path in TEMPLATES_DIR.iterdir():
        if path.is_file() and path.stem == target_stem:
            return path

    return None


def detect_form_template(query: str) -> dict | None:
    """질문에서 양식 요청 여부를 판별하고, 일치하는 양식 스펙을 반환합니다."""
    text = (query or "").strip()
    if not text:
        return None

    text_lower = text.lower()
    has_request_intent = any(k.lower() in text_lower for k in FORM_REQUEST_KEYWORDS) or any(
        n.lower() in text_lower for n in DIRECT_FORM_NOUNS
    )
    if not has_request_intent:
        return None

    specs = load_form_specs()
    scored_matches: list[tuple[int, int, dict]] = []
    for idx, spec in enumerate(specs):
        matched_lengths = [
            len(kw) for kw in spec["keywords"] if kw.lower() in text_lower
        ]
        if matched_lengths:
            best_score = max(matched_lengths) * 10 + len(matched_lengths)
            scored_matches.append((best_score, -idx, spec))

    if not scored_matches:
        return None

    scored_matches.sort(reverse=True)
    return scored_matches[0][2]


async def send_hwp_template(
    message: discord.Message,
    spec: dict,
    extra_note: str | None = None,
) -> bool:
    """판별된 양식 스펙(spec)의 파일을 templates 폴더에서 찾아 디스코드로 전송합니다."""
    file_path = resolve_template_path(spec["filename"])
    if file_path is None:
        await message.reply(
            f"`{spec['filename']}` 양식 파일을 `templates` 폴더에서 찾지 못했습니다. 파일명과 경로를 확인해 주세요.",
            mention_author=False,
        )
        return False

    content = spec["guide"]
    if extra_note:
        content = f"{content}\n\n{extra_note}"

    await message.reply(
        content=content,
        file=discord.File(str(file_path), filename=file_path.name),
        mention_author=False,
    )
    return True