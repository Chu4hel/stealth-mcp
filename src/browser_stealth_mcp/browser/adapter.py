"""Абстракция браузерного бэкенда."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Protocol

from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.core.contracts import (
    AssertionSpec,
    CookieSpec,
    ExtractSpec,
    LocatorSpec,
    StorageKind,
    VisionRegion,
)
from browser_stealth_mcp.core.models import Screenshot

WaitUntil = Literal["load", "domcontentloaded", "networkidle", "commit"]


class BrowserAdapter(Protocol):
    """Контракт, который используется сервисом инструментов MCP."""

    async def launch(
        self,
        url: str | None = None,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> dict[str, Any]:
        """Запускает браузер и при необходимости открывает указанный адрес.

        Args:
            url: Адрес для открытия или None.
            connection_mode: Режим подключения или None для использования настроек.
            cdp_endpoint: CDP-эндпоинт или None для автоопределения.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def close(self) -> dict[str, Any]:
        """Закрывает браузер и освобождает связанные ресурсы.

        Returns:
            Подтверждение закрытия браузера.
        """
        ...

    async def status(self) -> dict[str, Any]:
        """Возвращает текущее состояние браузера и активной вкладки.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def navigate(
        self,
        url: str,
        *,
        wait_until: WaitUntil = "domcontentloaded",
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Переходит по указанному адресу в текущей или новой вкладке.

        Args:
            url: Адрес страницы.
            wait_until: Событие, после которого навигация считается завершённой.
            new_tab: Открыть страницу в новой вкладке.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def snapshot(self, *, max_nodes: int = 100, text_limit: int = 500) -> dict[str, Any]:
        """Возвращает структурированный снимок активной страницы.

        Args:
            max_nodes: Максимальное количество узлов в снимке.
            text_limit: Максимальная длина текста каждого узла.

        Returns:
            Структурированное представление страницы.
        """
        ...

    async def find(
        self,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Ищет элементы страницы по тексту, роли или селектору.

        Args:
            text: Текст элемента или None.
            role: ARIA-роль элемента или None.
            selector: CSS-селектор элемента или None.
            exact: Требовать точное совпадение текста.
            limit: Максимальное количество результатов.

        Returns:
            Список найденных элементов.
        """
        ...

    async def click(
        self,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Literal["left", "right", "middle"],
        fallback_locator: LocatorSpec | None = None,
        dialog_action: Literal["accept", "dismiss"] | None = None,
        dialog_text: str | None = None,
    ) -> dict[str, Any]:
        """Выполняет клик по элементу или указанным координатам.

        Args:
            selector: CSS-селектор элемента или None.
            x: Координата X или None.
            y: Координата Y или None.
            button: Кнопка мыши.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.
            dialog_action: Действие с диалогом, который может появиться во время клика.
            dialog_text: Текст ответа для prompt-диалога.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def type_text(
        self,
        *,
        selector: str,
        text: str,
        clear: bool,
        humanize: bool | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Вводит текст в элемент с возможностью очистки и гуманизации.

        Args:
            selector: CSS-селектор элемента.
            text: Вводимый текст.
            clear: Очистить элемент перед вводом.
            humanize: Использовать человеко-подобный ввод или None для настройки.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def press(
        self,
        *,
        selector: str,
        key: str,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Нажимает указанную клавишу в элементе.

        Args:
            selector: CSS-селектор элемента.
            key: Название клавиши или комбинация клавиш.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def select_option(
        self,
        *,
        selector: str,
        value: str | None,
        label: str | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Выбирает вариант в элементе по значению или подписи.

        Args:
            selector: CSS-селектор элемента выбора.
            value: Значение варианта или None.
            label: Видимая подпись варианта или None.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def scroll(self, *, x: int | None, y: int | None) -> dict[str, Any]:
        """Прокручивает страницу до указанных координат.

        Args:
            x: Координата X или None для сохранения текущей позиции.
            y: Координата Y или None для сохранения текущей позиции.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def screenshot(
        self,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
        selector: str | None = None,
        freeze: bool = False,
    ) -> Screenshot:
        """Создаёт снимок экрана текущей страницы или отдельного элемента.

        Args:
            full_page: Снимать всю страницу вместо видимой области.
            image_format: Формат изображения.
            selector: CSS-селектор элемента, по которому обрезать снимок.
            freeze: Приостановить анимации на время снимка.

        Returns:
            Изображение, его формат и путь к сохранённому файлу.
        """
        ...

    async def canvas_frames(
        self,
        *,
        selector: str,
        count: int = 8,
        interval_ms: int = 250,
        merge: Literal["none", "median"] = "median",
        ascii_width: int = 96,
    ) -> dict[str, Any]:
        """Снимает кадры WebGL-канваса внутри кадра отрисовки.

        Args:
            selector: CSS-селектор канваса.
            count: Сколько кадров снять.
            interval_ms: Минимальный интервал между кадрами.
            merge: Объединение кадров медианой или без него.
            ascii_width: Ширина ASCII-представления кадра.

        Returns:
            Число кадров, размер, пути к файлам и ASCII-вид кадра.
        """
        ...

    async def page_kind(self) -> dict[str, Any]:
        """Определяет вид активной страницы.

        Returns:
            Вид страницы (ok/challenge/blocked/empty), адрес, заголовок и признаки.
        """
        ...

    async def cookies_get(self, *, urls: list[str] | None = None) -> dict[str, Any]:
        """Возвращает cookies контекста.

        Args:
            urls: Адреса для фильтра. Без них — cookies активной вкладки.

        Returns:
            Количество и список cookies.
        """
        ...

    async def cookies_set(self, *, cookies: list[CookieSpec]) -> dict[str, Any]:
        """Записывает cookies в контекст.

        Args:
            cookies: Cookies с обязательным domain или url.

        Returns:
            Сколько cookies записано.
        """
        ...

    async def storage_get(
        self,
        *,
        kind: StorageKind = "local",
        key: str | None = None,
    ) -> dict[str, Any]:
        """Читает localStorage или sessionStorage активной вкладки.

        Args:
            kind: Вид хранилища.
            key: Конкретный ключ или все записи.

        Returns:
            Вид хранилища и найденные записи.
        """
        ...

    async def storage_set(
        self,
        *,
        values: dict[str, str],
        kind: StorageKind = "local",
    ) -> dict[str, Any]:
        """Записывает значения в localStorage или sessionStorage.

        Args:
            values: Пары «ключ — значение».
            kind: Вид хранилища.

        Returns:
            Вид хранилища и количество записанных записей.
        """
        ...

    async def extract_text(self, *, max_chars: int) -> dict[str, Any]:
        """Извлекает текст активной страницы с ограничением длины.

        Args:
            max_chars: Максимальная длина возвращаемого текста.

        Returns:
            Адрес, заголовок, текст и сведения об усечении.
        """
        ...

    async def evaluate(self, script: str) -> Any:
        """Выполняет JavaScript-код на активной странице.

        Args:
            script: JavaScript-выражение для выполнения.

        Returns:
            Результат выполнения JavaScript.
        """
        ...

    async def extract(self, *, spec: ExtractSpec) -> dict[str, Any]:
        """Извлекает записи по декларативной схеме без произвольного JavaScript.

        Args:
            spec: Поля записи, селектор записей, лимит и локаль.

        Returns:
            Записи с приведёнными типами и счётчиками пропусков.
        """
        ...

    async def new_tab(self, url: str | None = None) -> dict[str, Any]:
        """Создаёт новую вкладку и при необходимости открывает в ней адрес.

        Args:
            url: Адрес для открытия или None.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def list_tabs(self) -> list[dict[str, Any]]:
        """Возвращает список открытых вкладок.

        Returns:
            Идентификаторы, адреса, заголовки и состояние активности вкладок.
        """
        ...

    async def select_tab(self, tab_id: str) -> dict[str, Any]:
        """Делает указанную вкладку активной.

        Args:
            tab_id: Идентификатор вкладки.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def close_tab(self, tab_id: str | None = None) -> dict[str, Any]:
        """Закрывает указанную или активную вкладку.

        Args:
            tab_id: Идентификатор вкладки или None для активной вкладки.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def go_back(self) -> dict[str, Any]:
        """Переходит на предыдущую страницу в истории активной вкладки.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def go_forward(self) -> dict[str, Any]:
        """Переходит на следующую страницу в истории активной вкладки.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def reload(self) -> dict[str, Any]:
        """Перезагружает текущую страницу.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def wait_for(
        self,
        *,
        selector: str | None,
        text: str | None,
        timeout_ms: int | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Ожидает появления видимого элемента или текста на странице.

        Args:
            selector: CSS-селектор элемента или None.
            text: Ожидаемый текст или None.
            timeout_ms: Таймаут в миллисекундах или None для настройки по умолчанию.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def hover(self, *, locator: LocatorSpec) -> dict[str, Any]:
        """Наводит указатель на элемент.

        Args:
            locator: DOM- или семантическое описание элемента.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def drag(
        self,
        *,
        source: LocatorSpec,
        target: LocatorSpec,
    ) -> dict[str, Any]:
        """Перетаскивает элемент из источника в цель.

        Args:
            source: Локатор перетаскиваемого элемента.
            target: Локатор области назначения.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def drag_offset(
        self,
        *,
        x: int,
        y: int,
        dx: int,
        dy: int = 0,
    ) -> dict[str, Any]:
        """Перетаскивает из точки на заданное смещение.

        Args:
            x: координата X точки нажатия.
            y: координата Y точки нажатия.
            dx: смещение по X.
            dy: смещение по Y.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...

    async def captcha_detect(self) -> dict[str, Any]:
        """Определяет вендора и состояние капчи на активной странице.

        Returns:
            Сведения о найденной капче или ``None``.
        """
        ...

    async def captcha_solve_turnstile(self, *, timeout_ms: int = 15_000) -> dict[str, Any]:
        """Пытается пройти Cloudflare Turnstile человеко-подобным кликом.

        Args:
            timeout_ms: Максимальное время ожидания решения в миллисекундах.

        Returns:
            Состояние браузера и флаг успешного решения.
        """
        ...

    async def upload(
        self,
        *,
        locator: LocatorSpec,
        file_paths: list[str],
    ) -> dict[str, Any]:
        """Загружает разрешённые файлы в input[type=file].

        Args:
            locator: Локатор поля загрузки файла.
            file_paths: Пути к файлам из настроенных разрешённых каталогов.

        Returns:
            Сведения о загруженных файлах без их содержимого.
        """
        ...

    async def download(
        self,
        *,
        locator: LocatorSpec,
        file_name: str | None = None,
        timeout_ms: int = 30_000,
    ) -> dict[str, Any]:
        """Нажимает элемент и сохраняет появившуюся загрузку.

        Args:
            locator: Локатор элемента, запускающего загрузку.
            file_name: Необязательное безопасное имя сохраняемого файла.
            timeout_ms: Тайм-аут ожидания загрузки в миллисекундах.

        Returns:
            Метаданные сохранённого файла.
        """
        ...

    async def handle_dialog(
        self,
        *,
        action: Literal["accept", "dismiss"],
        prompt_text: str | None = None,
    ) -> dict[str, Any]:
        """Задаёт действие для следующего диалога браузера.

        Args:
            action: Принять или отклонить диалог.
            prompt_text: Текст ответа для prompt-диалога.

        Returns:
            Подтверждение настройки обработчика диалога.
        """
        ...

    async def select_frame(
        self,
        *,
        selector: str | None = None,
        name: str | None = None,
        url: str | None = None,
    ) -> dict[str, Any]:
        """Выбирает frame для последующих действий с элементами.

        Args:
            selector: CSS-селектор iframe.
            name: Атрибут name iframe.
            url: URL или подстрока URL frame.

        Returns:
            Сведения о выбранном frame или основном контексте страницы.
        """
        ...

    async def locator_resolve(
        self,
        *,
        locator: LocatorSpec,
        timeout_ms: int = 5000,
    ) -> dict[str, Any]:
        """Разрешает локатор и возвращает использованную стратегию.

        Args:
            locator: DOM- или семантическое описание элемента.
            timeout_ms: Тайм-аут поиска элемента в миллисекундах.

        Returns:
            Стратегия поиска, координаты и признак исцеления локатора.
        """
        ...

    async def vision_locate(
        self,
        *,
        text: str,
        region: VisionRegion | None = None,
        min_confidence: float = 0.6,
    ) -> dict[str, Any]:
        """Ищет текст на скриншоте с помощью локального OCR.

        Args:
            text: Искомый видимый текст.
            region: Необязательная область экрана для поиска.
            min_confidence: Минимальная уверенность распознавания от 0 до 1.

        Returns:
            Координаты, границы и уверенность найденного текста.
        """
        ...

    async def web_search(
        self,
        *,
        query: str,
        engine: Literal["duckduckgo", "bing"] = "duckduckgo",
        limit: int = 5,
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Ищет сайты через браузер и возвращает структурированные результаты.

        Args:
            query: Поисковый запрос.
            engine: Поисковая система duckduckgo или bing.
            limit: Максимальное количество результатов.
            new_tab: Открыть результаты в новой вкладке.

        Returns:
            Запрос, поисковая система и список найденных сайтов.
        """
        ...

    async def discover_links(
        self,
        *,
        selector: str = "body",
        limit: int = 50,
        same_domain_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Извлекает ссылки из области страницы.

        Args:
            selector: CSS-селектор области, в которой собираются ссылки.
            limit: Максимальное количество ссылок.
            same_domain_only: Оставлять только ссылки текущего домена.

        Returns:
            Ссылки с адресом, текстом и признаком внешнего домена.
        """
        ...

    async def assert_expectation(self, *, assertion: AssertionSpec) -> dict[str, Any]:
        """Проверяет явное ожидание о состоянии страницы.

        Args:
            assertion: Вид проверки, локатор и ожидаемое значение.

        Returns:
            Подтверждение выполненной проверки.
        """
        ...

    async def save_profile(self, name: str) -> Path:
        """Сохраняет текущий браузерный профиль в архив.

        Args:
            name: Имя профиля.

        Returns:
            Путь к созданному архиву профиля.
        """
        ...

    async def load_profile(self, name: str) -> dict[str, Any]:
        """Загружает браузерный профиль из архива.

        Args:
            name: Имя профиля.

        Returns:
            Состояние браузера и активной вкладки.
        """
        ...


__all__ = ["BrowserAdapter", "ConnectionMode", "WaitUntil"]
