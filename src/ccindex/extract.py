"""Turn the raw API payloads into the rows the index page renders."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# Prompts Claude Code injects on your behalf - not something you typed.
_SYNTHETIC_PREFIXES = (
    "<command-name>",
    "<command-message>",
    "<local-command-stdout>",
    "<bash-input>",
    "<bash-stdout>",
    "<user-memory-input>",
    "Caveat: The messages below were generated",
    "This session is being continued from a previous conversation",
)

_TAG_RE = re.compile(r"<(system-reminder|command-[a-z-]+|local-command-[a-z-]+)\b.*?</\1>", re.S)
_ANY_TAG_RE = re.compile(r"</?[a-z-]+>")
_WS_RE = re.compile(r"\s+")

# Tool inputs and tool output are the bulky part of a transcript and the part
# nobody reads in full, so they get clipped. Prose - prompts, replies, thinking -
# is kept whole.
MAX_BLOCK_CHARS = 2000


@dataclass
class SessionRow:
    """One row of the published table, plus the transcript behind it."""

    id: str
    title: str
    description: str
    started_at: str  # ISO 8601, UTC
    updated_at: str
    turns: int
    url: str
    shared: bool
    visibility: str
    repo: str | None = None
    branch: str | None = None
    prompts: list[str] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)

    def to_dict(self, with_messages: bool = True) -> dict:
        data = {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "turns": self.turns,
            "url": self.url,
            "shared": self.shared,
            "visibility": self.visibility,
            "repo": self.repo,
            "branch": self.branch,
            "messages": self.messages if with_messages else [],
        }
        data["message_count"] = len(data["messages"])
        return data


def _content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


def clean_prompt(text: str) -> str:
    """Strip the machinery Claude Code wraps around a prompt, leaving what you typed."""
    text = _TAG_RE.sub(" ", text)
    text = _ANY_TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


# -- transcripts -------------------------------------------------------------


def _clip(text: str, limit: int) -> tuple[str, int]:
    """Cut `text` to `limit` characters. Returns the text and how much was dropped."""
    if limit <= 0 or len(text) <= limit:
        return text, 0
    return text[:limit].rstrip(), len(text) - limit


def _result_text(content) -> str:
    """Flatten a tool_result's content, which may be a string or a block list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(block.get("text") or "")
                elif block.get("type") == "image":
                    parts.append("[image]")
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(p for p in parts if p)
    if content is None:
        return ""
    return str(content)


def _blocks(content, limit: int) -> list[dict]:
    """Normalise one message's content into the block shapes the viewer knows."""
    if isinstance(content, str):
        text = content.strip()
        return [{"type": "text", "text": text}] if text else []
    if not isinstance(content, list):
        return []

    blocks: list[dict] = []
    for raw in content:
        if not isinstance(raw, dict):
            continue
        kind = raw.get("type")

        if kind == "text":
            text = (raw.get("text") or "").strip()
            if text:
                blocks.append({"type": "text", "text": text})

        elif kind == "thinking":
            text = (raw.get("thinking") or raw.get("text") or "").strip()
            if text:
                blocks.append({"type": "thinking", "text": text})

        elif kind == "tool_use":
            payload = raw.get("input")
            rendered = (
                json.dumps(payload, indent=2, ensure_ascii=False)
                if isinstance(payload, (dict, list))
                else str(payload or "")
            )
            text, dropped = _clip(rendered, limit)
            blocks.append(
                {"type": "tool_use", "name": raw.get("name") or "tool",
                 "input": text, "clipped": dropped}
            )

        elif kind == "tool_result":
            text, dropped = _clip(_result_text(raw.get("content")).strip(), limit)
            blocks.append(
                {"type": "tool_result", "text": text,
                 "is_error": bool(raw.get("is_error")), "clipped": dropped}
            )

        elif kind == "image":
            blocks.append({"type": "image"})

    return blocks


