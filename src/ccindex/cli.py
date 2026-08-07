"""ccindex - publish a browsable index of your Claude Code web sessions."""

from __future__ import annotations

import functools
import http.server
import json
import shutil
import socketserver
import subprocess
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import click
import httpx
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from .api import CredentialsError, SessionsClient, ShareState, resolve_credentials, session_url
from .extract import MAX_BLOCK_CHARS, build_row
from .render import DATA_FILE, render_pages, write_site

console = Console()


def _client(token: str | None, org_uuid: str | None) -> SessionsClient:
    try:
        resolved_token, resolved_org = resolve_credentials(token, org_uuid)
    except CredentialsError as exc:
        raise click.ClickException(str(exc)) from exc
    return SessionsClient(resolved_token, resolved_org)


def _progress() -> Progress:
    return Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=30),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    )


def _gather(client: SessionsClient, sessions: list[dict], workers: int) -> dict[str, list[dict]]:
    """Fetch transcript events for every session, concurrently."""
    events: dict[str, list[dict]] = {}
    with _progress() as progress:
        task = progress.add_task("Reading transcripts", total=len(sessions))

        def fetch(session: dict) -> tuple[str, list[dict]]:
            try:
                return session["id"], client.fetch_events(session["id"])
            except httpx.HTTPError:
                return session["id"], []

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for session_id, evs in pool.map(fetch, sessions):
                events[session_id] = evs
                progress.advance(task)
    return events


def _share_states(
    client: SessionsClient, sessions: list[dict], workers: int, label: str
) -> dict[str, ShareState]:
    states: dict[str, ShareState] = {}
    with _progress() as progress:
        task = progress.add_task(label, total=len(sessions))

        def read(session: dict) -> tuple[str, ShareState]:
            try:
                return session["id"], client.get_share(session["id"])
            except httpx.HTTPError:
                return session["id"], ShareState(visibility="private")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for session_id, state in pool.map(read, sessions):
                states[session_id] = state
                progress.advance(task)
    return states


def _serve(directory: Path, port: int, open_browser: bool) -> None:
    """Serve `directory` over HTTP until interrupted.

    The pages fetch sessions.json at runtime, and browsers refuse that over
    file://, so viewing a build locally means serving it.
    """
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(directory.resolve())
    )

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    try:
        server = Server(("127.0.0.1", port), handler)
    except OSError as exc:
        raise click.ClickException(f"Could not bind port {port}: {exc}") from exc

    url = f"http://127.0.0.1:{server.server_address[1]}/"
    console.print(f"[green]Serving[/] {directory} at [bold]{url}[/]  [dim](ctrl-c to stop)[/]")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        console.print("\n[dim]Stopped.[/]")
    finally:
        server.server_close()


@click.group()
@click.version_option(package_name="ccindex")
def main() -> None:
    """Publish an index of your Claude Code web sessions as a static site."""


# -- build ------------------------------------------------------------------


@click.command()
@click.option("-o", "--output", type=click.Path(path_type=Path), default="dist",
              show_default=True, help="Output directory for the static site.")
@click.option("--share/--no-share", "do_share", default=False,
              help="Create share links for sessions that are still private.")
@click.option("-y", "--yes", is_flag=True, help="Skip the confirmation prompt for --share.")
@click.option("--limit", type=int, default=None, help="Only the N most recent sessions.")
@click.option("--min-turns", type=int, default=1, show_default=True,
              help="Drop sessions with fewer prompts than this (0 keeps everything).")
@click.option("--shared-only", is_flag=True, help="Publish only sessions that have a share link.")
@click.option("--title", "site_title", default="Claude Code sessions", show_default=True)
@click.option("--description", "site_description",
              default="An index of my Claude Code web sessions.", show_default=True)
@click.option("--transcripts/--no-transcripts", "with_transcripts", default=True,
              show_default=True,
              help="Publish the full conversation, not just the session metadata.")
@click.option("--max-block-chars", type=int, default=MAX_BLOCK_CHARS, show_default=True,
              help="Clip each tool input and tool result to this many characters (0 = no clip).")
@click.option("--workers", type=int, default=8, show_default=True, help="Concurrent API requests.")
@click.option("--open", "open_browser", is_flag=True,
              help="Serve the result on localhost and open it.")
