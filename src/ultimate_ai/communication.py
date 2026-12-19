
import asyncio
from collections import defaultdict

class EventBus:
    def __init__(self):
        self.subscribers = defaultdict(list)
    def subscribe(self, topic, callback):
        self.subscribers[topic].append(callback)
    async def publish(self, topic, event):
        for callback in self.subscribers[topic]:
            result = callback(event)
            if asyncio.iscoroutine(result):
                await result
