"""Контракт браузерного драйвера и его значение-объекты.

Драйвер — это единственное место, где код знает про конкретный движок
(Playwright или nodriver). Адаптер работает с примитивами этого протокола,
поэтому оркестрация, политика URL, реестр вкладок и публичные инструменты
описаны один раз.

DOM-часть протокола намеренно повторяет подмножество API Playwright
(`locator`, `get_by_role`, `wait_for`): для Playwright такие объекты —
родные, для nodriver драйвер предоставляет совместимые обёртки.

Типы вынесены в соседние модули (`driver_types`, `driver_locators`,
`driver_dialogs`) и реэкспортируются здесь, чтобы импорты `browser.driver`
оставались прежними.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.driver_dialogs import DialogAction, DialogChoice, DriverDownload
from browser_stealth_mcp.browser.driver_locators import LocatorContext, LocatorHandle
from browser_stealth_mcp.browser.driver_types import (
    Button,
    DriverState,
    FrameHandle,
    FrameInfo,
    ScreenshotSource,
    TabHandle,
)
from browser_stealth_mcp.core.contracts import VisionRegion

Clip = tuple[float, float, float, float]


class BrowserDriver(Protocol):
    """Примитивы одного браузерного движка."""

    async def launch(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        """Запускает собственный браузер или подключается к внешнему.

        Args:
            connection_mode: режим подключения или `None` для режима из настроек.
            cdp_endpoint: адрес CDP для подключения к внешнему Chromium.
        """

    async def close(self) -> None:
        """Закрывает браузер, если он принадлежит драйверу."""

    def state(self) -> DriverState:
        """Возвращает текущее состояние подключения.

        Returns:
            Снимок состояния драйвера.
        """

    def ensure_ready(self) -> None:
        """Проверяет, что браузер запущен и контекст доступен."""

    async def new_page(self) -> TabHandle:
        """Создаёт вкладку.

        Returns:
            Дескриптор новой вкладки.
        """

    def on_close(self, page: TabHandle, callback: Callable[[TabHandle], None]) -> None:
        """Подписывается на закрытие вкладки.

        Args:
            page: вкладка браузера.
            callback: обработчик закрытия.
        """

    async def bring_to_front(self, page: TabHandle) -> None:
        """Активирует вкладку.

        Args:
            page: вкладка браузера.
        """

    async def close_page(self, page: TabHandle) -> None:
        """Закрывает вкладку.

        Args:
            page: вкладка браузера.
        """

    def url(self, page: TabHandle) -> str:
        """Возвращает адрес вкладки.

        Args:
            page: вкладка браузера.

        Returns:
            Текущий URL.
        """

    async def title(self, page: TabHandle) -> str | None:
        """Возвращает заголовок вкладки или None.

        Args:
            page: вкладка браузера.

        Returns:
            Заголовок или `None`.
        """

    async def goto(
        self, page: TabHandle, url: str, *, wait_until: WaitUntil = "domcontentloaded"
    ) -> None:
        """Переходит по адресу.

        Args:
            page: вкладка браузера.
            url: адрес перехода.
            wait_until: условие завершения ожидания загрузки.
        """

    async def go_back(self, page: TabHandle) -> None:
        """Переходит назад в истории.

        Args:
            page: вкладка браузера.
        """

    async def go_forward(self, page: TabHandle) -> None:
        """Переходит вперёд в истории.

        Args:
            page: вкладка браузера.
        """

    async def reload(self, page: TabHandle) -> None:
        """Перезагружает вкладку.

        Args:
            page: вкладка браузера.
        """

    def locator_context(self, page: TabHandle, frame: FrameHandle | None = None) -> LocatorContext:
        """Возвращает контекст поиска для вкладки или активного фрейма.

        Args:
            page: вкладка браузера.
            frame: выбранный фрейм или `None`.

        Returns:
            Контекст поиска элементов.
        """

    def validate_frame(self, page: TabHandle, frame: FrameHandle) -> None:
        """Проверяет, что фрейм принадлежит вкладке и не отсоединён.

        Args:
            page: вкладка браузера.
            frame: проверяемый фрейм.
        """

    async def snapshot(self, page: TabHandle, *, max_nodes: int, text_limit: int) -> dict[str, Any]:
        """Возвращает семантический снимок страницы.

        Args:
            page: вкладка браузера.
            max_nodes: предел числа узлов в снимке.
            text_limit: предел длины текста узла.

        Returns:
            Снимок страницы в виде словаря.
        """

    async def find(
        self,
        page: TabHandle,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Ищет элементы по тексту, роли или селектору.

        Args:
            page: вкладка браузера.
            text: искомый текст.
            role: ARIA-роль.
            selector: CSS-селектор.
            exact: требовать точного совпадения.
            limit: предел числа результатов.

        Returns:
            Список найденных элементов.
        """

    async def extract_text(self, page: TabHandle, *, max_chars: int) -> dict[str, Any]:
        """Извлекает видимый текст страницы.

        Args:
            page: вкладка браузера.
            max_chars: предел длины текста.

        Returns:
            Текст и признак усечения.
        """

    async def content(self, page: TabHandle) -> str:
        """Возвращает HTML-содержимое страницы.

        Args:
            page: вкладка браузера.

        Returns:
            HTML страницы.
        """

    async def evaluate(self, page: TabHandle, script: str, arg: Any = None) -> Any:
        """Выполняет JavaScript на странице.

        Args:
            page: вкладка браузера.
            script: исходный текст JavaScript.
            arg: аргумент, передаваемый в скрипт.

        Returns:
            Результат вычисления.
        """

    async def cookies(
        self,
        page: TabHandle,
        *,
        urls: Sequence[str] | None = None,
    ) -> list[Mapping[str, Any]]:
        """Возвращает cookies контекста.

        Args:
            page: вкладка браузера.
            urls: адреса для фильтра, иначе все cookies контекста.

        Returns:
            Cookies в исходном виде движка.
        """

    async def set_cookies(
        self,
        page: TabHandle,
        cookies: Sequence[Mapping[str, Any]],
    ) -> int:
        """Записывает cookies в контекст.

        Args:
            page: вкладка браузера.
            cookies: cookie с полями name, value, domain или url, path, expires,
                http_only, secure, same_site.

        Returns:
            Количество записанных cookies.
        """

    async def add_init_script(self, page: TabHandle, script: str) -> None:
        """Регистрирует скрипт, выполняемый в каждом новом документе вкладки.

        Args:
            page: вкладка браузера.
            script: исходный текст JavaScript.
        """

    async def screenshot(
        self,
        page: TabHandle,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
        clip: Clip | None = None,
    ) -> bytes:
        """Снимает экран вкладки.

        Args:
            page: вкладка браузера.
            full_page: снимать страницу целиком.
            image_format: формат изображения.
            clip: прямоугольник (x, y, width, height) в координатах документа.

        Returns:
            Байты изображения.
        """

    async def humanized_click(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Button,
    ) -> None:
        """Кликает с траекторией движения указателя.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор цели.
            x: координата X клика.
            y: координата Y клика.
            button: кнопка мыши.
        """

    async def humanized_type(
        self,
        page: TabHandle,
        selector: str,
        text: str,
        *,
        error_rate: float,
        speed_wpm: int,
        paste_threshold: int,
    ) -> None:
        """Вводит текст с человеческой скоростью и опечатками.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор поля.
            text: вводимый текст.
            error_rate: доля опечаток.
            speed_wpm: скорость ввода в словах в минуту.
            paste_threshold: длина текста, при которой вставка предпочтительнее.
        """

    async def humanized_scroll(self, page: TabHandle, x: int, y: int) -> None:
        """Прокручивает страницу плавными шагами.

        Args:
            page: вкладка браузера.
            x: горизонтальное смещение.
            y: вертикальное смещение.
        """

    async def mouse_move(self, page: TabHandle, x: float, y: float, *, steps: int = 1) -> None:
        """Перемещает указатель в координаты.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            steps: число промежуточных шагов.
        """

    async def mouse_down(self, page: TabHandle) -> None:
        """Зажимает кнопку мыши.

        Args:
            page: вкладка браузера.
        """

    async def mouse_up(self, page: TabHandle) -> None:
        """Отпускает кнопку мыши.

        Args:
            page: вкладка браузера.
        """

    async def mouse_click(self, page: TabHandle, x: float, y: float, *, button: Button) -> None:
        """Кликает по координатам.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            button: кнопка мыши.
        """

    async def drag_offset(self, page: TabHandle, x: float, y: float, dx: float, dy: float) -> None:
        """Перетаскивает из точки на смещение человеко-подобной траекторией.

        Args:
            page: вкладка браузера.
            x: координата X точки нажатия.
            y: координата Y точки нажатия.
            dx: смещение по X.
            dy: смещение по Y.
        """

    async def keyboard_press(self, page: TabHandle, key: str) -> None:
        """Нажимает клавишу на странице.

        Args:
            page: вкладка браузера.
            key: имя клавиши.
        """

    async def keyboard_insert_text(self, page: TabHandle, text: str) -> None:
        """Вставляет текст без эмуляции нажатий.

        Args:
            page: вкладка браузера.
            text: вставляемый текст.
        """

    def attach_dialogs(self, page: TabHandle, choice: DialogChoice) -> None:
        """Включает обработку JavaScript-диалогов.

        Args:
            page: вкладка браузера.
            choice: текущее решение по диалогам.
        """

    async def expect_download(
        self,
        page: TabHandle,
        action: Callable[[], Awaitable[None]],
        timeout_ms: int,
    ) -> DriverDownload:
        """Выполняет действие и дожидается скачивания.

        Args:
            page: вкладка браузера.
            action: действие, запускающее скачивание.
            timeout_ms: таймаут ожидания в миллисекундах.

        Returns:
            Объект скачивания.
        """

    async def select_frame(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        name: str | None,
        url: str | None,
    ) -> FrameInfo | None:
        """Ищет фрейм по одному критерию; все None сбрасывают выбор.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор фрейма.
            name: имя фрейма.
            url: адрес фрейма.

        Returns:
            Найденный фрейм или `None`.
        """

    async def vision_target(
        self, page: TabHandle, frame: FrameHandle | None
    ) -> tuple[ScreenshotSource, VisionRegion | None]:
        """Возвращает источник снимка и область OCR для активного контекста.

        Args:
            page: вкладка браузера.
            frame: выбранный фрейм или `None`.

        Returns:
            Источник снимка и область OCR (или `None`).
        """

    async def export_profile(self) -> object:
        """Выгружает профиль браузера.

        Returns:
            Непрозрачный объект профиля.
        """

    def write_profile(self, profile: object, path: Path, password: str | None) -> None:
        """Сохраняет профиль в архив.

        Args:
            profile: объект профиля.
            path: путь архива.
            password: пароль шифрования или `None`.
        """

    def read_profile(self, path: Path, password: str | None) -> object:
        """Читает профиль из архива.

        Args:
            path: путь архива.
            password: пароль шифрования или `None`.

        Returns:
            Непрозрачный объект профиля.
        """

    async def import_profile(self, profile: object) -> None:
        """Загружает профиль в браузер.

        Args:
            profile: объект профиля.
        """


__all__ = [
    "BrowserDriver",
    "Button",
    "DialogAction",
    "DialogChoice",
    "DriverDownload",
    "DriverState",
    "FrameHandle",
    "FrameInfo",
    "LocatorContext",
    "LocatorHandle",
    "ScreenshotSource",
    "TabHandle",
]
