from PySide6.QtCore import QObject, Signal
from .models import LogEvent

class LogEngine(QObject):
    event_added = Signal(object)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store

    def publish(self, message, *, level="INFO", source="launchpad",
                application="", pid=None, event="log", correlation_id="", details=None):
        record = LogEvent.create(
            message, level=level, source=source, application=application,
            pid=pid, event=event, correlation_id=correlation_id, details=details)
        self.store.add(record)
        self.event_added.emit(record.as_dict())
        return record
