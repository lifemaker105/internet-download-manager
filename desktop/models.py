"""Qt models consume immutable snapshots and sequenced core deltas only."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PyQt6.QtGui import QColor

from core.models import CoreEvent, DownloadRecord

ACTIVE = {"downloading", "verifying"}
FILTERS = {"All": None, "Active": ACTIVE, "Completed": {"completed"},
           "Paused / Failed": {"paused", "failed"}}
COLORS = {"completed": "#087c62", "downloading": "#225adc", "verifying": "#6946b9",
          "paused": "#9a540c", "failed": "#c03636"}


def size_text(value):
    if value is None:
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:g} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


@dataclass
class Row:
    record: DownloadRecord
    durable: int = 0
    speed: float = 0

    @property
    def percent(self):
        if self.record.status == "completed":
            return 100
        if self.record.size:
            return min(100, int(self.durable * 100 / self.record.size))
        return None

    def apply(self, event: CoreEvent):
        data = event.payload
        if event.type == "state_changed":
            self.record = replace(self.record, status=data["status"], error=None)
            self.speed = 0
        elif event.type == "progress":
            self.durable = data["durable_bytes"]
            self.speed = data["speed_bps"]
            self.record = replace(self.record, size=data["total_bytes"])
        elif event.type == "error":
            if data.get("restarting"):
                self.durable = self.speed = 0
                self.record = replace(self.record, size=None)
            else:
                self.record = replace(self.record, error=data["code"])
        elif event.type == "completed":
            self.record = replace(self.record, status="completed", size=data["size"],
                                  sha256=data["sha256"], error=None)
            self.speed = 0
            self.durable = data["size"]


class DownloadModel(QAbstractTableModel):
    columns = ("File name", "Size", "Progress", "Speed", "Status", "Category")
    RowRole = Qt.ItemDataRole.UserRole
    PercentRole = RowRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self._index = {}
        self.seq = 0

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        job, col = row.record, index.column()
        if role == self.RowRole:
            return job
        if role == self.PercentRole:
            return row.percent
        if role == Qt.ItemDataRole.ToolTipRole:
            return job.path + (f"\n{job.error}" if job.error else "")
        if role == Qt.ItemDataRole.ForegroundRole and col == 4:
            return QColor(COLORS.get(job.status, "#596982"))
        if role == Qt.ItemDataRole.DisplayRole:
            progress = f"{row.percent}%" if row.percent is not None else size_text(row.durable)
            status = "URL expired" if job.error == "url_expired" else job.status.capitalize()
            return (Path(job.path).name, size_text(job.size), progress,
                    size_text(row.speed) + "/s" if row.speed else "—", status, job.category)[col]

    def load(self, records, offsets):
        self.beginResetModel()
        self.rows = [Row(job, offsets.get(job.id, 0)) for job in records]
        self._index = {row.record.id: i for i, row in enumerate(self.rows)}
        self.seq = 0
        self.endResetModel()

    def update_batch(self, events, records=()):
        updates = {}
        for event in events:
            if event.seq > self.seq:
                self.seq = event.seq
                updates.setdefault(event.download_id, []).append(event)
        snapshots = {job.id: job for job in records}
        for key, changes in updates.items():
            adding = key not in self._index
            if adding:
                if key not in snapshots:
                    continue
                row = Row(snapshots[key])
            else:
                i = self._index[key]
                row = self.rows[i]
            for event in changes:
                row.apply(event)
            if key in snapshots:
                row.record = snapshots[key]
                if row.record.status != "downloading":
                    row.speed = 0
            if adding:
                i = len(self.rows)
                self.beginInsertRows(QModelIndex(), i, i)
                self._index[key] = i
                self.rows.append(row)
                self.endInsertRows()
            else:
                self.dataChanged.emit(self.index(i, 0), self.index(i, len(self.columns) - 1))


class DownloadFilter(QSortFilterProxyModel):
    section = "All"
    category = None

    def select(self, section, category=None):
        self.section, self.category = section, category
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, parent):
        job = self.sourceModel().rows[source_row].record
        if self.category is not None:
            return job.category == self.category
        allowed = FILTERS[self.section]
        return allowed is None or job.status in allowed
