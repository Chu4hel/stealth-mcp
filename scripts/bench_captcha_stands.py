"""Прогон видимого браузера по публичным стендам капчи.

Проверяет, хватает ли функциональности MCP, чтобы заметить внезапный челлендж,
определить его тип и снять состояние страницы. Скрипт ничего не взламывает:
он только фиксирует, что именно видит агент на демонстрационных страницах.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from chutils.fs import atomic_write

from browser_stealth_mcp.browser.factory import create_adapter
from browser_stealth_mcp.config.settings import Settings

OUT = Path(__file__).resolve().parent.parent / ".demo-out"

STANDS: list[tuple[str, str]] = [
    ("geetest", "https://www.geetest.com/en/demo"),
    ("hcaptcha", "https://accounts.hcaptcha.com/demo"),
    ("turnstile", "https://demo.turnstile.workers.dev/"),
    ("2captcha", "https://2captcha.com/demo"),
    ("botdetect", "https://captcha.com/demos/features/captcha-demo.aspx"),
    ("ajcaptcha", "https://ajcaptcha.beliefteam.cn/captcha-demo/"),
]

PROBE = """
() => {
  const iframes = Array.from(document.querySelectorAll('iframe')).map(f => f.src || '(no src)');
  const map = {
    geetest: '[class*="geetest"]',
    hcaptcha: 'iframe[src*="hcaptcha"], [data-hcaptcha-widget-id]',
    turnstile: 'iframe[src*="challenges.cloudflare.com"], .cf-turnstile',
    recaptcha: 'iframe[src*="recaptcha"], .g-recaptcha',
    botdetect: '.BDC_CaptchaImageDiv, img[src*="CaptchaImage"]',
    ajcaptcha: '.captcha-body, .verify-move-block'
  };
  const known = {};
  for (const [k, sel] of Object.entries(map)) {
    try { known[k] = document.querySelectorAll(sel).length; } catch (e) { known[k] = -1; }
  }
  const pick = sel => {
    const el = document.querySelector(sel);
    return el ? (el.value || '') : '';
  };
  return {
    iframes: iframes,
    known: known,
    tokens: {
      turnstile: pick('input[name="cf-turnstile-response"]'),
      hcaptcha: pick('[name="h-captcha-response"]')
    },
    bodyChars: (document.body ? document.body.innerText.length : 0)
  };
}
"""


async def probe(adapter: Any) -> dict[str, Any]:
    """Снимает разметку страницы одним запросом.

    Args:
        adapter: адаптер браузера с разрешённым ``evaluate``.

    Returns:
        Словарь с найденными виджетами и токенами.
    """
    result = await adapter.evaluate(PROBE)
    return result if isinstance(result, dict) else {"raw": result}


async def main() -> None:
    """Прогоняет все стенды и сохраняет отчёт в ``.demo-out``."""
    OUT.mkdir(exist_ok=True)
    settings = Settings(
        headless=False,
        browser_channel="chrome",
        locale="ru-RU",
        timezone_id="Europe/Moscow",
        allow_evaluate=True,
        screenshot_dir=OUT,
        state_dir=OUT / "state",
    )
    adapter = create_adapter(settings)
    report: list[dict[str, Any]] = []
    try:
        await adapter.launch()
        print("browser-stealth:", __import__("browser_stealth").__version__)
        for name, url in STANDS:
            entry: dict[str, Any] = {"stand": name, "url": url}
            try:
                await adapter.navigate(url, wait_until="load")
                await asyncio.sleep(6)
                kind = await adapter.page_kind()
                entry["page_kind"] = kind.get("page_kind")
                entry["markers"] = kind.get("markers")
                entry["title"] = kind.get("title")
                entry["probe"] = await probe(adapter)
                if name == "turnstile":
                    await asyncio.sleep(10)
                    entry["probe_late"] = await probe(adapter)
                shot = await adapter.screenshot(full_page=False, image_format="png")
                entry["screenshot"] = str(shot.path)
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
            report.append(entry)
            print(f"\n=== {name} ===")
            print(json.dumps(entry, ensure_ascii=False, indent=2))
    finally:
        await adapter.close()
    target = OUT / "captcha-stands.json"
    atomic_write(target, json.dumps(report, ensure_ascii=False, indent=2))
    print("\nREPORT:", target)


if __name__ == "__main__":
    asyncio.run(main())
