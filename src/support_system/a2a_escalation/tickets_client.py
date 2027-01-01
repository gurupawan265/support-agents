"""HTTP client for the escalation service's staff ticket API (the UI never opens tickets.sqlite)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx


class TicketServiceError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class TicketServiceClient:
    def __init__(self, *, base_url: str, s2s_token: str, transport: Any = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {s2s_token}"}
        self._transport = transport

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, headers=self._headers, timeout=10.0, transport=self._transport
            ) as client:
                res = await client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise TicketServiceError(503, "The escalation service is unavailable.") from exc
        if res.status_code in (400, 409):
            try:
                body = res.json()
                detail = body.get("detail") if isinstance(body, dict) else None
            except ValueError:
                detail = None
            raise TicketServiceError(
                res.status_code,
                str(detail) if detail else "The ticket request could not be completed.",
            )
        if res.status_code != 200:
            raise TicketServiceError(502, "The escalation service returned an error.")
        return res.json()

    async def list_tickets(self, status: str = "open") -> list[dict[str, Any]]:
        return (await self._request("GET", "/tickets", params={"status": status}))["tickets"]

    async def close_ticket(self, ticket_id: str, *, closed_by: str, resolution_note: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/tickets/{quote(ticket_id, safe='')}/close",
            json={"closed_by": closed_by, "resolution_note": resolution_note},
        )
