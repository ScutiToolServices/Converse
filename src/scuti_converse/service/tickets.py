"""Radom ticket generation for client authentication.

Tickets are single-use, expire after 30 s, and a bounded number is held in memory. The token is safe to log for debugging,
but never sent back to the client (the socket is private to the browser or a program that computed the ticket).
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Deque


TICKET_TTL_S = 30.0
MAX_TICKETS = 1000


class TicketStore:
    """In-memory ticket store: each ticket is a (value, expiry_s) pair kept for a short time."""

    def __init__(self) -> None:
        self._tickets: Deque[tuple[str, float]] = deque()
        self._tickets_lock = asyncio.Lock()

    def create(self) -> str:
        """Generate a random ticket string.

        The token is safe to log for debugging but never sent back to the client.
        """
        import secrets
        value = secrets.token_urlsafe(32)
        expiry = time.time() + TICKET_TTL_S
        async with self._tickets_lock:
            self._tickets.append((value, expiry))
            if len(self._tickets) > MAX_TICKETS:
                self._tickets.popleft()
        return value

    async def consume(self, ticket: str) -> bool:
        """Check if ticket is valid and consume it. Returns True if consumed, False if invalid or expired."""
        now = time.time()
        async with self._tickets_lock:
            # Remove all expired tickets first.
            while self._tickets and self._tickets[0][1] < now:
                self._tickets.popleft()
            for i, (value, expiry) in enumerate(self._tickets):
                if value == ticket:
                    # Remove and consume.
                    self._tickets.rotate(-i)
                    self._tickets.popleft()
                    return True
        return False

    async def sweep(self) -> None:
        """Remove all expired tickets (called periodically, e.g., every minute)."""
        now = time.time()
        async with self._tickets_lock:
            removed = len(self._tickets)
            while self._tickets and self._tickets[0][1] < now:
                self._tickets.popleft()
            if removed:
                await asyncio.sleep(max(0.1, TICKET_TTL_S - (now - (self._tickets[-1][1] if self._tickets else now))))
