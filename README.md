# ccindex

Fetch every Claude Code **web** session from the Claude API — titles, metadata,
and the full transcripts — optionally create a shareable link for each one, and
publish the lot as a static site you can drop on any host.

The front page is a list, one entry per session:

| Shown | Where it comes from |
| --- | --- |
| **Title** | The session title from the API, falling back to your opening prompt |
| **Meta line** | Session id, when it started, the repo and branch it ran against, turns, messages |
| **Intent** | Your opening prompt — the most honest statement of what you set out to do |
| **Link** | `claude.ai ↗` if the session is shared, `private` if it is not |

Every entry links to a page with the whole conversation on it: your prompts,
Claude's replies rendered from markdown, and every tool call and tool result in
a collapsible block. Sidechain (subagent) messages are indented and labelled.

The search box searches all of it. Titles and intents match instantly; the first
keystroke also pulls in every transcript, so a search for a function name finds
the session where you last touched it, with the matching line as the snippet.

## Where the data lives

No page holds any session data. The build writes JSON and the pages fetch it:

```
dist/
├── index.html        the list — an empty shell
├── index.json        one entry per session, no transcripts (~1 KB each)
├── s/<id>.html       one page per session — also an empty shell
├── s/<id>.json       that session's transcript
├── sessions.json     everything, transcripts included
└── assets/           site.css, app.js
```

`sessions.json` is the whole archive in one blob — the canonical export, and
what the front page loads in the background to search across transcripts.
`index.json` and `s/<id>.json` are slices of it, cut at build time so no page
waits on a multi-megabyte download to draw itself.

Because the pages fetch their data, they need HTTP; opening `dist/index.html`
from the filesystem shows an error explaining as much. `ccindex serve` runs a
local server, and every static host serves the directory as-is.

## Publishing transcripts is publishing everything

The old version of this tool published titles and opening prompts. It now
publishes **entire conversations**, and a static site has no sign-in wall:
anyone who can reach the URL can read every prompt, reply, file, command, and
command output in it, including anything secret that passed through. That is a
weaker protection than Claude's own share links, which at least require an
account.

Before you deploy, either be sure the transcripts are fine to publish, or build
with `--no-transcripts`, which keeps the index and drops every conversation.
Tool inputs and outputs are clipped to `--max-block-chars` (2000 by default),
which trims the bulk but is not a redaction mechanism.

## About the share links

Claude Code's API can create share links, and `ccindex` uses that endpoint. One
caveat worth knowing up front:

**Share links are `sign_in_only`.** Anyone who has the link and is signed in to
*any* Claude account can read the transcript. They are not anonymously public —
a logged-out visitor gets a sign-in wall. The API accepts no visibility
parameter; the server picks `sign_in_only`, or `org_only` if your organization's
policy requires it. There is no way to make a session readable without an
account.

**A share exposes the entire transcript.** Every prompt, file, command, and
command output in that session, including anything secret that happened to pass
through it. Sharing is opt-in (`--share`) and prompts for confirmation, and
`ccindex unshare --all` revokes everything.

Local sessions in `~/.claude/projects` are not covered — the sharing API only
knows about sessions that ran on the web.

## Setup

Everything comes from the Nix dev shell:

```bash
nix develop      # python 3.13, uv, node (for npx), aws cli
uv sync          # create .venv and install deps
uv run ccindex --help
```

To use it outside the repo:

```bash
uv tool install .
ccindex --help
```

### Credentials

On macOS, `ccindex` reads your existing Claude Code OAuth token from the
keychain (`Claude Code-credentials`) and your org UUID from `~/.claude.json`.
No configuration needed if you are already logged in.

Elsewhere, or in CI, pass them explicitly:

```bash
export CCINDEX_TOKEN=sk-ant-oat01-...
export CCINDEX_ORG_UUID=...
```

## Usage

Look at what you have before touching anything:

```bash
uv run ccindex list --limit 20
```

Build the site from what you already have, changing nothing on the server
(`--open` serves it locally and opens a browser):

```bash
uv run ccindex build --open
```

Build the index without publishing any conversations:

```bash
uv run ccindex build --no-transcripts
```

Build it *and* create share links for everything (asks first):

```bash
uv run ccindex build --share --open
```

Publish only the sessions that have links, under your own title:

```bash
uv run ccindex build --share --shared-only \
  --title "Will's Claude Code log" \
  --description "What I've been building, session by session."
```

Take it all back:

```bash
uv run ccindex unshare --all
```

### Useful flags for `build`

| Flag | Effect |
| --- | --- |
| `--share` / `--no-share` | Create links for private sessions. Off by default. |
| `-y, --yes` | Skip the confirmation prompt for `--share`. |
| `--limit N` | Only the N most recent sessions. |
| `--min-turns N` | Drop sessions with fewer than N prompts (default 1, so empty sessions vanish). |
| `--shared-only` | Publish only sessions that have a link. |
| `--transcripts` / `--no-transcripts` | Publish the conversations, or just the index. On by default. |
| `--max-block-chars N` | Clip each tool input and tool result (default 2000, `0` for no clipping). |
| `--title`, `--description` | Page heading and subheading. |
| `-o, --output DIR` | Where to write the site (default `dist/`). |
| `--workers N` | Concurrent API requests (default 8). |
| `--open`, `--port` | Serve the finished site on localhost and open it. |

### Rebuilding without the API

`build` ends by generating the site from the `sessions.json` it just wrote.
`render` does only that half, so changing a template — or editing the JSON —
costs nothing:

```bash
uv run ccindex render -o dist            # rebuild dist/ from dist/sessions.json
uv run ccindex serve  -o dist --open     # look at it
```

## Deploying

`ccindex build` writes a plain directory (see *Where the data lives* above).
It works on any static host as-is. `ccindex deploy` shells out to the host's
own CLI, so you log in once with that tool and `ccindex` just drives it:

```bash
uv run ccindex deploy cloudflare              # npx wrangler pages deploy dist
uv run ccindex deploy vercel                  # npx vercel deploy dist --prod
uv run ccindex deploy netlify                 # npx netlify deploy --dir dist --prod
uv run ccindex deploy surge                   # npx surge dist
uv run ccindex deploy s3 --target s3://bucket # aws s3 sync dist s3://bucket --delete
```

Or ignore all of that and copy `dist/` wherever you like — GitHub Pages, a
`python -m http.server`, an rsync to a VPS.

Every page ships with `<meta name="robots" content="noindex">` so search engines
skip it. Delete that line from the templates if you want it indexed — but note
that `noindex` keeps transcripts out of search results, not out of reach.

## How it works

Four endpoints, all authenticated with your Claude Code token:

```
GET    /v1/sessions                            list sessions (paginate: limit≤100, after_id)
GET    /v1/code/sessions/{id}/teleport-events  transcript events (paginate: limit, cursor)
GET    /v1/code/sessions/{id}/share            read the current share state
POST   /v1/code/sessions/{id}/share            create a share (body is ignored)
DELETE /v1/code/sessions/{id}/share            revoke it
```

Share state comes back as `effective_visibility`: `private`, `sign_in_shared`,
or `org_shared`. The link itself is just `https://claude.ai/code/{session_id}` —
the same URL you already use, which starts resolving for other people once a
share exists.

Session listing and the transcript endpoint are the same ones used by
[drewvolz/claude-code-transcripts](https://github.com/drewvolz/claude-code-transcripts/tree/fix/drewvolz/web-list-web-session);
the share endpoints were found by probing the API.

These are private, undocumented endpoints. They can change without notice.
