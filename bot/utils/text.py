"""Text helpers."""


def normalize(value: str) -> str:
    """Key for case-insensitive comparison in any alphabet."""
    return " ".join(value.split()).casefold()


def truncate_utf16(value: str, limit: int) -> str:
    """Telegram measures text length in UTF-16 code units."""
    encoded = value.encode("utf-16-le")
    if len(encoded) <= limit * 2:
        return value
    return encoded[: (limit - 1) * 2].decode("utf-16-le", errors="ignore") + "…"
