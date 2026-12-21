"""Stony Ln Labs — Auto-discovering FastAPI web hub.

Scans subdirectories from the current working directory (and sibling directories
next to webhub) for projects containing a `webapp.json` manifest, mounts each
ASGI app automatically under `/<slug>/`, and serves a family studio landing page.
"""

from __future__ import annotations

import html
import importlib.util
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
import uvicorn

HERE = Path(__file__).resolve().parent
SKIP_DIRS = {".git", ".venv", "venv", "env", "__pycache__", "node_modules"}
ALLOWED_BANNER_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".svg", ".gif"}


@dataclass
class DiscoveredApp:
    slug: str
    title: str
    description: str
    author: str
    icon: str
    accent: str
    banner_path: Path | None
    directory: Path
    asgi_app: Any


def _sanitize_slug(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip().strip("/")).strip("-").lower()
    return cleaned or re.sub(r"[^a-zA-Z0-9_-]+", "-", fallback.lower()).strip("-") or "app"


def _resolve_banner(app_dir: Path, meta: dict[str, Any]) -> Path | None:
    raw = meta.get("banner") or meta.get("graphic") or meta.get("thumbnail")
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidate = (app_dir / raw.strip()).resolve()
    try:
        if not candidate.is_relative_to(app_dir):
            return None
    except ValueError:
        return None
    if candidate.is_file() and candidate.suffix.lower() in ALLOWED_BANNER_EXTS:
        return candidate
    return None


