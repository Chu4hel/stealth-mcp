"""Обработка JavaScript-диалогов для бэкенда nodriver."""

from __future__ import annotations

import asyncio
from typing import Any

from nodriver import cdp
from nodriver.core.tab import Tab


class NodriverDialogsMixin:
    """Перехват `JavascriptDialogOpening` и решение по диалогу."""

    _dialog_choices: dict[int, Any]
    _dialog_pages: set[int]

    def _reset_dialogs(self) -> None:
        """Сбрасывает состояние обработки диалогов."""
        self._dialog_choices = {}
        self._dialog_pages = set()

    def attach_dialogs(self, page: Any, choice: Any) -> None:
        """Включает обработку JavaScript-диалогов.

        Args:
            page: вкладка браузера.
            choice: текущее решение по диалогам.
        """
        tab = page
        self._dialog_choices[id(tab)] = choice
        if id(tab) in self._dialog_pages:
            return
        self._dialog_pages.add(id(tab))

        def on_opened(event: Any) -> None:
            asyncio.get_running_loop().create_task(self._handle_dialog(tab, event))

        tab.add_handler(cdp.page.JavascriptDialogOpening, on_opened)

    async def _handle_dialog(self, tab: Tab, event: Any) -> None:
        if self._dialog_choices.get(id(tab)) is None:
            return
        choice = self._dialog_choices[id(tab)]
        action = choice.action or "dismiss"
        prompt = choice.prompt_text if action == "accept" else None
        await tab.send(
            cdp.page.handle_java_script_dialog(accept=action == "accept", prompt_text=prompt)
        )


__all__ = ["NodriverDialogsMixin"]
