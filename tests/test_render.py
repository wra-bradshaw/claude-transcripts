import json

from ccindex.extract import SessionRow
from ccindex.render import (
    build_payload,
    page_path,
    render_pages,
    transcript_path,
    write_site,
)


def make_row(**kw):
    defaults = dict(
        id="session_1",
        title="A session",
        description="what I wanted",
        started_at="2026-08-07T10:13:17Z",
        updated_at="2026-08-07T10:27:57Z",
        turns=3,
        url="https://claude.ai/code/session_1",
        shared=True,
        visibility="sign_in_shared",
        repo="acme/widgets",
        branch="main",
        messages=[
            {"role": "user", "kind": "prompt", "sidechain": False, "timestamp": "",
             "blocks": [{"type": "text", "text": "make it work"}]},
            {"role": "assistant", "kind": "reply", "sidechain": False, "timestamp": "",
             "blocks": [{"type": "text", "text": "done"}]},
        ],
    )
    return SessionRow(**{**defaults, **kw})


def read_json(tmp_path, name="sessions.json"):
    return json.loads((tmp_path / name).read_text())


class TestWriteSite:
    def test_writes_expected_files(self, tmp_path):
        index = write_site([make_row()], tmp_path, "My log", "Sessions.")
        assert index == tmp_path / "index.html"
        for relative in ("sessions.json", "index.json", ".nojekyll",
                         "assets/site.css", "assets/app.js",
                         page_path("session_1"), transcript_path("session_1")):
            assert (tmp_path / relative).exists(), relative

    def test_index_slice_drops_transcripts(self, tmp_path):
        write_site([make_row()], tmp_path, "t", "d")
        listing = read_json(tmp_path, "index.json")["sessions"][0]
        assert "messages" not in listing
        assert listing["message_count"] == 2  # ...but the page can still say how long it is
        assert listing["page"] == page_path("session_1")

    def test_transcript_slice_matches_the_blob(self, tmp_path):
        write_site([make_row()], tmp_path, "t", "d")
        one = read_json(tmp_path, transcript_path("session_1"))
        assert one == read_json(tmp_path)["sessions"][0]
        assert one["messages"][1]["blocks"][0]["text"] == "done"

    def test_one_page_per_session(self, tmp_path):
        rows = [make_row(id=f"session_{i}", title=f"Session {i}") for i in range(3)]
        write_site(rows, tmp_path, "t", "d")
        for row in rows:
            page = tmp_path / page_path(row.id)
            assert page.exists()
            assert f'data-session="{row.id}"' in page.read_text()

    def test_json_carries_whole_transcript(self, tmp_path):
        write_site([make_row()], tmp_path, "t", "d")
        session = read_json(tmp_path)["sessions"][0]
        assert session["message_count"] == 2
        assert session["messages"][0]["blocks"][0]["text"] == "make it work"
        assert session["page"] == page_path("session_1")

    def test_html_holds_no_session_data(self, tmp_path):
        write_site([make_row(description="a very distinctive intent")], tmp_path, "t", "d")
        index = (tmp_path / "index.html").read_text()
        assert "a very distinctive intent" not in index
        assert "make it work" not in index
        # ...because the page fetches it instead.
        assert 'data-index="index.json"' in index
        assert 'data-corpus="sessions.json"' in index

    def test_session_page_links_to_claude_and_back(self, tmp_path):
        write_site([make_row()], tmp_path, "My log", "d")
        page = (tmp_path / page_path("session_1")).read_text()
        assert "https://claude.ai/code/session_1" in page
        assert 'href="../index.html"' in page
        assert f'data-transcript="../{transcript_path("session_1")}"' in page

    def test_unshared_session_page_has_no_open_button(self, tmp_path):
        write_site([make_row(shared=False, visibility="private")], tmp_path, "t", "d")
        page = (tmp_path / page_path("session_1")).read_text()
        assert "Open in Claude" not in page
        assert "not shared" in page

    def test_pager_links_neighbours(self, tmp_path):
        rows = [make_row(id=f"session_{i}", title=f"S{i}") for i in range(3)]
        write_site(rows, tmp_path, "t", "d")
        middle = (tmp_path / page_path("session_1")).read_text()
        assert page_path("session_0") in middle
        assert page_path("session_2") in middle

        first = (tmp_path / page_path("session_0")).read_text()
        assert page_path("session_2") not in first

    def test_escapes_html_in_page_chrome(self, tmp_path):
        write_site([make_row(title="<script>alert(1)</script>")], tmp_path, "<b>t</b>", "d")
        index = (tmp_path / "index.html").read_text()
        page = (tmp_path / page_path("session_1")).read_text()
        assert "<title>&lt;b&gt;t&lt;/b&gt;</title>" in index
        assert "<script>alert(1)</script>" not in page
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page

    def test_no_transcript_still_builds(self, tmp_path):
        write_site([make_row(messages=[])], tmp_path, "t", "d")
        assert read_json(tmp_path)["sessions"][0]["message_count"] == 0
        assert (tmp_path / page_path("session_1")).exists()

    def test_creates_missing_output_dir(self, tmp_path):
        target = tmp_path / "nested" / "out"
        write_site([make_row()], target, "t", "d")
        assert (target / "index.html").exists()


class TestPagePath:
    def test_sanitises_ids(self):
        assert page_path("../../etc/passwd") == "s/.._.._etc_passwd.html"
        assert page_path("session_01AbC") == "s/session_01AbC.html"


class TestRenderFromPayload:
    def test_pages_come_from_the_json_alone(self, tmp_path):
        """Anything that can produce the payload shape can produce the site."""
        payload = build_payload([make_row()], "t", "d", generated_at="whenever")
        payload["sessions"][0]["title"] = "edited in the JSON"
        render_pages(payload, tmp_path)
        assert "edited in the JSON" in (tmp_path / page_path("session_1")).read_text()
