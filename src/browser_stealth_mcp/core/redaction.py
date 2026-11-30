"""Санитаризация URL, текста и типов ошибок перед сохранением событий."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

_SENSITIVE_FIELD_PATTERN = (
    "(?:[a-z0-9]+[_-])*(?:password|passwd|pwd|access[_-]?token|refresh[_-]?token|"
    "auth[_-]?token|token|api[_-]?key|client[_-]?secret|secret)"
)
_ASSIGNMENT_RE = re.compile(
    rf"""
    (?P<prefix>
        (?P<quote>["']?)
        (?P<key>{_SENSITIVE_FIELD_PATTERN})
        (?P=quote)
        \s*(?:=|:)\s*
    )
    (?P<value>
        "(?:\\.|[^"\\])*"
        | '(?:\\.|[^'\\])*'
        | [^\s,;&}}\]]+
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)
_MASK = "***"


def safe_url(value: str | None) -> str | None:
    """Удаляет из URL пользовательские данные, query и fragment.

    Args:
        value: Исходный URL или None.

    Returns:
        URL без userinfo, query и fragment либо None. Для некорректного URL
        выполняется консервативное удаление authority с сохранением пути.
    """
    if value is None:
        return None
    candidate = value.strip()
    without_suffix = candidate.split("#", 1)[0].split("?", 1)[0]
    try:
        parts = urlsplit(without_suffix)
    except ValueError:
        return _remove_authority_fallback(without_suffix)
    authority = parts.netloc.rpartition("@")[2]
    return urlunsplit((parts.scheme, authority, parts.path, "", ""))


def redact_text(value: str) -> str:
    """Маскирует значения очевидных присваиваний паролей и токенов.

    Распознаются ключи password/passwd/pwd, token, api_key/apikey/api-key и
    secret, включая варианты с префиксами и регистром. Кавычки вокруг значения
    сохраняются, само значение заменяется на `***`.

    Args:
        value: Текст, который может содержать чувствительные присваивания.

    Returns:
        Текст с замаскированными значениями чувствительных ключей.
    """

    def _replace(match: re.Match[str]) -> str:
        prefix = match.group("prefix")
        masked_value = match.group("value")
        if (
            len(masked_value) >= 2
            and masked_value[0] in {"'", '"'}
            and masked_value[-1] == masked_value[0]
        ):
            return f"{prefix}{masked_value[0]}{_MASK}{masked_value[-1]}"
        return f"{prefix}{_MASK}"

    return _ASSIGNMENT_RE.sub(_replace, value)


def safe_error_type(exc: BaseException) -> str:
    """Возвращает только имя класса исключения без текста сообщения.

    Args:
        exc: Исключение, для которого требуется безопасный тип ошибки.

    Returns:
        Имя класса исключения.
    """
    return type(exc).__name__


def _remove_authority_fallback(value: str) -> str:
    """Удаляет authority из URL, который не удалось разобрать стандартным парсером."""
    if value.startswith("//"):
        prefix = "//"
        remainder = value[2:]
    elif "://" in value:
        scheme, remainder = value.split("://", 1)
        prefix = f"{scheme}://"
    else:
        return value
    authority, separator, path = remainder.partition("/")
    authority = authority.rpartition("@")[2]
    return f"{prefix}{authority}{separator}{path}"


__all__ = ["redact_text", "safe_error_type", "safe_url"]
