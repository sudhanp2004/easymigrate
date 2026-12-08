"""Serves the built web app (frontend/dist) from the same address as the API.

One address for both keeps the session cookies first-party, which browsers that block
cross-site cookies (Safari, Firefox) require. Unknown paths get index.html: the app's own
router shows the right page.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

CSP = (
    "default-src 'self'; connect-src 'self'; img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; font-src 'self'; script-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
_PAGE_HEADERS = {
    "Content-Security-Policy": CSP,
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cache-Control": "no-cache",
}
_ASSET_HEADERS = {**_PAGE_HEADERS, "Cache-Control": "public, max-age=31536000, immutable"}


def install(app: FastAPI, static_dir: Path) -> None:
    """Register last: the API's own routes are matched first."""
    root = static_dir.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def site(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            hashed = candidate.parent.name == "assets"
            return FileResponse(candidate, headers=_ASSET_HEADERS if hashed else _PAGE_HEADERS)
        return FileResponse(index, headers=_PAGE_HEADERS)