def extract_messages(events: list[dict], limit: int = MAX_BLOCK_CHARS) -> list[dict]:
    """The whole conversation, in order, as plain dicts the viewer can render.

    Every user and assistant message survives - including tool traffic and the
    subagent (sidechain) conversations - but each one is tagged so the page can
    tell a prompt you typed from a tool result the harness fed back in.
    """
    messages: list[dict] = []
    for event in events:
        payload = event.get("payload") or {}
        role = payload.get("type")
        if role not in ("user", "assistant"):
            continue

        content = (payload.get("message") or {}).get("content")
        blocks = _blocks(content, limit)
        if not blocks:
            continue

        if role == "user":
            if any(b["type"] == "tool_result" for b in blocks):
                kind = "tool_result"
            elif payload.get("isMeta") or _content_to_text(content).strip().startswith(
                _SYNTHETIC_PREFIXES
            ):
                kind = "injected"
            else:
                kind = "prompt"
        else:
            kind = "reply"

        messages.append(
            {
                "role": role,
                "kind": kind,
                "sidechain": bool(payload.get("isSidechain")),
                "timestamp": payload.get("timestamp") or event.get("timestamp") or "",
                "blocks": blocks,
            }
        )
    return messages


def prompts_from_messages(messages: list[dict]) -> list[str]:
    """The human-authored prompts, in order.

    A "turn" is one of these: a message you actually typed. Tool results,
    sidechain (subagent) traffic, and injected system prompts are excluded.
    """
    prompts = []
    for message in messages:
        if message["kind"] != "prompt" or message["sidechain"]:
            continue
        raw = "\n".join(b["text"] for b in message["blocks"] if b["type"] == "text")
        cleaned = clean_prompt(raw)
        if cleaned:
            prompts.append(cleaned)
    return prompts


def extract_prompts(events: list[dict]) -> list[str]:
    """The human-authored prompts of a session, in order."""
    return prompts_from_messages(extract_messages(events))


def truncate(text: str, limit: int = 240) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"


def describe_intent(prompts: list[str], session: dict) -> str:
    """What you set out to do in this session.

    Your opening prompt is the most honest statement of intent available, so
    that is the primary source. Sessions whose transcript has aged out fall
    back to the server-side summary.
    """
    if prompts:
        return truncate(prompts[0])

    summary = session.get("post_turn_summary") or {}
    for key in ("description", "status_detail", "recent_action", "needs_action"):
        value = (summary.get(key) or "").strip()
        if value:
            return truncate(value)
    return ""


def extract_repo(session: dict) -> tuple[str | None, str | None]:
    """Best-effort (repo, branch) for a session."""
    external = session.get("external_metadata") or {}
    branches = external.get("current_branches") or {}
    branch = next((b for b in branches.values() if b), None)

    # The list endpoint puts these directly on session_context; the per-session
    # detail endpoint nests them one level deeper under `config`.
    context = session.get("session_context") or {}
    config = {**(context.get("config") or {}), **{k: v for k, v in context.items() if v}}

    repo = None
    for outcome in config.get("outcomes") or []:
        git_info = outcome.get("git_info") or {}
        if git_info.get("repo"):
            repo = git_info["repo"]
            break
    if not repo:
        for source in config.get("sources") or []:
            url = source.get("url") or ""
            match = re.search(r"github\.com[/:]([^/]+/[^/.]+)", url)
            if match:
                repo = match.group(1)
                break
    return repo, branch


def build_row(
    session: dict,
    events: list[dict],
    share,
    url: str,
    limit: int = MAX_BLOCK_CHARS,
    with_transcript: bool = True,
) -> SessionRow:
    messages = extract_messages(events, limit)
    prompts = prompts_from_messages(messages)
    repo, branch = extract_repo(session)
    title = (session.get("title") or "").strip()
    if not title:
        title = truncate(prompts[0], 60) if prompts else "Untitled session"

    return SessionRow(
        id=session["id"],
        title=title,
        description=describe_intent(prompts, session),
        started_at=session.get("created_at", ""),
        updated_at=session.get("updated_at", ""),
        turns=len(prompts),
        url=url,
        shared=share.is_shared,
        visibility=share.visibility,
        repo=repo,
        branch=branch,
        prompts=prompts,
        messages=messages if with_transcript else [],
    )
