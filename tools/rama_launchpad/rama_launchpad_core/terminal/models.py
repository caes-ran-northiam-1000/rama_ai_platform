from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
import uuid

@dataclass(slots=True)
class LogEvent:
    timestamp: str
    level: str
    source: str
    message: str
    application: str = ""
    pid: int | None = None
    event: str = "log"
    correlation_id: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @classmethod
    def create(cls, message: str, *, level="INFO", source="launchpad",
               application="", pid=None, event="log", correlation_id="", details=None):
        return cls(
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
            level=level.upper(), source=source, message=str(message),
            application=application, pid=pid, event=event,
            correlation_id=correlation_id, details=details or {},
        )

    def as_dict(self):
        return {
            "event_id": self.event_id, "timestamp": self.timestamp,
            "level": self.level, "source": self.source,
            "application": self.application, "pid": self.pid,
            "event": self.event, "correlation_id": self.correlation_id,
            "message": self.message, "details": self.details,
        }
