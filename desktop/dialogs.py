"""Build validated values. No dialog owns a service or writes preferences."""
from pathlib import Path
from urllib.parse import urlsplit

from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from core.inputs import destination, headers_for, http_url, text_value
from core.models import DownloadSpec
from core.settings import Settings

from .theme import STYLE, primary


class Folder(QWidget):
    def __init__(self, initial):
        super().__init__()
        self.edit = QLineEdit(str(initial))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.choose)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit)
        layout.addWidget(browse)

    def choose(self):
        path = QFileDialog.getExistingDirectory(self, "Download folder", self.edit.text())
        if path:
            self.edit.setText(path)

    def path(self):
        folder = Path(self.edit.text().strip()).expanduser()
        if not folder.is_absolute():
            raise ValueError("Choose an absolute destination folder")
        return folder


class StepBox(QSpinBox):
    """Reserve space for explicit buttons independent of the Windows QSS arrow style."""

    def __init__(self):
        super().__init__()
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.minus = self._button("−", "Decrease", self.stepDown)
        self.plus = self._button("+", "Increase", self.stepUp)
        self.valueChanged.connect(self._update_buttons)

    def _button(self, symbol, name, action):
        button = QToolButton(self)
        button.setText(symbol)
        button.setAccessibleName(name)
        button.setAutoRepeat(True)
        button.clicked.connect(action)
        return button

    def _update_buttons(self):
        self.minus.setEnabled(self.value() > self.minimum())
        self.plus.setEnabled(self.value() < self.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for button, offset in ((self.minus, 67), (self.plus, 34)):
            button.setGeometry(self.width() - offset, 3, 31, self.height() - 6)
        self._update_buttons()


def number(value, minimum, maximum):
    box = StepBox()
    box.setRange(minimum, maximum)
    box.setValue(value)
    return box


class Form(QDialog):
    def __init__(self, title, submit, parent):
        super().__init__(parent)
        self.setWindowTitle(f"{title} · Spoolix")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(530)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(16)
        layout.addWidget(QLabel(title, objectName="heading"))
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setSpacing(12)
        layout.addLayout(self.form)
        self.error = QLabel(objectName="problem")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = primary(submit)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        layout.addLayout(buttons)

    def accept(self):
        try:
            self.value = self.build()
        except (ValueError, RuntimeError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        super().accept()


class AddDownloadDialog(Form):
    def __init__(self, folder=None, parent=None):
        super().__init__("Add download", "Add download", parent)
        self.url = QLineEdit(placeholderText="https://")
        self.filename = QLineEdit(placeholderText="Use the name from the URL")
        self.folder = Folder(folder or Path.home() / "Downloads")
        self.category = QComboBox()
        self.category.setEditable(True)
        self.category.addItems(["Other", "Documents", "Software", "Video", "Audio", "Archives"])
        self.priority = number(0, -1000, 1000)
        self.priority.setToolTip("Higher priorities start first")
        self.referer = QLineEdit(placeholderText="Optional source page")
        self.headers = QPlainTextEdit(placeholderText="One per line, e.g. Accept: application/pdf")
        self.headers.setFixedHeight(84)
        for label, widget in [("URL", self.url), ("File name", self.filename),
                              ("Destination", self.folder), ("Category", self.category),
                              ("Priority", self.priority), ("Referer", self.referer),
                              ("Headers", self.headers)]:
            self.form.addRow(label, widget)

    def build(self):
        url = text_value(self.url.text().strip())
        if urlsplit(url).scheme in ("http", "https"):
            http_url(url)
        data = {"headers": {}}
        for line in self.headers.toPlainText().splitlines():
            if not line.strip():
                continue
            name, sep, value = line.partition(":")
            if not sep or name.strip() in data["headers"]:
                raise ValueError("Enter each header once as Name: value")
            data["headers"][name.strip()] = value.strip()
        if self.referer.text().strip():
            data["referer"] = self.referer.text().strip()
        if self.filename.text().strip():
            data["filename"] = self.filename.text().strip()
        spec = DownloadSpec(url, destination(self.folder.path(), data, url),
                            category=text_value(self.category.currentText().strip(), 128),
                            priority=self.priority.value(), headers=headers_for(data))
        spec.mode()
        return spec


class RefreshUrlDialog(Form):
    def __init__(self, parent=None):
        super().__init__("Refresh URL", "Resume download", parent)
        self.url = QLineEdit(placeholderText="https://")
        self.form.addRow("New URL", self.url)

    def build(self):
        return http_url(self.url.text().strip())


class SettingsDialog(Form):
    def __init__(self, settings, parent=None):
        super().__init__("Settings", "Save changes", parent)
        self.folder = Folder(settings.download_dir)
        self.active = number(settings.max_active, 1, 1000)
        self.per_host = number(settings.per_host, 1, 1000)
        self.speed = number(settings.speed_kib, 0, 2**31 - 1)
        self.speed.setSpecialValueText("Unlimited")
        self.speed.setSuffix(" KiB/s")
        self.form.addRow("Default folder", self.folder)
        self.form.addRow("Concurrent downloads", self.active)
        self.form.addRow("Downloads per host", self.per_host)
        self.form.addRow("Total HTTP speed cap", self.speed)

    def build(self):
        return Settings(str(self.folder.path()), self.active.value(),
                        self.per_host.value(), self.speed.value())
