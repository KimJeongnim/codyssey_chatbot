from datetime import datetime
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

from .rules import (
    APP_PATHS,
    DATA_DIR,
    get_document_effective_date,
    is_app_config_file,
    parse_date_from_text,
)


def _normalize_track_value(raw: Any) -> str | None:
    val = str(raw or "").strip().lower()
    if val in {"native", "네이티브", "ai 네이티브"}:
        return "native"
    if val in {"allinone", "all-in-one", "올인원", "ai 올인원"}:
        return "allinone"
    if val in {"common", "공통"}:
        return "common"
    return None


def _infer_track_from_text_and_path(rel_name: str, text: str, data: object | None = None) -> str | None:
    if isinstance(data, list):
        tracks = {
            norm
            for item in data
            if isinstance(item, dict)
            for norm in [_normalize_track_value(item.get("track"))]
            if norm is not None
        }
        if len(tracks) == 1:
            return next(iter(tracks))

    path_lower = rel_name.lower()
    if any(token in path_lower for token in ("native", "네이티브")):
        return "native"
    if any(token in path_lower for token in ("allinone", "all-in-one", "올인원")):
        return "allinone"
    if any(token in path_lower for token in ("common", "공통")):
        return "common"

    head = (text or "")[:600].lower()
    has_native = any(k in head for k in ("네이티브", "n마리너", "final-project", "final project"))
    has_allinone = any(k in head for k in ("올인원", "루키마리너", "마리너1기", "입학연수"))
    if has_native and not has_allinone:
        return "native"
    if has_allinone and not has_native:
        return "allinone"
    return None


def join_broken_pdf_lines(raw_text: str) -> str:
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\ufffe", "").replace("\uffff", "").replace("￿", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    paragraphs = text.split("\n\n")
    merged_paragraphs: list[str] = []

    for para in paragraphs:
        lines = [ln.strip() for ln in para.split("\n") if ln.strip()]
        if not lines:
            continue

        buf: list[str] = []
        for ln in lines:
            is_marker = bool(
                re.match(
                    r"^(\[페이지 \d+\]|\[슬라이드 \d+\]|-\s*\[|ｏ\s*\(|·|•|\d+\.|Q:|A:|질문:|답변:|문의:|안내:)\s*",
                    ln,
                )
            )
            if not buf:
                buf.append(ln)
                continue

            prev = buf[-1]
            ends_sentence = bool(re.search(r"[.!?다요함음됨임\)]\s*$", prev))

            if is_marker or ends_sentence:
                buf.append(ln)
            else:
                buf[-1] = f"{prev} {ln}".strip()

        merged_paragraphs.append("\n".join(buf))

    return "\n\n".join(merged_paragraphs).strip()


