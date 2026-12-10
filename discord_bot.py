"""Minimal Discord adapter for the shared pure-Python query core.

Set DISCORD_BOT_TOKEN, enable the Message Content intent in the Discord
Developer Portal, then run ``python discord_bot.py``.
"""

from __future__ import annotations

import inspect
import os
import re
from pathlib import Path

from core.rules import enforce_summary_limits, load_current_rules, split_text_at_sentence_boundaries
from core.search import answer_query
from discord_forms import (
    detect_form_template,
    format_form_list,
    is_form_list_request,
    send_hwp_template,
)


DISCORD_MESSAGE_LIMIT = 2000
TOKEN_ENV_VARS = ("DISCORD_BOT_TOKEN", "BOT_TOKEN", "DISCORD_TOKEN")
TOKEN_FILE_ENV_VAR = "DISCORD_BOT_TOKEN_FILE"
TOKEN_FILE_BASENAME = "discord_bot_token"


def split_discord_message(text: str, limit: int = DISCORD_MESSAGE_LIMIT) -> list[str]:
    """Split on paragraph/word boundaries while respecting Discord's limit."""
    parts = split_text_at_sentence_boundaries(text, max_chars=limit)
    safe_parts: list[str] = []
    for part in parts:
        while len(part) > limit:
            safe_parts.append(part[:limit])
            part = part[limit:]
        if part:
            safe_parts.append(part)
    return safe_parts


def _build_query_context(message) -> dict[str, str]:
    channel_name = getattr(message.channel, "name", "") or ""
    category = getattr(message.channel, "category", None)
    category_name = getattr(category, "name", "") or ""
    author_name = getattr(message.author, "display_name", "") or ""
    return {
        "channel_name": channel_name,
        "category_name": category_name,
        "author_display_name": author_name,
    }


def _call_answer_query(question: str, context: dict[str, str]):
    try:
        sig = inspect.signature(answer_query)
        params = sig.parameters
        accepts_kwargs = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        if accepts_kwargs or "context" in params:
            return answer_query(question, context=context)
    except (TypeError, ValueError):
        pass
    return answer_query(question)


def format_answer(answer) -> str:
    if not answer.grouped:
        return "자료에서 기준을 찾지 못했습니다. 다른 표현으로 질문해 주세요."
    summary_policy = load_current_rules().get("summary_policy", {})
    grouped = enforce_summary_limits(answer.grouped, summary_policy)
    sections = []
    for topic, items in grouped.items():
        section = f"**{topic}**\n" + "\n".join(f"• {item}" for item in items)
        sections.append(section)
    if getattr(answer, "fallback_used", False):
        track = getattr(answer, "track", None) or getattr(answer, "resolved_track", None)
        prefix = f"참고 자료({track} 기준)에서 찾은 내용입니다." if track else "참고 자료에서 찾은 내용입니다."
        sections.insert(0, prefix)
    return "\n\n".join(sections)


def _extract_question(content: str, bot_user_id: int) -> str | None:
    text = re.sub(rf"<@!?{bot_user_id}>", "", content).strip()
    match = re.match(r"^!ask(?:\s+|$)(.*)", text, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    if content != text:
        return text
    return None


def _token_file_path() -> tuple[Path | None, str]:
    configured_path = os.environ.get(TOKEN_FILE_ENV_VAR, "").strip()
    if configured_path:
        return Path(configured_path).expanduser(), TOKEN_FILE_ENV_VAR

    volume_mount = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
    if volume_mount:
        return Path(volume_mount) / TOKEN_FILE_BASENAME, "RAILWAY_VOLUME_MOUNT_PATH"
    return None, ""


def _read_token_file() -> tuple[str, str, str]:
    """Read one token line from an explicit path or the Railway volume convention."""
    path, source = _token_file_path()
    if path is None:
        return "", "not_configured", ""
    try:
        content = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return "", "missing", source
    except (OSError, UnicodeError) as exc:
        return "", f"unreadable:{type(exc).__name__}", source

    token_lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not token_lines:
        return "", "empty", source
    if len(token_lines) != 1:
        return "", "invalid_line_count", source
    return token_lines[0], "ready", source


def _token_file_presence_status() -> str:
    """Report only whether the explicitly configured token file is available."""
    path, _ = _token_file_path()
    if path is None:
        return "not_configured"
    try:
        if path.is_file():
            return "exists"
        if path.exists():
            return "not_a_file"
        return "missing"
    except OSError as exc:
        return f"check_error:{type(exc).__name__}"


def _environment_diagnostic(token_file_status: str) -> str:
    """Describe relevant env keys and file status without exposing values or paths."""
    relevant_keys = sorted(
        key
        for key in os.environ
        if key.startswith(("DISCORD_", "RAILWAY_")) or key == "BOT_TOKEN"
    )
    relevant_keys = sorted(set(relevant_keys) | set(TOKEN_ENV_VARS) | {TOKEN_FILE_ENV_VAR})
    candidate_status = ", ".join(
        f"{key}(length={len(os.environ.get(key, ''))},present={bool(os.environ.get(key, '').strip())})"
        for key in (*TOKEN_ENV_VARS, TOKEN_FILE_ENV_VAR)
    )
    return (
        f"env_keys=[{', '.join(relevant_keys)}]; "
        f"token_candidates=[{candidate_status}]; "
        f"token_file={token_file_status}; dotenv_auto_load=disabled"
    )


def run_bot() -> None:
    token_variable = next(
        (
            name
            for name in TOKEN_ENV_VARS
            if os.environ.get(name, "").strip()
        ),
        None,
    )
    token = os.environ[token_variable].strip() if token_variable else ""
    token_file_status = _token_file_presence_status()
    token_source = token_variable
    if not token:
        token, token_file_status, token_file_source = _read_token_file()
        if token:
            token_source = (
                TOKEN_FILE_ENV_VAR
                if token_file_source == TOKEN_FILE_ENV_VAR
                else f"{token_file_source}/{TOKEN_FILE_BASENAME}"
            )

    diagnostic = _environment_diagnostic(token_file_status)
    if not token:
        print(
            "Discord token unavailable; values and file path omitted: "
            f"{diagnostic}",
            flush=True,
        )
        raise RuntimeError(
            "Discord token is unavailable; set a token environment variable or "
            "provide a one-line token file via DISCORD_BOT_TOKEN_FILE."
        )
    print(f"Discord token source: {token_source}; {diagnostic}", flush=True)

    try:
        import discord
    except ImportError as exc:
        raise RuntimeError("Discord 봇 실행에는 discord.py 설치가 필요합니다.") from exc

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready() -> None:
        print(f"Discord bot connected: {client.user}")

    @client.event
    async def on_message(message) -> None:
        if message.author.bot:
            return
        content = message.content or ""
        question = _extract_question(content, client.user.id)
        if not question:
            return

        # 1. 양식 목록 요청이면 전체 양식 목록 출력
        if is_form_list_request(question):
            for part in split_discord_message(format_form_list()):
                await message.channel.send(part)
            return

        # 2. 개별 양식 요청이면 긴 검색 답변 없이 짧은 안내 + 파일만 한 번에 전송
        form_spec = detect_form_template(question)
        if form_spec is not None:
            await send_hwp_template(message, form_spec)
            return

        # 3. 일반 질의응답 검색 처리
        context = _build_query_context(message)
        answer = _call_answer_query(question, context)
        for part in split_discord_message(format_answer(answer)):
            await message.channel.send(part)

    client.run(token)


if __name__ == "__main__":
    run_bot()
