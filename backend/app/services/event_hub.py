"""Per-application fan-out for live operations subscribers on the ASGI event loop."""

from asyncio import Queue
from contextlib import asynccontextmanager


class EventHub:
    def __init__(self):
        self._subscribers = set()

    @asynccontextmanager
    async def subscribe(self):
        queue = Queue(maxsize=128)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    def publish(self, event: dict):
        for queue in self._subscribers:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)


def get_event_hub(app) -> EventHub:
    if not hasattr(app.state, "event_hub"):
        app.state.event_hub = EventHub()
    return app.state.event_hub