def format_json_qa_text(data: object) -> str:
    if isinstance(data, dict) and isinstance(data.get("messages"), list):
        blocks: list[str] = []
        channel = data.get("channel") if isinstance(data.get("channel"), dict) else {}
        channel_label = str(channel.get("name") or channel.get("category") or "Discord 대화")
        for message in data["messages"]:
            if not isinstance(message, dict):
                continue
            content = str(message.get("content") or "").strip()
            author = message.get("author") if isinstance(message.get("author"), dict) else {}
            author_label = str(author.get("nickname") or author.get("name") or "")
            timestamp = str(message.get("timestamp") or "")
            parts = [f"[Discord · {channel_label} · {timestamp} · {author_label}]"]
            if content:
                parts.append(content)

            for embed in message.get("embeds") or []:
                if not isinstance(embed, dict):
                    continue
                embed_text = [str(embed.get(key) or "").strip() for key in ("title", "description")]
                for field in embed.get("fields") or []:
                    if isinstance(field, dict):
                        value = " — ".join(
                            str(field.get(key) or "").strip()
                            for key in ("name", "value")
                            if field.get(key)
                        )
                        if value:
                            embed_text.append(value)
                parts.extend(text for text in embed_text if text)

            for attachment in message.get("attachments") or []:
                if isinstance(attachment, dict):
                    filename = str(attachment.get("fileName") or attachment.get("filename") or "").strip()
                    if filename:
                        parts.append(f"첨부 파일: {filename}")

            if any(part.strip() for part in parts[1:]):
                blocks.append("\n".join(parts))
        return "\n\n".join(blocks)

    if isinstance(data, list):
        blocks: list[str] = []
        for idx, item in enumerate(data, start=1):
            if isinstance(item, dict):
                q = item.get("question") or item.get("q") or item.get("질문") or item.get("제목") or ""
                a = item.get("answer") or item.get("a") or item.get("답변") or item.get("내용") or ""
                track_str = item.get("track") or item.get("과정") or ""
                date_str = item.get("updated_at") or item.get("modified_at") or item.get("date") or item.get("날짜") or ""
                meta_parts = [p for p in (f"트랙: {track_str}" if track_str else "", date_str) if p]
                header = f"[Q&A #{idx}" + (f" · {' · '.join(meta_parts)}" if meta_parts else "") + "]"
                parts = [header]
                if q:
                    parts.append(f"질문: {q}")
                if a:
                    parts.append(f"답변: {a}")
                if not q and not a:
                    parts.append(json.dumps(item, ensure_ascii=False))
                blocks.append("\n".join(parts))
            else:
                blocks.append(str(item))
        return "\n\n".join(blocks)
    return json.dumps(data, ensure_ascii=False, indent=2)


def _extract_shape_text(shape: Any) -> list[str]:
    texts: list[str] = []
    if getattr(shape, "has_text_frame", False):
        text = (getattr(shape, "text", "") or "").strip()
        if text:
            texts.append(text)
    if getattr(shape, "has_table", False):
        for row in shape.table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                texts.append(" | ".join(cells))
    nested_shapes = getattr(shape, "shapes", None)
    if nested_shapes is not None:
        for child in nested_shapes:
            texts.extend(_extract_shape_text(child))
    if getattr(shape, "has_chart", False):
        chart = shape.chart
        if getattr(chart, "has_title", False):
            title = chart.chart_title.text_frame.text.strip()
            if title:
                texts.append(title)
        for series in chart.series:
            name = str(getattr(series, "name", "")).strip()
            if name:
                texts.append(name)
        try:
            texts.extend(
                node.text.strip()
                for node in shape._element.xpath(".//c:v")
                if getattr(node, "text", "") and node.text.strip()
            )
        except Exception:
            pass
    try:
        texts.extend(
            node.text.strip()
            for node in shape._element.xpath(".//a:t")
            if getattr(node, "text", "") and node.text.strip()
        )
    except Exception:
        pass
    return list(dict.fromkeys(texts))


def _extract_pptx_text(file_path: Path) -> str:
    from pptx import Presentation
    presentation = Presentation(str(file_path))
    slides_text: list[str] = []
    for idx, slide in enumerate(presentation.slides, start=1):
        texts: list[str] = []
        for shape in slide.shapes:
            texts.extend(_extract_shape_text(shape))
        try:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                texts.append(notes)
        except (AttributeError, KeyError):
            pass
        if texts:
            slides_text.append(f"[슬라이드 {idx}]\n" + "\n".join(dict.fromkeys(texts)))
    return join_broken_pdf_lines("\n\n".join(slides_text))