@click.option("--port", type=int, default=8000, show_default=True, help="Port used by --open.")
@click.option("--token", default=None, help="API token (default: macOS keychain).")
@click.option("--org-uuid", default=None, help="Organization UUID (default: ~/.claude.json).")
def build(
    output: Path,
    do_share: bool,
    yes: bool,
    limit: int | None,
    min_turns: int,
    shared_only: bool,
    site_title: str,
    site_description: str,
    with_transcripts: bool,
    max_block_chars: int,
    workers: int,
    open_browser: bool,
    port: int,
    token: str | None,
    org_uuid: str | None,
) -> None:
    """Fetch sessions and write the static site."""
    with _client(token, org_uuid) as client:
        with console.status("Listing sessions…"):
            sessions = client.list_sessions(limit=limit)
        if not sessions:
            raise click.ClickException("No sessions returned by the API.")
        console.print(f"Found [bold]{len(sessions)}[/] session(s).")

        events = _gather(client, sessions, workers)
        states = _share_states(client, sessions, workers, "Checking share status")

        rows = [
            build_row(
                s,
                events.get(s["id"], []),
                states[s["id"]],
                session_url(s["id"]),
                limit=max_block_chars,
                with_transcript=with_transcripts,
            )
            for s in sessions
        ]

        if min_turns > 0:
            kept = [r for r in rows if r.turns >= min_turns]
            if len(kept) != len(rows):
                console.print(
                    f"[dim]Skipping {len(rows) - len(kept)} session(s) with "
                    f"fewer than {min_turns} prompt(s).[/]"
                )
            rows = kept

        if do_share:
            unshared = [r for r in rows if not r.shared]
            if not unshared:
                console.print("[dim]Every session already has a share link.[/]")
            else:
                console.print(
                    f"\n[bold]{len(unshared)}[/] session(s) will get a share link. "
                    "Anyone signed in to a Claude account who has the link will be able "
                    "to read the full transcript, including any secrets it contains."
                )
                if not yes and not click.confirm("Create the share links?", default=False):
                    raise click.Abort()

                with _progress() as progress:
                    task = progress.add_task("Creating share links", total=len(unshared))

                    def share(row):
                        try:
                            return row.id, client.create_share(row.id)
                        except httpx.HTTPError as exc:
                            console.print(f"[yellow]Could not share {row.id}: {exc}[/]")
                            return row.id, None

                    results = {}
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        for session_id, state in pool.map(share, unshared):
                            results[session_id] = state
                            progress.advance(task)

                for row in unshared:
                    state = results.get(row.id)
                    if state is not None:
                        row.shared = state.is_shared
                        row.visibility = state.visibility

        if shared_only:
            rows = [r for r in rows if r.shared]

        if not rows:
            raise click.ClickException("Nothing left to publish after filtering.")

        rows.sort(key=lambda r: r.started_at, reverse=True)
        index_path = write_site(rows, output, site_title, site_description)

    shared_count = sum(1 for r in rows if r.shared)
    messages = sum(len(r.messages) for r in rows)
    size_mb = (output / "sessions.json").stat().st_size / 1e6
    console.print(
        f"\n[green]Wrote[/] {index_path} — {len(rows)} session(s), "
        f"{shared_count} with a public link."
    )
    if with_transcripts:
        console.print(
            f"[dim]sessions.json holds {messages:,} message(s), {size_mb:.1f} MB — "
            "every prompt, reply, and tool result on the site is in that file.[/]"
        )
    if shared_count < len(rows):
        console.print("[dim]Re-run with --share to create links for the rest.[/]")
    console.print(f"[dim]Deploy it with:[/] ccindex deploy cloudflare -o {output}")

    if open_browser:
        _serve(output, port, open_browser=True)


# -- list -------------------------------------------------------------------


@click.command("list")
@click.option("--limit", type=int, default=20, show_default=True)
@click.option("--token", default=None)
@click.option("--org-uuid", default=None)
def list_cmd(limit: int, token: str | None, org_uuid: str | None) -> None:
    """Show recent sessions and their share status."""
    with _client(token, org_uuid) as client:
        sessions = client.list_sessions(limit=limit)
        states = _share_states(client, sessions, 8, "Checking share status")

    table = Table(box=None, pad_edge=False, expand=False)
    table.add_column("Started", style="dim", no_wrap=True)
    table.add_column("Title", overflow="ellipsis", max_width=46)
    table.add_column("Link", no_wrap=True)
    table.add_column("Session ID", style="dim", no_wrap=True, overflow="fold")
    for session in sessions:
        state = states[session["id"]]
        table.add_row(
            (session.get("created_at") or "")[:16].replace("T", " "),
            (session.get("title") or "Untitled")[:52],
            "[green]shared[/]" if state.is_shared else "[dim]private[/]",
            session["id"],
        )
    console.print(table)


# -- unshare ----------------------------------------------------------------


