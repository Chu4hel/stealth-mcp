"""Сторож простоя браузера: закрывает сессию, если ею долго не пользуются."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from types import TracebackType

from chutils import setup_logger

logger = setup_logger(__name__, file_logging=False)

_MIN_PAUSE = 0.02
"""Нижняя граница паузы, чтобы проверка не превращалась в занятый цикл."""


class IdleWatchdog:
    """Закрывает браузер после заданного простоя.

    Отсчёт сбрасывается на каждом обращении к сессии и начинается заново при
    запуске браузера. Нулевой таймаут выключает сторож.
    """

    def __init__(
        self,
        timeout: float,
        on_idle: Callable[[], Awaitable[bool]],
    ) -> None:
        """Готовит сторож.
        Args: timeout: секунды простоя; on_idle: закрытие, True — сторож завершён.
        """
        self.timeout = timeout
        self._on_idle = on_idle
        self._task: asyncio.Task[None] | None = None
        self._last_activity = 0.0

    @property
    def running(self) -> bool:
        """Признак работающего сторожа."""
        return self._task is not None and not self._task.done()

    def touch(self) -> None:
        """Отмечает активность и сбрасывает отсчёт простоя."""
        try:
            self._last_activity = asyncio.get_running_loop().time()
        except RuntimeError:
            self._last_activity = 0.0

    def start(self) -> None:
        """Запускает сторож, если он включён и ещё не работает."""
        if self.timeout <= 0 or self.running:
            return
        self.touch()
        self._task = asyncio.create_task(self._watch(), name="browser-idle-watchdog")

    async def stop(self) -> None:
        """Останавливает сторож."""
        task, self._task = self._task, None
        if task is None or task is asyncio.current_task():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _watch(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            while True:
                remaining = self.timeout - (loop.time() - self._last_activity)
                await asyncio.sleep(max(remaining, _MIN_PAUSE))
                if loop.time() - self._last_activity < self.timeout:
                    continue
                if await self._on_idle():
                    logger.debug("Сторож простоя завершил работу: браузер закрыт.")
                    return
        except asyncio.CancelledError:
            raise
        finally:
            self._task = None


class ActivityLock(asyncio.Lock):
    """Блокировка сессии, отмечающая активность для сторожа простоя.

    Любая операция проходит через неё, поэтому отдельный вызов ``touch``
    в каждом методе адаптера не нужен.
    """

    def __init__(self, watchdog: IdleWatchdog) -> None:
        """Привязывает блокировку к сторожу.
        Args: watchdog: сторож, которому сообщается об активности.
        """
        super().__init__()
        self._watchdog = watchdog

    async def __aenter__(self) -> None:
        await super().__aenter__()
        self._watchdog.touch()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            await super().__aexit__(exc_type, exc, tb)
        finally:
            self._watchdog.touch()
