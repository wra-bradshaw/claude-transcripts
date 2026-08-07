"""The pages are empty shells, so the only way to know they work is to run them.

`dom_harness.mjs` executes assets/app.js against a fake DOM and reports what it
rendered. Skipped when node is not on PATH; `nix develop` provides it.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ccindex.extract import SessionRow
from ccindex.render import write_site

HARNESS = Path(__file__).parent / "dom_harness.mjs"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not on PATH")


def message(role, kind, blocks, sidechain=False):
    return {"role": role, "kind": kind, "sidechain": sidechain,
            "timestamp": "2026-08-07T10:13:17Z", "blocks": blocks}


ROWS = [
    SessionRow(
        id="session_one",
        title="Ship the widget",
        description="make the widget ship",
        started_at="2026-08-07T10:13:17Z",
        updated_at="2026-08-07T10:27:57Z",
        turns=1,
        url="https://claude.ai/code/session_one",
        shared=True,
        visibility="sign_in_shared",
        repo="acme/widgets",
        branch="main",
        messages=[
            message("user", "prompt", [{"type": "text", "text": "make the **widget** ship"}]),
            message("assistant", "reply", [
                {"type": "thinking", "text": "considering the flange"},
                {"type": "text", "text": "Here:\n\n```py\nprint('flange')\n```\n\n- one\n- two"},
                {"type": "tool_use", "name": "Bash", "input": '{"command": "ls"}', "clipped": 0},
            ]),
            message("user", "tool_result",
                    [{"type": "tool_result", "text": "a\nb", "is_error": False, "clipped": 12}]),
            message("user", "prompt", [{"type": "text", "text": "now the sprocket"}],
                    sidechain=True),
        ],
    ),
    SessionRow(
        id="session_two",
        title="Unrelated errand",
        description="nothing to do with widgets",
        started_at="2026-08-06T10:13:17Z",
        updated_at="2026-08-06T10:27:57Z",
        turns=1,
        url="https://claude.ai/code/session_two",
        shared=False,
        visibility="private",
        messages=[message("user", "prompt", [{"type": "text", "text": "book a table"}])],
    ),
]


def render(site: Path, query: str = "") -> dict:
    write_site(ROWS, site, "My log", "Sessions.")
    result = subprocess.run(
        ["node", str(HARNESS), str(site)],
        capture_output=True, text=True, timeout=60,
        env={"PATH": os.environ["PATH"], "HARNESS_QUERY": query},
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    return render(tmp_path_factory.mktemp("site"))


class TestIndexPage:
    def test_lists_every_session(self, page):
        assert page["list"].count('<li class="row">') == 2
        assert "Ship the widget" in page["list"]
        assert 's/session_one.html"' in page["list"]

    def test_shows_metadata(self, page):
        assert "acme/widgets @ main" in page["list"]
        assert "1 turn" in page["list"] and "4 messages" in page["list"]
        assert "2 sessions" in page["count"]

    def test_marks_private_sessions(self, page):
        assert "claude.ai ↗" in page["list"]  # the shared one
        assert '<span class="pill off">private</span>' in page["list"]


class TestSearch:
    def test_searches_inside_transcripts(self, tmp_path):
        page = render(tmp_path, query="flange")
        # "flange" appears only in session one's transcript, never in its metadata
        assert page["searched"].count('<li class="row">') == 1
        assert "Ship the widget" in page["searched"]
        assert "<mark>flange</mark>" in page["searched"]
        assert "matches" in page["searched"]
        assert page["status"] == ""

    def test_no_match(self, tmp_path):
        page = render(tmp_path, query="nonexistent-term")
        assert page["searched"].count('<li class="row">') == 0


class TestTranscript:
    def test_renders_every_message(self, page):
        assert page["transcript"].count("<article class=") == 4

    def test_markdown_becomes_html(self, page):
        assert "<strong>widget</strong>" in page["transcript"]
        assert "<pre><code>print(&#39;flange&#39;)</code></pre>" in page["transcript"]
        assert "<li>one</li>" in page["transcript"]

    def test_tools_and_thinking_are_collapsible(self, page):
        assert '<details class="think"' in page["transcript"]
        assert '<details class="tool"' in page["transcript"]
        assert "Bash" in page["transcript"]
        assert "12 more characters not published" in page["transcript"]

    def test_sidechain_is_marked(self, page):
        assert "sidechain" in page["transcript"]
        assert "subagent" in page["transcript"]

    def test_roles_are_labelled(self, page):
        for label in ("You", "Claude", "Tool result"):
            assert f'<span class="who">{label}</span>' in page["transcript"]