def _extract_legacy_ppt_text(file_path: Path) -> str:
    converter = shutil.which("soffice") or shutil.which("libreoffice")
    if converter:
        try:
            with tempfile.TemporaryDirectory(prefix="codyssey_ppt_") as temp_dir:
                subprocess.run(
                    [converter, "--headless", "--convert-to", "pptx", "--outdir", temp_dir, str(file_path)],
                    check=True,
                    capture_output=True,
                    timeout=90,
                )
                converted = Path(temp_dir) / f"{file_path.stem}.pptx"
                if converted.exists():
                    return _extract_pptx_text(converted)
        except (OSError, subprocess.SubprocessError):
            pass

    powerpoint = None
    presentation = None
    try:
        import win32com.client

        powerpoint = win32com.client.DispatchEx("PowerPoint.Application")
        powerpoint.Visible = False
        presentation = powerpoint.Presentations.Open(
            str(file_path.resolve()), ReadOnly=True, Untitled=False, WithWindow=False
        )
        slides_text: list[str] = []
        for idx, slide in enumerate(presentation.Slides, start=1):
            texts: list[str] = []
            for shape in slide.Shapes:
                try:
                    if shape.HasTextFrame and shape.TextFrame.HasText:
                        text = shape.TextFrame.TextRange.Text.strip()
                        if text:
                            texts.append(text)
                except Exception:
                    pass
                try:
                    if shape.HasTable:
                        for row_idx in range(1, shape.Table.Rows.Count + 1):
                            cells = []
                            for col_idx in range(1, shape.Table.Columns.Count + 1):
                                cell_text = shape.Table.Cell(row_idx, col_idx).Shape.TextFrame.TextRange.Text.strip()
                                if cell_text:
                                    cells.append(cell_text)
                            if cells:
                                texts.append(" | ".join(cells))
                except Exception:
                    pass
            if texts:
                slides_text.append(f"[슬라이드 {idx}]\n" + "\n".join(dict.fromkeys(texts)))
        return join_broken_pdf_lines("\n\n".join(slides_text))
    except Exception:
        return ""
    finally:
        try:
            if presentation is not None:
                presentation.Close()
        except Exception:
            pass
        try:
            if powerpoint is not None:
                powerpoint.Quit()
        except Exception:
            pass


def extract_text_from_file(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    try:
        if suffix in {".md", ".txt"}:
            return join_broken_pdf_lines(file_path.read_text(encoding="utf-8", errors="ignore"))
        if suffix == ".json":
            data = json.loads(file_path.read_text(encoding="utf-8", errors="ignore"))
            return join_broken_pdf_lines(format_json_qa_text(data))
        if suffix == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(file_path))
            pages = []
            for idx, page in enumerate(reader.pages, start=1):
                try:
                    page_text = page.extract_text(extraction_mode="layout") or ""
                except Exception:
                    try:
                        page_text = page.extract_text() or ""
                    except Exception:
                        page_text = ""
                if not page_text.strip():
                    try:
                        page_text = page.extract_text() or ""
                    except Exception:
                        page_text = ""
                if page_text.strip():
                    pages.append(f"[페이지 {idx}]\n{page_text}")
            return join_broken_pdf_lines("\n\n".join(pages))
        if suffix == ".docx":
            from docx import Document
            doc = Document(str(file_path))
            paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            return join_broken_pdf_lines("\n\n".join(paragraphs))
        if suffix == ".pptx":
            return _extract_pptx_text(file_path)
        if suffix == ".ppt":
            return _extract_legacy_ppt_text(file_path)
    except Exception as exc:
        return f"[파일 읽기 오류: {exc}]"
    return ""


@lru_cache(maxsize=512)
def _cached_document_text(file_path: Path, refresh_token: float = 0.0) -> str:
    """Parse each source once per refresh cycle and reuse it across features."""
    _ = refresh_token
    return extract_text_from_file(file_path)


def _document_tier(file_path: Path) -> str:
    name = file_path.name.lower()
    if name.startswith("discord_") or "qa_clean" in name or name == "qa_clean.json":
        return "fallback"
    if file_path.suffix.lower() == ".md" and (
        name.endswith("_rules.md")
        or name == "operations_guide.md"
        or ("operation" in name and "guide" in name)
    ):
        return "primary"
    if file_path.suffix.lower() == ".json" and any(
        token in name for token in ("common_qa", "native_qa", "allinone_qa")
    ):
        return "primary"
    return "fallback"


SUPPORTED_DOCUMENT_EXTS = {".md", ".txt", ".json", ".pdf", ".docx", ".ppt", ".pptx"}