def _sanitize_accent(raw: Any) -> str:
    if isinstance(raw, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", raw.strip()):
        return raw.strip()
    return "#38bdf8"


def _load_module(unique_name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(unique_name, str(file_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load spec for {file_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[unique_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _candidate_search_roots() -> list[Path]:
    candidates: list[Path] = []
    env_root = os.environ.get("WEBHUB_APPS_DIR")
    if env_root:
        candidates.append(Path(env_root))
    candidates.append(Path.cwd())
    candidates.append(HERE.parent)

    roots: list[Path] = []
    seen: set[Path] = set()
    for p in candidates:
        try:
            resolved = p.resolve()
        except OSError:
            continue
        if resolved.is_dir() and resolved not in seen:
            seen.add(resolved)
            roots.append(resolved)
    return roots


def discover_apps() -> list[DiscoveredApp]:
    apps: list[DiscoveredApp] = []
    seen_dirs: set[Path] = set()
    used_slugs: set[str] = set()

    for root in _candidate_search_roots():
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue

        for child in children:
            if not child.is_dir():
                continue
            if child.name.startswith(".") or child.name in SKIP_DIRS:
                continue
            resolved_child = child.resolve()
            if resolved_child == HERE or resolved_child in seen_dirs:
                continue

            manifest_path = resolved_child / "webapp.json"
            if not manifest_path.is_file():
                continue

            seen_dirs.add(resolved_child)
            try:
                meta = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(meta, dict):
                    continue
                if meta.get("enabled", True) is False:
                    continue

                entry_rel = str(meta.get("entry") or "server.py")
                entry_path = (resolved_child / entry_rel).resolve()
                if not entry_path.is_file():
                    print(f"[webhub] Skipping {child.name}: missing entry {entry_rel}")
                    continue

                slug = _sanitize_slug(str(meta.get("slug") or child.name), child.name)
                if slug in used_slugs:
                    print(f"[webhub] Skipping {child.name}: duplicate slug '{slug}'")
                    continue

                if str(resolved_child) not in sys.path:
                    sys.path.insert(0, str(resolved_child))

                mod_name = f"webhub_app_{slug}_{len(apps)}"
                mod = _load_module(mod_name, entry_path)
                app_attr = str(meta.get("app_attr") or "app")
                sub_app = getattr(mod, app_attr, None)
                if sub_app is None:
                    print(f"[webhub] Skipping {child.name}: '{app_attr}' not found in {entry_rel}")
                    continue

                used_slugs.add(slug)
                banner_path = _resolve_banner(resolved_child, meta)
                apps.append(
                    DiscoveredApp(
                        slug=slug,
                        title=str(meta.get("title") or child.name),
                        description=str(meta.get("description") or ""),
                        author=str(meta.get("author") or "Stony Ln Labs"),
                        icon=str(meta.get("icon") or "🚀"),
                        accent=_sanitize_accent(meta.get("accent")),
                        banner_path=banner_path,
                        directory=resolved_child,
                        asgi_app=sub_app,
                    )
                )
                print(f"[webhub] Mounted '{meta.get('title', child.name)}' -> /{slug}/ ({resolved_child})")
            except Exception as exc:
                print(f"[webhub] Failed to load {child.name}: {exc}")

    return apps


def render_landing_page(apps: list[DiscoveredApp]) -> str:
    count = len(apps)
    count_label = f"{count} Creation{'s' if count != 1 else ''} Online"

    cards_html_parts: list[str] = []
    for app_item in apps:
        slug_esc = html.escape(app_item.slug)
        title_esc = html.escape(app_item.title)
        desc_esc = html.escape(app_item.description or "Interactive web experience.")
        author_esc = html.escape(app_item.author)
        icon_esc = html.escape(app_item.icon)
        accent_esc = html.escape(app_item.accent)
        if app_item.banner_path is not None:
            banner_markup = f"""
              <div class="card-banner">
                <img src="/_hub/banners/{slug_esc}" alt="{title_esc} artwork" loading="lazy" />
                <div class="banner-fade"></div>
                <div class="banner-overlay">
                  <div class="icon-badge" aria-hidden="true">{icon_esc}</div>
                  <div class="status-pill"><span class="pulse-dot"></span>Live</div>
                </div>
              </div>
            """
        else:
            banner_markup = f"""
              <div class="card-top">
                <div class="icon-badge" aria-hidden="true">{icon_esc}</div>
                <div class="status-pill"><span class="pulse-dot"></span>Live</div>
              </div>
            """

        cards_html_parts.append(
            f"""
            <a class="app-card" href="/{slug_esc}/" style="--accent: {accent_esc};">
              <div class="card-glow"></div>
              {banner_markup}
              <div class="card-content">
                <div class="card-body">
                  <h2>{title_esc}</h2>
                  <div class="author-row">
                    <span class="author-chip">by <strong>{author_esc}</strong></span>
                    <span class="route-chip">/{slug_esc}/</span>
                  </div>
                  <p>{desc_esc}</p>
                </div>
                <div class="card-footer">
                  <span class="launch-text">Launch Creation</span>
                  <span class="launch-arrow" aria-hidden="true">→</span>
                </div>
              </div>
            </a>
            """
        )

    cards_markup = (
        "\n".join(cards_html_parts)
        if cards_html_parts
        else '<div class="empty-state">No web apps with a <code>webapp.json</code> manifest were found in this directory.</div>'
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="google-site-verification" content="AnlA6vzDW6G1EEuG89iTLGpsJLrFL2f9xWguS0PoGNI" />
  <title>Stony Ln Labs — Family Web Creations</title>
  <style>
    :root {{
      --bg-0: #060b14;
      --bg-1: #0c1626;
      --card-bg: rgba(15, 25, 42, 0.72);
      --card-border: rgba(148, 163, 184, 0.16);
      --text-main: #f1f5f9;
      --text-muted: #94a3b8;
    }}

    * {{
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }}

    html, body {{
      min-height: 100%;
      font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
      color: var(--text-main);
      background: linear-gradient(155deg, var(--bg-0) 0%, var(--bg-1) 55%, #09131e 100%);
      overflow-x: hidden;
    }}

    /* Subtle animated studio backdrop */
    .backdrop {{
      position: fixed;
      inset: 0;
      pointer-events: none;
      z-index: 0;
      overflow: hidden;
    }}

    .grid-overlay {{
      position: absolute;
      inset: 0;
      background-image: radial-gradient(rgba(148, 163, 184, 0.14) 1px, transparent 1px);
      background-size: 28px 28px;
      mask-image: radial-gradient(circle at 50% 35%, black 35%, transparent 85%);
      -webkit-mask-image: radial-gradient(circle at 50% 35%, black 35%, transparent 85%);
    }}

    .orb {{
      position: absolute;
      border-radius: 50%;
      filter: blur(95px);
      opacity: 0.30;
      animation: drift 16s ease-in-out infinite alternate;
    }}

    .orb-1 {{
      width: 440px;
      height: 440px;
      background: #22c55e;
      top: -120px;
      left: -80px;
    }}

    .orb-2 {{
      width: 480px;
      height: 480px;
      background: #38bdf8;
      top: 18%;
      right: -140px;
      animation-delay: -5s;
    }}

    .orb-3 {{
      width: 360px;
      height: 360px;
      background: #818cf8;
      bottom: -110px;
      left: 32%;
      opacity: 0.22;
      animation-delay: -9s;
    }}

    @keyframes drift {{
      from {{ transform: translate(0, 0) scale(1); }}
      to {{ transform: translate(28px, -24px) scale(1.08); }}
    }}

    .page {{
      position: relative;
      z-index: 1;
      max-width: 1060px;
      margin: 0 auto;
      padding: 54px 24px 40px;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }}

    .hero {{
      text-align: center;
      margin-bottom: 48px;
    }}

    .brand-mark {{
      display: inline-flex;
      align-items: center;
      gap: 10px;
      padding: 7px 15px;
      border-radius: 999px;
      background: rgba(15, 23, 42, 0.78);
      border: 1px solid rgba(148, 163, 184, 0.22);
      color: #cbd5e1;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.1em;
      text-transform: uppercase;
      margin-bottom: 20px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
    }}

    .hero-logo-row {{
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 16px;
      margin-bottom: 14px;
    }}

    .lab-emblem {{
      width: 54px;
      height: 54px;
      border-radius: 16px;
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.22), rgba(34, 197, 94, 0.22));
      border: 1px solid rgba(148, 163, 184, 0.28);
      display: grid;
      place-items: center;
      box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
    }}

    h1 {{
      font-size: clamp(2.2rem, 5vw, 3.5rem);
      font-weight: 900;
      letter-spacing: -0.03em;
      background: linear-gradient(120deg, #ffffff 10%, #a5f3fc 52%, #86efac 92%);
      -webkit-background-clip: text;
      background-clip: text;
      color: transparent;
    }}

    .subtitle {{
      max-width: 580px;
      margin: 0 auto 18px;
      font-size: 16px;
      line-height: 1.6;
      color: var(--text-muted);
    }}

    .live-summary {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 13px;
      font-weight: 600;
      color: #a7f3d0;
      background: rgba(16, 185, 129, 0.10);
      border: 1px solid rgba(52, 211, 153, 0.28);
      padding: 5px 14px;
      border-radius: 999px;
    }}

    .pulse-dot {{
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: #4ade80;
      box-shadow: 0 0 10px #4ade80;
      display: inline-block;
    }}

    /* Cards Grid */
    .apps-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
      gap: 24px;
      flex: 1;
      align-content: start;
    }}

    .app-card {{
      position: relative;
      display: flex;
      flex-direction: column;
      text-decoration: none;
      color: inherit;
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 22px;
      padding: 0;
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      box-shadow: 0 18px 45px rgba(0, 0, 0, 0.36);
      overflow: hidden;
      transition: transform 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease;
    }}

    .app-card::before {{
      content: "";
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      height: 3px;
      background: var(--accent);
      opacity: 0.88;
      z-index: 3;
    }}

    .card-glow {{
      position: absolute;
      inset: 0;
      background: radial-gradient(circle at 20% 0%, color-mix(in srgb, var(--accent) 18%, transparent), transparent 62%);
      opacity: 0.65;
      pointer-events: none;
      transition: opacity 0.2s ease;
      z-index: 2;
    }}

    .app-card:hover {{
      transform: translateY(-5px);
      border-color: color-mix(in srgb, var(--accent) 55%, rgba(255, 255, 255, 0.2));
      box-shadow: 0 24px 55px rgba(0, 0, 0, 0.5), 0 0 28px color-mix(in srgb, var(--accent) 18%, transparent);
    }}

    .app-card:hover .card-glow {{
      opacity: 1;
    }}

    .card-banner {{
      position: relative;
      height: 200px;
      overflow: hidden;
      background: #0a1220;
    }}

    .card-banner img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center;
      display: block;
      transition: transform 0.35s ease;
    }}

    .app-card:hover .card-banner img {{
      transform: scale(1.045);
    }}

    .banner-fade {{
      position: absolute;
      inset: 0;
      background: linear-gradient(
        to bottom,
        rgba(8, 15, 28, 0.15) 0%,
        rgba(8, 15, 28, 0.18) 45%,
        rgba(13, 22, 38, 0.94) 100%
      );
      pointer-events: none;
    }}

    .banner-overlay {{
      position: absolute;
      inset: 14px 18px 12px;
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      z-index: 2;
    }}

    .banner-overlay .status-pill {{
      align-self: flex-start;
      background: rgba(10, 20, 32, 0.78);
      backdrop-filter: blur(8px);
    }}

    .card-top {{
      position: relative;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 24px 26px 0;
    }}

    .card-content {{
      position: relative;
      display: flex;
      flex-direction: column;
      flex: 1;
      padding: 18px 26px 24px;
      z-index: 2;
    }}

    .icon-badge {{
      width: 60px;
      height: 60px;
      border-radius: 18px;
      display: grid;
      place-items: center;
      font-size: 32px;
      background: color-mix(in srgb, var(--accent) 16%, rgba(15, 23, 42, 0.9));
      border: 1px solid color-mix(in srgb, var(--accent) 42%, transparent);
      box-shadow: 0 8px 20px rgba(0, 0, 0, 0.28);
    }}

    .status-pill {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: #bbf7d0;
      background: rgba(34, 197, 94, 0.14);
      border: 1px solid rgba(74, 222, 128, 0.28);
      padding: 4px 10px;
      border-radius: 999px;
    }}

    .card-body {{
      position: relative;
      flex: 1;
    }}

    .card-body h2 {{
      font-size: 23px;
      font-weight: 800;
      color: #ffffff;
      margin-bottom: 8px;
      letter-spacing: -0.01em;
    }}

    .author-row {{
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      margin-bottom: 12px;
    }}

    .author-chip {{
      font-size: 12px;
      color: #e2e8f0;
      background: rgba(255, 255, 255, 0.07);
      border: 1px solid rgba(255, 255, 255, 0.10);
      padding: 3px 10px;
      border-radius: 999px;
    }}

    .route-chip {{
      font-size: 12px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      color: #cbd5e1;
      opacity: 0.8;
    }}

    .card-body p {{
      font-size: 14.5px;
      line-height: 1.58;
      color: #cbd5e1;
      margin-bottom: 22px;
    }}

    .card-footer {{
      position: relative;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding-top: 14px;
      border-top: 1px solid rgba(148, 163, 184, 0.14);
      font-size: 14px;
      font-weight: 700;
      color: var(--accent);
    }}

    .launch-arrow {{
      font-size: 18px;
      transition: transform 0.18s ease;
    }}

    .app-card:hover .launch-arrow {{
      transform: translateX(5px);
    }}

    .empty-state {{
      grid-column: 1 / -1;
      text-align: center;
      padding: 36px;
      background: var(--card-bg);
      border: 1px dashed var(--card-border);
      border-radius: 18px;
      color: var(--text-muted);
    }}

    footer {{
      margin-top: 44px;
      padding-top: 20px;
      border-top: 1px solid rgba(148, 163, 184, 0.12);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      font-size: 13px;
      color: #64748b;
    }}

    footer a {{
      color: #94a3b8;
      text-decoration: none;
    }}

    footer a:hover {{
      color: #e2e8f0;
    }}

    @media (max-width: 540px) {{
      .page {{ padding: 34px 16px 28px; }}
      .card-banner {{ height: 170px; }}
      .card-content {{ padding: 16px 20px 20px; }}
    }}
  </style>
</head>
<body>
  <div class="backdrop">
    <div class="grid-overlay"></div>
    <div class="orb orb-1"></div>
    <div class="orb orb-2"></div>
    <div class="orb orb-3"></div>
  </div>

  <main class="page">
    <header class="hero">
      <div class="brand-mark">Family Web Studio &bull; Est. 2026</div>
      <div class="hero-logo-row">
        <div class="lab-emblem" aria-hidden="true">
          <svg width="30" height="30" viewBox="0 0 32 32" fill="none">
            <path d="M12 4h8M14 4v7.2l-6.6 11.4A3.5 3.5 0 0 0 10.4 28h11.2a3.5 3.5 0 0 0 3-5.4L18 11.2V4" stroke="#67e8f9" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
            <path d="M9.5 21h13" stroke="#4ade80" stroke-width="2.2" stroke-linecap="round"/>
            <circle cx="14" cy="24.2" r="1.3" fill="#4ade80"/>
            <circle cx="18.5" cy="23.5" r="1.1" fill="#a78bfa"/>
          </svg>
        </div>
        <h1>Stony Ln Labs</h1>
      </div>
      <p class="subtitle">
        Handcrafted games, brain trainers, and weekend software experiments built by the Peev family.
      </p>
      <div class="live-summary">
        <span class="pulse-dot"></span>
        <span>{html.escape(count_label)}</span>
      </div>
    </header>

    <section class="apps-grid" aria-label="Available Web Applications">
      {cards_markup}
    </section>

    <footer>
      <span>Stony Ln Labs &bull; Self-hosted Python Hub</span>
      <span><a href="/api/apps">Apps Manifest (JSON)</a></span>
    </footer>
  </main>
</body>
</html>"""


def create_hub() -> tuple[FastAPI, list[DiscoveredApp]]:
    hub_app = FastAPI(title="Stony Ln Labs")
    apps = discover_apps()

    @hub_app.get("/", response_class=HTMLResponse)
    async def landing_page():
        return HTMLResponse(
            render_landing_page(apps),
            headers={"Cache-Control": "no-store"},
        )

    @hub_app.get("/api/health")
    async def health():
        return {"status": "ok", "studio": "Stony Ln Labs", "apps_count": len(apps)}

    @hub_app.get("/api/apps")
    async def list_apps():
        return JSONResponse(
            {
                "studio": "Stony Ln Labs",
                "apps": [
                    {
                        "slug": a.slug,
                        "url": f"/{a.slug}/",
                        "title": a.title,
                        "description": a.description,
                        "author": a.author,
                        "icon": a.icon,
                        "banner_url": f"/_hub/banners/{a.slug}" if a.banner_path else None,
                        "accent": a.accent,
                    }
                    for a in apps
                ],
            },
            headers={"Cache-Control": "no-store"},
        )

    for item in apps:
        slug = item.slug

        if item.banner_path is not None:
            banner_file = item.banner_path

            async def _serve_banner(path: Path = banner_file):
                return FileResponse(str(path))

            hub_app.add_api_route(f"/_hub/banners/{slug}", _serve_banner, methods=["GET"])

        async def _redirect_to_slash(request: Request, target_slug: str = slug):
            qs = request.url.query
            dest = f"/{target_slug}/" + (f"?{qs}" if qs else "")
            return RedirectResponse(dest)

        hub_app.add_api_route(f"/{slug}", _redirect_to_slash, methods=["GET"])
        hub_app.mount(f"/{slug}", item.asgi_app)

    return hub_app, apps


app, DISCOVERED_APPS = create_hub()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
