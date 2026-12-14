"""Error types for the converse package.

Only the package’s explicitly safe errors are forwarded to session clients.
"""


class ConverseError(Exception):
    """Base error for converse operations."""

    code = "converse_error"

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)

    def __str__(self) -> str:
        return self.message


class InvalidInput(ConverseError):
    """Input is invalid or malformed."""

    code = "invalid_input"


class EngineFailed(ConverseError):
    """An engine failed to produce output."""

    code = "engine_failed"

class _SafeInvalidInput(InvalidInput):
    """Package-generated invalid input message safe for session clients."""


class _SafeEngineFailed(EngineFailed):
    """Package-generated engine failure message safe for session clients."""