@click.command()
@click.option("--all", "unshare_all", is_flag=True, help="Revoke every active share link.")
@click.option("--session", "session_ids", multiple=True, help="Revoke a specific session ID.")
@click.option("-y", "--yes", is_flag=True, help="Skip the confirmation prompt.")
@click.option("--token", default=None)
@click.option("--org-uuid", default=None)
def unshare(
    unshare_all: bool, session_ids: tuple[str, ...], yes: bool,
    token: str | None, org_uuid: str | None,
) -> None:
    """Revoke share links, making sessions private again."""
    if not unshare_all and not session_ids:
        raise click.ClickException("Pass --all or one or more --session IDs.")

    with _client(token, org_uuid) as client:
        if unshare_all:
            sessions = client.list_sessions()
            states = _share_states(client, sessions, 8, "Checking share status")
            targets = [s["id"] for s in sessions if states[s["id"]].is_shared]
        else:
            targets = list(session_ids)

        if not targets:
            console.print("Nothing to revoke.")
            return
        if not yes and not click.confirm(
            f"Revoke {len(targets)} share link(s)?", default=False
        ):
            raise click.Abort()

        for session_id in targets:
            try:
                client.revoke_share(session_id)
                console.print(f"[green]revoked[/] {session_id}")
            except httpx.HTTPError as exc:
                console.print(f"[yellow]failed[/]  {session_id}: {exc}")


# -- render -----------------------------------------------------------------


@click.command()
@click.option("-i", "--input", "data_file", type=click.Path(path_type=Path), default=None,
              help=f"The JSON blob to render (default: OUTPUT/{DATA_FILE}).")
@click.option("-o", "--output", type=click.Path(path_type=Path), default="dist",
              show_default=True, help="Output directory for the static site.")
def render(data_file: Path | None, output: Path) -> None:
    """Rebuild the pages from an existing sessions.json, without calling the API.

    `build` already does this at the end of every run. Use `render` when you have
    edited the JSON, or the templates, and want the site regenerated from it.
    """
    source = data_file or output / DATA_FILE
    if not source.exists():
        raise click.ClickException(f"No {source}. Run `ccindex build` first.")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise click.ClickException(f"{source} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict) or "sessions" not in payload:
        raise click.ClickException(f"{source} has no top-level 'sessions' list.")

    index_path = render_pages(payload, output)
    console.print(
        f"[green]Wrote[/] {index_path} — {len(payload['sessions'])} session(s) from {source}."
    )


# -- serve ------------------------------------------------------------------


@click.command()
@click.option("-o", "--output", type=click.Path(path_type=Path), default="dist",
              show_default=True, help="Directory to serve.")
@click.option("-p", "--port", type=int, default=8000, show_default=True)
@click.option("--open", "open_browser", is_flag=True, help="Open a browser at the site.")
def serve(output: Path, port: int, open_browser: bool) -> None:
    """Serve a built site locally.

    The pages read sessions.json over HTTP, which browsers will not do from a
    file:// URL - so opening dist/index.html directly shows an empty page.
    """
    if not (output / "index.html").exists():
        raise click.ClickException(f"No index.html in {output}. Run `ccindex build` first.")
    _serve(output, port, open_browser)


# -- deploy -----------------------------------------------------------------

_DEPLOY = {
    "cloudflare": ["npx", "--yes", "wrangler@latest", "pages", "deploy", "{dir}"],
    "vercel": ["npx", "--yes", "vercel@latest", "deploy", "{dir}", "--prod", "--yes"],
    "netlify": ["npx", "--yes", "netlify-cli@latest", "deploy", "--dir", "{dir}", "--prod"],
    "s3": ["aws", "s3", "sync", "{dir}", "{target}", "--delete"],
    "surge": ["npx", "--yes", "surge@latest", "{dir}"],
}


@click.command()
@click.argument("host", type=click.Choice(sorted(_DEPLOY)))
@click.option("-o", "--output", type=click.Path(path_type=Path), default="dist", show_default=True,
              help="Directory to upload.")
@click.option("--target", default=None,
              help="Destination, e.g. s3://my-bucket for the s3 host.")
@click.option("--project", default=None, help="Project name, passed through where supported.")
def deploy(host: str, output: Path, target: str | None, project: str | None) -> None:
    """Upload the built site to a static host.

    Each host shells out to its own CLI, so you authenticate with that tool once
    (`wrangler login`, `vercel login`, `aws configure`) and ccindex just invokes it.
    """
    if not (output / "index.html").exists():
        raise click.ClickException(f"No index.html in {output}. Run `ccindex build` first.")
    if host == "s3" and not target:
        raise click.ClickException("The s3 host needs --target s3://your-bucket.")

    cmd = [part.format(dir=str(output), target=target or "") for part in _DEPLOY[host]]
    if project:
        if host == "cloudflare":
            cmd += ["--project-name", project]
        elif host == "vercel":
            cmd += ["--name", project]

    if shutil.which(cmd[0]) is None:
        raise click.ClickException(
            f"`{cmd[0]}` is not on PATH. Enter the dev shell with `nix develop`, "
            "which provides node (npx) and the AWS CLI."
        )

    console.print(f"[dim]$ {' '.join(cmd)}[/]")
    sys.exit(subprocess.call(cmd))


main.add_command(build)
main.add_command(list_cmd)
main.add_command(unshare)
main.add_command(render)
main.add_command(serve)
main.add_command(deploy)

if __name__ == "__main__":
    main()
