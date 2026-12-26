import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

log = logging.getLogger(__name__)


class ConversationEventHub:
    """In-process async event hub for real-time SSE push within a single FastAPI worker.

    Maintains subscriber queues per conversation_id. Enables instantaneous (<10ms)
    event delivery to active HTTP streams upon transaction commit without blocking
    or polling PostgreSQL.
    """

    def __init__(self):
        self._subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            if self._loop and self._loop.is_running():
                return self._loop
            raise

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, conversation_id: str, event: dict[str, Any]) -> None:
        """Publish an event to all active SSE listener queues for the conversation."""
        if conversation_id not in self._subscribers:
            return

        queues = list(self._subscribers.get(conversation_id, []))
        if not queues:
            return

        def _push_all():
            for q in queues:
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:
                    log.debug('event_listener_queue_full')
                except Exception as exc:
                    log.warning('event_listener_delivery_failed error_category=%s', type(exc).__name__)

        loop = self._loop
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
                self._loop = loop
            except RuntimeError:
                pass

        if loop and loop.is_running():
            try:
                current_loop = None
                try:
                    current_loop = asyncio.get_running_loop()
                except RuntimeError:
                    pass

                if current_loop is loop:
                    _push_all()
                else:
                    loop.call_soon_threadsafe(_push_all)
            except Exception as exc:
                # Do not mutate asyncio queues on a publishing thread after scheduling fails.
                # The durable event cursor remains available for replay/recovery.
                log.warning('event_delivery_schedule_failed error_category=%s', type(exc).__name__)
        else:
            log.debug('event_delivery_loop_unavailable')

    @asynccontextmanager
    async def subscribe(self, conversation_id: str) -> AsyncGenerator[asyncio.Queue, None]:
        """Subscribe an SSE stream to live events for a conversation."""
        try:
            loop = asyncio.get_running_loop()
            if self._loop is None or not self._loop.is_running():
                self._loop = loop
        except RuntimeError:
            pass

        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subscribers[conversation_id].add(q)
        try:
            yield q
        finally:
            self._subscribers[conversation_id].discard(q)
            if not self._subscribers[conversation_id]:
                self._subscribers.pop(conversation_id, None)


event_hub = ConversationEventHub()
