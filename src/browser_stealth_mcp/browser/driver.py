"""Контракт браузерного драйвера и его значение-объекты.

Драйвер — это единственное место, где код знает про конкретный движок
(Playwright или nodriver). Адаптер работает с примитивами этого протокола,
поэтому оркестрация, политика URL, реестр вкладок и публичные инструменты
описаны один раз.

DOM-часть протокола намеренно повторяет подмножество API Playwright
(`locator`, `get_by_role`, `wait_for`): для Playwright такие объекты —
родные, для nodriver драйвер предоставляет совместимые обёртки.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.proxy_config import ProxyConfig
from browser_stealth_mcp.core.contracts import VisionRegion

Button = Literal["left", "right", "middle"]
DialogAction = Literal["accept", "dismiss"]


class TabHandle(Protocol):
    """Непрозрачный дескриптор вкладки конкретного бэкенда."""


class FrameHandle(Protocol):
    """Непрозрачный дескриптор фрейма конкретного бэкенда."""


@dataclass(frozen=True, slots=True)
class FrameInfo:
    """Выбранный фрейм вместе с его именем и адресом."""

    handle: FrameHandle
    name: str | None
    url: str | None


@dataclass(frozen=True, slots=True)
class DriverState:
    """Снимок состояния подключения к браузеру."""

    launched: bool
    connection_mode: ConnectionMode | None
    owns_browser: bool
    profile_dir: Path | None
    proxy: ProxyConfig | None
    cdp_endpoint: str | None
    browser_version: str | None


@runtime_checkable
class ScreenshotSource(Protocol):
    """Источник снимка экрана для локального OCR."""

    async def screenshot(self, **kwargs: Any) -> bytes:
        """Возвращает PNG со снимком видимой области."""


class LocatorHandle(Protocol):
    """Найденный DOM-элемент или группа совпадений."""

    @property
    def first(self) -> LocatorHandle:
        """Первый элемент группы."""

    def nth(self, index: int) -> LocatorHandle:
        """Элемент с указанным индексом."""

    def locator(self, selector: str) -> LocatorHandle:
        """Сужает поиск дочерними элементами по селектору."""

    async def count(self) -> int:
        """Возвращает число совпадений."""

    async def is_visible(self) -> bool:
        """Сообщает, виден ли элемент."""

    async def wait_for(self, *, state: str, timeout: int) -> None:
        """Ждёт перехода элемента в состояние state."""

    async def bounding_box(self) -> dict[str, float] | None:
        """Возвращает прямоугольник элемента или None."""

    async def click(self, *, button: Button = "left", timeout: int | None = None) -> None:
        """Кликает по элементу."""

    async def fill(self, value: str) -> None:
        """Заменяет содержимое поля значением."""

    async def press(self, key: str) -> None:
        """Нажимает клавишу на элементе."""

    async def press_sequentially(self, text: str) -> None:
        """Вводит текст посимвольно."""

    async def select_option(self, *, value: str | None, label: str | None) -> None:
        """Выбирает вариант в select."""

    async def scroll_into_view_if_needed(self) -> None:
        """Прокручивает страницу к элементу."""

    async def set_input_files(self, files: str | list[str], *, timeout: int | None = None) -> None:
        """Прикрепляет файлы к полю загрузки."""

    async def hover(self, *, timeout: int | None = None) -> None:
        """Наводит указатель на элемент."""

    async def drag_to(self, target: LocatorHandle, *, timeout: int | None = None) -> None:
        """Перетаскивает элемент на другой элемент."""

    async def inner_text(self, *, timeout: int | None = None) -> str:
        """Возвращает видимый текст элемента."""

    async def input_value(self, *, timeout: int | None = None) -> str:
        """Возвращает значение поля ввода."""

    async def get_attribute(self, name: str, *, timeout: int | None = None) -> str | None:
        """Возвращает атрибут элемента."""

    async def evaluate_all(self, expression: str) -> Any:
        """Вызывает JS-функцию для каждого совпадения."""


class LocatorContext(Protocol):
    """Контекст поиска: страница, фрейм или локатор фрейма."""

    def locator(self, selector: str) -> LocatorHandle:
        """Создаёт локатор по CSS-селектору."""

    def get_by_role(
        self, role: str, *, name: str | None = None, exact: bool | None = None
    ) -> LocatorHandle:
        """Создаёт локатор по ARIA-роли."""

    def get_by_text(self, text: str, *, exact: bool | None = None) -> LocatorHandle:
        """Создаёт локатор по тексту."""

    def get_by_label(self, name: str, *, exact: bool | None = None) -> LocatorHandle:
        """Создаёт локатор по подписи поля."""


class DriverDownload(Protocol):
    """Скачивание, инициированное действием в браузере."""

    @property
    def suggested_name(self) -> str:
        """Имя файла, предложенное браузером."""

    async def failure(self) -> str | None:
        """Возвращает причину сбоя скачивания или None."""

    async def save_as(self, path: Path) -> None:
        """Сохраняет файл по указанному пути."""


class DialogChoice(Protocol):
    """Текущее решение по JavaScript-диалогам."""

    @property
    def action(self) -> DialogAction | None:
        """Действие или None, если диалоги не перехватываются."""

    @property
    def prompt_text(self) -> str | None:
        """Текст ответа для accept."""


class BrowserDriver(Protocol):
    """Примитивы одного браузерного движка."""

    async def launch(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        """Запускает собственный браузер или подключается к внешнему."""

    async def close(self) -> None:
        """Закрывает браузер, если он принадлежит драйверу."""

    def state(self) -> DriverState:
        """Возвращает текущее состояние подключения."""

    def ensure_ready(self) -> None:
        """Проверяет, что браузер запущен и контекст доступен."""

    async def new_page(self) -> TabHandle:
        """Создаёт вкладку."""

    def on_close(self, page: TabHandle, callback: Callable[[TabHandle], None]) -> None:
        """Подписывается на закрытие вкладки."""

    async def bring_to_front(self, page: TabHandle) -> None:
        """Активирует вкладку."""

    async def close_page(self, page: TabHandle) -> None:
        """Закрывает вкладку."""

    def url(self, page: TabHandle) -> str:
        """Возвращает адрес вкладки."""

    async def title(self, page: TabHandle) -> str | None:
        """Возвращает заголовок вкладки или None."""

    async def goto(
        self, page: TabHandle, url: str, *, wait_until: WaitUntil = "domcontentloaded"
    ) -> None:
        """Переходит по адресу."""

    async def go_back(self, page: TabHandle) -> None:
        """Переходит назад в истории."""

    async def go_forward(self, page: TabHandle) -> None:
        """Переходит вперёд в истории."""

    async def reload(self, page: TabHandle) -> None:
        """Перезагружает вкладку."""

    def locator_context(self, page: TabHandle, frame: FrameHandle | None = None) -> LocatorContext:
        """Возвращает контекст поиска для вкладки или активного фрейма."""

    def validate_frame(self, page: TabHandle, frame: FrameHandle) -> None:
        """Проверяет, что фрейм принадлежит вкладке и не отсоединён."""

    async def snapshot(self, page: TabHandle, *, max_nodes: int, text_limit: int) -> dict[str, Any]:
        """Возвращает семантический снимок страницы."""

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
        """Ищет элементы по тексту, роли или селектору."""

    async def extract_text(self, page: TabHandle, *, max_chars: int) -> dict[str, Any]:
        """Извлекает видимый текст страницы."""

    async def content(self, page: TabHandle) -> str:
        """Возвращает HTML-содержимое страницы."""

    async def evaluate(self, page: TabHandle, script: str, arg: Any = None) -> Any:
        """Выполняет JavaScript на странице."""

    async def screenshot(
        self, page: TabHandle, *, full_page: bool, image_format: Literal["png", "jpeg"]
    ) -> bytes:
        """Снимает экран вкладки."""

    async def humanized_click(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Button,
    ) -> None:
        """Кликает с траекторией движения указателя."""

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
        """Вводит текст с человеческой скоростью и опечатками."""

    async def humanized_scroll(self, page: TabHandle, x: int, y: int) -> None:
        """Прокручивает страницу плавными шагами."""

    async def mouse_move(self, page: TabHandle, x: float, y: float, *, steps: int = 1) -> None:
        """Перемещает указатель в координаты."""

    async def mouse_down(self, page: TabHandle) -> None:
        """Зажимает кнопку мыши."""

    async def mouse_up(self, page: TabHandle) -> None:
        """Отпускает кнопку мыши."""

    async def mouse_click(self, page: TabHandle, x: float, y: float, *, button: Button) -> None:
        """Кликает по координатам."""

    async def keyboard_press(self, page: TabHandle, key: str) -> None:
        """Нажимает клавишу на странице."""

    async def keyboard_insert_text(self, page: TabHandle, text: str) -> None:
        """Вставляет текст без эмуляции нажатий."""

    def attach_dialogs(self, page: TabHandle, choice: DialogChoice) -> None:
        """Включает обработку JavaScript-диалогов."""

    async def expect_download(
        self,
        page: TabHandle,
        action: Callable[[], Awaitable[None]],
        timeout_ms: int,
    ) -> DriverDownload:
        """Выполняет действие и дожидается скачивания."""

    async def select_frame(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        name: str | None,
        url: str | None,
    ) -> FrameInfo | None:
        """Ищет фрейм по одному критерию; все None сбрасывают выбор."""

    async def vision_target(
        self, page: TabHandle, frame: FrameHandle | None
    ) -> tuple[ScreenshotSource, VisionRegion | None]:
        """Возвращает источник снимка и область OCR для активного контекста."""

    async def export_profile(self) -> object:
        """Выгружает профиль браузера."""

    def write_profile(self, profile: object, path: Path, password: str | None) -> None:
        """Сохраняет профиль в архив."""

    def read_profile(self, path: Path, password: str | None) -> object:
        """Читает профиль из архива."""

    async def import_profile(self, profile: object) -> None:
        """Загружает профиль в браузер."""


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
