# Stony Ln Labs — Web Hub

Auto-discovering FastAPI hub that scans subdirectories (both from the current working directory and sibling directories) for web apps containing a `webapp.json` manifest, mounts each under `/<slug>/`, and renders the **Stony Ln Labs** landing page.

## Adding a New Web App

1. Place your project folder next to `webhub` (e.g. `~/apps/my-app/`) or run `hub.py` from the parent directory containing your project folders.
2. Add a `webapp.json` manifest in the project's root:
   ```json
   {
     "slug": "myapp",
     "title": "My Cool App",
     "description": "What this creation does.",
     "author": "Your Name",
     "icon": "✨",
     "banner": "card_banner.jpg",
     "accent": "#a855f7",
     "entry": "server.py",
     "app_attr": "app"
   }
   ```
3. Ensure your entry module exposes an ASGI/FastAPI `app` and uses relative URLs (`static/...`, `api/...`) so it works under `/<slug>/`.
4. Restart `webhub` — your app appears automatically!

## Running

Create `.venv` with `uv` (include `--all-extras` so `webhub` can run all discovered apps such as `atelier`, `gobo-and-gel`, and `hearth` in the same environment):

```bash
uv sync --all-extras
uv run python hub.py
# Or on a custom port:
PORT=8080 uv run python hub.py
```