def _iter_document_files(data_dir: Path, tier: str):
    """Enumerate only files belonging to a requested load tier."""
    if tier not in {"primary", "fallback"}:
        raise ValueError("tier must be 'primary' or 'fallback'")
    if not data_dir.exists():
        return
    for file_path in sorted(data_dir.rglob("*")):
        if (
            file_path.is_file()
            and not is_app_config_file(file_path)
            and file_path.suffix.lower() in SUPPORTED_DOCUMENT_EXTS
            and _document_tier(file_path) == tier
        ):
            yield file_path


def split_chunks(text: str, chunk_size: int = 850, overlap: int = 120) -> list[str]:
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in lines:
        line_len = len(line) + 1
        if current_len + line_len > chunk_size and current_lines:
            chunks.append("\n".join(current_lines))
            overlap_lines: list[str] = []
            overlap_len = 0
            for prev_line in reversed(current_lines):
                if overlap_len + len(prev_line) + 1 <= overlap:
                    overlap_lines.insert(0, prev_line)
                    overlap_len += len(prev_line) + 1
                else:
                    break
            current_lines = overlap_lines
            current_len = overlap_len

        current_lines.append(line)
        current_len += line_len

    if current_lines:
        chunks.append("\n".join(current_lines))

    return chunks


@lru_cache(maxsize=4)
def load_knowledge_chunks(
    data_dir: Path, refresh_token: float = 0.0, tier: str = "primary",
    include_discord: bool | None = None,
) -> list[dict]:
    if include_discord is not None:
        tier = "fallback" if include_discord else "primary"
    if tier not in {"primary", "fallback"}:
        raise ValueError("tier must be 'primary' or 'fallback'")
    if not data_dir.exists():
        return []

    records: list[dict] = []
    file_entries: list[tuple[datetime, str, Path, str, str | None]] = []

    for file_path in _iter_document_files(data_dir, tier):
        raw_text = _cached_document_text(file_path, refresh_token)
        if not raw_text.strip():
            continue
        rel_name = str(file_path.relative_to(data_dir))
        json_data: object | None = None
        if file_path.suffix.lower() == ".json":
            try:
                json_data = json.loads(file_path.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                json_data = None
        inferred_track = _infer_track_from_text_and_path(rel_name, raw_text, json_data)
        eff_dt, eff_label = get_document_effective_date(file_path, raw_text)
        file_entries.append((eff_dt, eff_label, file_path, raw_text, inferred_track))

    file_entries.sort(key=lambda x: x[0], reverse=True)
    total_files = len(file_entries)

    for rank_idx, (eff_dt, eff_label, file_path, raw_text, inferred_track) in enumerate(file_entries):
        recency_bonus = max(0, (total_files - rank_idx) * 3)
        rel_name = str(file_path.relative_to(data_dir))
        for idx, chunk in enumerate(split_chunks(raw_text), start=1):
            chunk_date = eff_dt
            chunk_date_label = eff_label
            if file_path.suffix.lower() == ".json":
                qa_dates = re.findall(
                    r"\[Q&A\s*#\d+[^\]]*?(20\d{2}-\d{2}-\d{2})",
                    chunk,
                    flags=re.IGNORECASE,
                )
                if qa_dates:
                    normalized_dates = sorted(
                        date_value for date_value in qa_dates
                        if parse_date_from_text(date_value) is not None
                    )
                    if normalized_dates:
                        chunk_date = parse_date_from_text(normalized_dates[-1]) or eff_dt
                        chunk_date_label = chunk_date.strftime("%Y-%m-%d") + " (Q&A 갱신일)"

            chunk_track = _infer_track_from_text_and_path(rel_name, chunk) or inferred_track
            records.append({
                "source": rel_name,
                "chunk_id": idx,
                "content": chunk,
                "track": chunk_track,
                "doc_date": chunk_date.strftime("%Y-%m-%d"),
                "doc_date_label": chunk_date_label,
                "recency_bonus": recency_bonus,
                "is_latest_file": rank_idx == 0,
                "tier": tier,
            })

    return records