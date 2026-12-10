"""Table model: holds only the rows that pass the current filters."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from .client import LogRow
from .stats import fmt_ms

ROW_ROLE = Qt.ItemDataRole.UserRole + 1

# column indexes
C_STRIPE, C_TIME, C_SRC, C_CAT, C_METHOD, C_REQ, C_STATUS, C_LAT, C_USER, C_VIA = range(10)
HEADERS = ["", "TIME", "SRC", "CATEGORY", "METHOD", "REQUEST", "STATUS", "LATENCY", "USER", "VIA"]


def cell_text(r: LogRow, col: int) -> str:
    method, target = r.display
    return {
        C_TIME: r.hms + r.millis, C_SRC: r.origin, C_CAT: r.category, C_METHOD: method,
        C_REQ: target + (f"  {r.detail}" if r.detail else ""),
        C_STATUS: "" if r.status is None else str(r.status),
        C_LAT: fmt_ms(r.latency_ms) if r.latency_ms is not None else "",
        C_USER: r.who, C_VIA: r.via or "",
    }.get(col, "")


class LogModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[LogRow] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        r = self.rows[index.row()]
        if role == ROW_ROLE:
            return r
        if role == Qt.ItemDataRole.DisplayRole:
            return cell_text(r, index.column())
        if role == Qt.ItemDataRole.ToolTipRole and index.column() == C_REQ:
            return r.action + (f"\n{r.detail}" if r.detail else "")
        return None

    # -- mutation --------------------------------------------------------------
    def reset(self, rows: list[LogRow]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def append_many(self, rows: list[LogRow]) -> None:
        if not rows:
            return
        first = len(self.rows)
        self.beginInsertRows(QModelIndex(), first, first + len(rows) - 1)
        self.rows.extend(rows)
        self.endInsertRows()

    def trim_head(self, n: int) -> None:
        if n <= 0:
            return
        n = min(n, len(self.rows))
        self.beginRemoveRows(QModelIndex(), 0, n - 1)
        del self.rows[:n]
        self.endRemoveRows()
