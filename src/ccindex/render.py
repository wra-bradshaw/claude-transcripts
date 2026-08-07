"""Render the static site into an output directory.

The build is deliberately two-step: everything ccindex knows is written to
`sessions.json` first, and the pages are then generated from that file, read
back off disk. The JSON is the source of truth and the HTML is only a view of
it - the pages hold no session data of their own, they fetch it.

`sessions.json` is the whole archive, transcripts included, which makes it a
few megabytes. Blocking the first paint of a list page on that is silly, so the
build also slices it into the two shapes a page actually needs:

    sessions.json    everything - the canonical export, and the search corpus,
                     fetched lazily the first time you type in the search box
    index.json       one entry per session, no transcript - the list page
    s/<id>.json      one transcript - a session page

Both slices are derived from the blob at build time, so there is nothing to
keep in sync by hand.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .extract import SessionRow

TEMPLATE_DIR = Path(__file__).parent / "templates"
ASSET_DIR = TEMPLATE_DIR / "assets"

DATA_FILE = "sessions.json"
INDEX_FILE = "index.json"
SESSION_DIR = "s"

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def _dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _env() -> Environment:
    return Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        # The templates are *.html.j2, so "j2" has to be listed here too -
        # matching on "html" alone leaves them unescaped.
        autoescape=select_autoescape(enabled_extensions=("html", "j2")),
    )


def _slug(session_id: str) -> str:
    return _UNSAFE.sub("_", session_id) or "session"


def page_path(session_id: str) -> str:
    """Site-relative path of a session's transcript page."""
    return f"{SESSION_DIR}/{_slug(session_id)}.html"


def transcript_path(session_id: str) -> str:
    """Site-relative path of one session's transcript JSON."""
    return f"{SESSION_DIR}/{_slug(session_id)}.json"


def build_payload(
    rows: list[SessionRow],
    site_title: str,
    site_description: str,
    generated_at: str | None = None,
) -> dict:
    """The whole site as one JSON-serialisable blob, transcripts included."""
    sessions = []
    for row in rows:
        session = row.to_dict()
        session["page"] = page_path(row.id)
        session["transcript"] = transcript_path(row.id)
        sessions.append(session)

    return {
        "generated_at": generated_at
        or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "title": site_title,
        "description": site_description,
        "sessions": sessions,
    }


def write_site(
    rows: list[SessionRow],
    output_dir: Path,
    site_title: str,
    site_description: str,
) -> Path:
    """Write sessions.json, then build the site from it. Returns index.html."""
    output_dir.mkdir(parents=True, exist_ok=True)
    data_path = output_dir / DATA_FILE
    _dump(data_path, build_payload(rows, site_title, site_description))

    # Read it back: the pages are generated from the published JSON, not from
    # the in-memory objects that produced it.
    return render_pages(json.loads(data_path.read_text(encoding="utf-8")), output_dir)


def render_pages(payload: dict, output_dir: Path) -> Path:
    """Generate index.html, one page per session, and the shared assets."""
    output_dir.mkdir(parents=True, exist_ok=True)
    env = _env()
    sessions = payload.get("sessions", [])

    assets_out = output_dir / "assets"
    assets_out.mkdir(exist_ok=True)
    for asset in sorted(ASSET_DIR.iterdir()):
        if asset.is_file():
            shutil.copyfile(asset, assets_out / asset.name)

    # The list page's slice: same records, transcripts removed.
    _dump(
        output_dir / INDEX_FILE,
        {**payload, "sessions": [
            {k: v for k, v in s.items() if k != "messages"} for s in sessions
        ]},
    )

    index_html = env.get_template("index.html.j2").render(
        site_title=payload.get("title", "Claude Code sessions"),
        site_description=payload.get("description", ""),
        generated_at=payload.get("generated_at", ""),
        count=len(sessions),
        root=".",
        index_url=INDEX_FILE,
        data_url=DATA_FILE,
    )
    index_path = output_dir / "index.html"
    index_path.write_text(index_html, encoding="utf-8")

    session_template = env.get_template("session.html.j2")
    for position, session in enumerate(sessions):
        relative = session.get("page") or page_path(session["id"])
        # ".." per path segment, so a page finds the data wherever it sits.
        root = "/".join([".."] * (relative.count("/") or 1))

        transcript = session.get("transcript") or transcript_path(session["id"])
        _dump(output_dir / transcript, session)

        target = output_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            session_template.render(
                site_title=payload.get("title", "Claude Code sessions"),
                generated_at=payload.get("generated_at", ""),
                session=session,
                prev=sessions[position - 1] if position else None,
                next=sessions[position + 1] if position + 1 < len(sessions) else None,
                root=root,
                transcript_url=f"{root}/{transcript}",
                data_url=f"{root}/{DATA_FILE}",
            ),
            encoding="utf-8",
        )

    # Static hosts that would otherwise run Jekyll over the output should not.
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    return index_path
