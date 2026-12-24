"""A read-only client for Render's public REST API (https://api-docs.render.com).

Only GET is ever sent, and only to Render's own fixed address. The API key lives in the session
object for the length of one scan; it is never logged, written or put in an error message."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import requests

BASE_URL = "https://api.render.com/v1"
_PAGE = 100
_MAX_PAGES = 100
_TIMEOUT_S = 20
_MAX_RETRIES = 4
_MAX_WAIT_S = 30.0


class RenderError(Exception):
    """Render could not be read. The message is safe to show and never holds the key."""


class RenderForbidden(RenderError):
    """The key may not read this particular thing (a scan gap, not a failed scan)."""


class RenderConnection:
    def __init__(
        self,
        api_key: str,
        *,
        session: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._session = session if session is not None else requests.Session()
        self._headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self._sleep = sleep
        self.owner_id = ""
        self.owner_name = ""

    def __repr__(self) -> str:  # never let a traceback or log print the headers
        return f"RenderConnection(owner_id={self.owner_id!r})"

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        for attempt in range(_MAX_RETRIES + 1):
            try:
                response = self._session.get(
                    BASE_URL + path,
                    params=params or {},
                    headers=self._headers,
                    timeout=_TIMEOUT_S,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                raise RenderError(f"Could not reach Render ({type(exc).__name__}).") from None
            if response.status_code != 429 or attempt == _MAX_RETRIES:
                break
            self._sleep(_retry_after(response, attempt))
        status = response.status_code
        if status == 401:
            raise RenderError("Render did not accept that API key. Check it was copied in full.")
        if status == 403:
            raise RenderForbidden(f"The API key may not read {path.split('/')[1]}.")
        if status == 429:
            raise RenderError("Render is limiting requests right now. Try again in a minute.")
        if status != 200:
            raise RenderError(f"Render answered with an error ({status}).")
        try:
            return response.json()
        except ValueError:
            raise RenderError("Render sent an answer that could not be read.") from None

    def pages(self, path: str, wrapper: str, params: dict[str, Any] | None = None) -> list[Any]:
        """Every item of a list endpoint: `[{wrapper: {...}, "cursor": "..."}, ...]`."""
        items: list[Any] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            query = {**(params or {}), "limit": _PAGE}
            if cursor:
                query["cursor"] = cursor
            page = self.get(path, query)
            items.extend(entry[wrapper] for entry in page)
            following = page[-1].get("cursor") if page else None
            if len(page) < _PAGE or not following or following == cursor:
                return items
            cursor = following
        raise RenderError(f"Render returned too many pages of {wrapper}.")


def _retry_after(response: Any, attempt: int) -> float:
    try:
        wait = float(response.headers.get("Retry-After", ""))
    except ValueError:
        wait = float(2**attempt)
    return min(max(wait, 0.5), _MAX_WAIT_S)


def connect(
    api_key: str, workspace: str | None = None, *, session: Any = None, sleep: Any = time.sleep
) -> RenderConnection:
    """Check the key and settle which Render workspace is scanned."""
    connection = RenderConnection(api_key, session=session, sleep=sleep)
    owners = connection.pages("/owners", "owner")
    if workspace:
        owners = [o for o in owners if workspace in (o["id"], o["name"])]
        if not owners:
            raise RenderError(f"The API key cannot see a workspace called {workspace!r}.")
    if not owners:
        raise RenderError("The API key cannot see any Render workspace.")
    if len(owners) > 1:
        names = ", ".join(sorted(f"{o['name']} ({o['id']})" for o in owners))
        raise RenderError(f"This key can see several workspaces; name the one to scan: {names}")
    connection.owner_id, connection.owner_name = owners[0]["id"], owners[0]["name"]
    return connection
