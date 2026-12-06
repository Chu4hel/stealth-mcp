"""Фиксированный JavaScript извлечения данных по декларативной схеме.

Скрипт не зависит от модели: модель передаёт только данные (селекторы и типы),
поэтому инструмент работает без включателя произвольного JavaScript.
"""

from __future__ import annotations

from typing import Any

from browser_stealth_mcp.core.extract_models import ExtractSpec

EXTRACT_SCRIPT = """(root) => {
  const norm = (value) => (value == null ? '' : String(value).replace(/\\s+/g, ' ').trim());
  const text = (el) => norm(el.innerText !== undefined ? el.innerText : el.textContent);
  const read = (el, spec) => {
    if (!el) return null;
    if (spec.type === 'bool') return true;
    if (spec.type === 'attr') return el.getAttribute(spec.attr);
    if (spec.type === 'href') return el.href || el.getAttribute('href');
    if (spec.type === 'src') return el.currentSrc || el.src || el.getAttribute('src');
    return text(el);
  };
  const pick = (scope, spec) => {
    const nodes = spec.selector ? Array.from(scope.querySelectorAll(spec.selector)) : [scope];
    const values = nodes.map((el) => read(el, spec));
    if (spec.all) return values.filter((value) => value !== null && value !== '');
    const first = values.find((value) => value !== null && value !== '');
    return first === undefined ? null : first;
  };
  const roots = root.item
    ? Array.from(document.querySelectorAll(root.item))
    : [document.documentElement];
  const items = roots.slice(0, root.limit).map((scope) => {
    const record = {};
    for (const name of Object.keys(root.fields)) record[name] = pick(scope, root.fields[name]);
    return record;
  });
  return {
    url: location.href,
    title: document.title,
    locale: norm(document.documentElement.getAttribute('lang')),
    matched: roots.length,
    items: items
  };
}"""


def build_arguments(spec: ExtractSpec) -> dict[str, Any]:
    """Собирает аргументы фиксированного скрипта из схемы.

    Args:
        spec: Проверенная схема извлечения.

    Returns:
        Сериализуемые аргументы: селектор записи, лимит и поля.
    """
    return {
        "item": spec.item,
        "limit": spec.limit,
        "fields": {
            name: {
                "selector": field.selector,
                "type": field.type,
                "attr": field.attr,
                "all": field.all,
            }
            for name, field in spec.fields.items()
        },
    }


__all__ = ["EXTRACT_SCRIPT", "build_arguments"]
