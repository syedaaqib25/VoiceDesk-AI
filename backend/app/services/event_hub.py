"""Tenant-specific event fan-out on the owning ASGI loop."""

import asyncio
from contextlib import asynccontextmanager


class EventHub:
    """Unscoped legacy media callbacks belong exclusively to workspace 1."""

    def __init__(self):
        self._subscribers = {}
        self._loop = None

    @asynccontextmanager
    async def subscribe(self, tenant_id: int = 1):
        self._loop = asyncio.get_running_loop()
        queue = asyncio.Queue(maxsize=128)
        self._subscribers[queue] = tenant_id
        try:
            yield queue
        finally:
            self._subscribers.pop(queue, None)

    def publish(self, event: dict, tenant_id: int | None = None):
        scope = event.get("tenant_id", 1) if tenant_id is None else tenant_id
        if event.get("tenant_id", scope) != scope:
            raise ValueError("Mismatched event workspace")
        if self._loop is None or self._loop.is_closed():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if self._loop is not loop:
            self._loop.call_soon_threadsafe(self._deliver, scope, event)
        else:
            self._deliver(scope, event)

    def _deliver(self, tenant_id, event):
        for queue, subscriber in self._subscribers.items():
            if subscriber != tenant_id:
                continue
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)


def get_event_hub(app) -> EventHub:
    if not hasattr(app.state, "event_hub"):
        app.state.event_hub = EventHub()
    return app.state.event_hub
