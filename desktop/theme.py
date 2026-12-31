"""Native Qt styling, with an optional PyQt6 Fluent primary button."""
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QPushButton, QStyle, QStyledItemDelegate

from .models import DownloadModel

try:
    from qfluentwidgets import PrimaryPushButton
    if not issubclass(PrimaryPushButton, QPushButton):
        PrimaryPushButton = QPushButton
except (ImportError, OSError, RuntimeError):
    PrimaryPushButton = QPushButton


def primary(text):
    button = PrimaryPushButton(text)
    button.setObjectName("primary")
    return button


STYLE = """
QMainWindow, QDialog, QTableView { background: white; }
QWidget { color: #233249; font-size: 14px; }
#rail { background: #f3f6fb; border-right: 1px solid #e4eaf4; }
#brand { font-size: 21px; font-weight: 700; color: #142849; }
#heading { font-size: 24px; font-weight: 700; color: #10223f; }
#emptyTitle { font-size: 18px; font-weight: 600; }
#subtle, #count { color: #586e8c; font-size: 13px; }
#section { color: #607797; font-size: 11px; font-weight: 700; letter-spacing: 1px; }
#problem { color: #b32632; }
QListWidget { border: none; background: transparent; outline: none; }
QListWidget::item { height: 39px; padding-left: 10px; border-radius: 7px; }
QListWidget::item:hover { background: #e9eff9; }
QListWidget::item:selected { background: #dce8ff; color: #164fca; }
QPushButton { background: #ffffff; border: 1px solid #d7dfed; border-radius: 7px;
              padding: 7px 12px; font-weight: 500; }
QPushButton:hover, QPushButton:focus { border-color: #7095e8; background: #eff5ff; }
QPushButton:pressed { background: #dbe8ff; }
QPushButton#primary { padding: 10px 17px; background: #245cde; border: none;
                      color: white; font-weight: 600; }
QPushButton#primary:hover, QPushButton#primary:focus { background: #174ac2; }
QPushButton:disabled, QPushButton#primary:disabled { color: #8797ae; background: #f4f7fb; }
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox { background: #fbfcff; border: 1px solid #cbd7ea;
                                              padding: 7px; border-radius: 6px; }
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: #2762e3; }
QComboBox QLineEdit, QSpinBox QLineEdit { border: none; padding: 0; }
QSpinBox { padding-right: 73px; min-height: 20px; }
QSpinBox QToolButton { color: #164fca; background: #e4edff; border: none;
                       border-radius: 4px; font-size: 18px; font-weight: 600; }
QSpinBox QToolButton:hover, QSpinBox QToolButton:focus { background: #ccddff; }
QSpinBox QToolButton:pressed { background: #245cde; color: white; }
QSpinBox QToolButton:disabled { color: #8699b9; background: #f1f4fa; }
QTableView { border: none; selection-background-color: #e6efff; selection-color: #153a7e;
             alternate-background-color: #f8faff; outline: none; }
QTableView::item { padding: 6px; }
QHeaderView::section { background: #f3f6fb; color: #50637f; border: none; padding: 8px;
                       font-size: 12px; font-weight: 600; }
QToolTip { color: white; background: #233249; padding: 5px; }
"""


def icon(name, color="#42618b"):
    lines = {
        "arrow": [[(12, 5), (12, 15)], [(7, 10), (12, 15), (17, 10)], [(6, 19), (18, 19)]],
        "All": [[(4, 5), (20, 5)], [(4, 12), (20, 12)], [(4, 19), (20, 19)]],
        "Active": [[(3, 13), (7, 13), (10, 5), (14, 19), (17, 11), (21, 11)]],
        "Completed": [[(4, 12), (10, 18), (20, 6)]],
        "Paused / Failed": [[(8, 5), (8, 19)], [(16, 5), (16, 19)]],
        "folder": [[(3, 6), (10, 6), (12, 9), (21, 9), (21, 19), (3, 19), (3, 6)]],
    }
    pixmap = QPixmap(96, 96)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(4, 4)
    if name == "arrow":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#245cde"))
        painter.drawRoundedRect(QRectF(0, 0, 24, 24), 6, 6)
        color = "#ffffff"
    painter.setPen(QPen(QColor(color), 2, cap=Qt.PenCapStyle.RoundCap))
    for line in lines[name]:
        for start, end in zip(line, line[1:]):
            painter.drawLine(*start, *end)
    painter.end()
    return QIcon(pixmap)


class ProgressDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        pct = index.data(DownloadModel.PercentRole)
        if pct is None or option.rect.width() < 100:
            return super().paint(painter, option, index)
        painter.save()
        self.initStyleOption(option, index)
        option.text = ""
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter,
                                          option.widget)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(8, 0, -8, 0)
        track = QRectF(rect.x(), rect.center().y() - 3, rect.width() - 49, 6)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#dae3f3"))
        painter.drawRoundedRect(track, 3, 3)
        painter.setBrush(QColor("#11916d" if pct == 100 else "#2762e3"))
        track.setWidth(track.width() * pct / 100)
        painter.drawRoundedRect(track, 3, 3)
        painter.setPen(QColor("#425779"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                         f"{pct}%")
        painter.restore()
