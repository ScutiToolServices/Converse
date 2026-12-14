"""Single-use tickets, because a browser cannot put a token on a WebSocket."""
from __future__ import annotations

import secrets
import time

TTL_S = 30.0
MAX_TICKETS = 1000


class TicketStore:
    """In memory and bounded; used only from the event loop, so it needs no lock."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._tickets: dict[str, tuple[str, float]] = {}

    def create(self, owner: str) -> str:
        while len(self._tickets) >= MAX_TICKETS:
            del self._tickets[next(iter(self._tickets))]
        ticket = secrets.token_urlsafe(32)
        self._tickets[ticket] = (owner, self._clock() + TTL_S)
        return ticket

    def consume(self, ticket: str) -> str | None:
        """The owner the ticket was made for, once; None when unknown, used or expired."""
        owner, expires = self._tickets.pop(ticket, ("", 0.0))
        return owner if owner and expires > self._clock() else None
