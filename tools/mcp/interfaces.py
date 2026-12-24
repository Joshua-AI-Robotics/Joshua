"""Small read-only backend contracts; closing adapters never stops a runtime."""

from abc import ABC, abstractmethod


class RuntimeObserver(ABC):
    @abstractmethod
    async def get_runtime_status(self): ...

    @abstractmethod
    async def get_recent_logs(self, cursor=None, limit=50, min_level="WARN"): ...

    @abstractmethod
    async def get_feedback(self, sensor_id): ...

    async def aclose(self):
        pass
