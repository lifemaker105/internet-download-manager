"""The download library and its actions, driven by DesktopBridge signals."""
from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem,
    QMainWindow, QPushButton, QSystemTrayIcon, QTableView, QVBoxLayout, QWidget,
)

from .dialogs import AddDownloadDialog, RefreshUrlDialog, SettingsDialog
from .models import ACTIVE, FILTERS, DownloadFilter, DownloadModel, size_text
from .theme import STYLE, ProgressDelegate, icon, primary
from .tray import Tray


class MainWindow(QMainWindow):
    def __init__(self, bridge, *, tray=True):
        super().__init__()
        self.bridge = bridge
        self.settings = None
        self.categories = set()
        self.capabilities = {}
        self.setWindowTitle("Spoolix · Download manager")
        self.setWindowIcon(icon("arrow"))
        self.setStyleSheet(STYLE)
        self.resize(1100, 650)
        self.setMinimumSize(890, 500)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._sidebar())
        content = QVBoxLayout()
        content.setContentsMargins(26, 24, 26, 18)
        content.setSpacing(18)
        layout.addLayout(content, 1)
        header = QHBoxLayout()
        self.heading = QLabel("All downloads", objectName="heading")
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.count = QLabel(objectName="count")
        self.add_button = primary("+  Add download")
        self.add_button.setEnabled(False)
        self.add_button.clicked.connect(self.add_download)
        header.addWidget(self.heading)
        header.addSpacing(6)
        header.addWidget(self.count)
        header.addStretch()
        header.addWidget(self.add_button)
        content.addLayout(header)
        self.problem = QLabel(objectName="problem")
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.setWordWrap(True)
        self.problem.hide()
        content.addWidget(self.problem)
        self._table(content)
        self._actions(content)
        self.status = QLabel("Connecting…", objectName="subtle")
        content.addWidget(self.status)
        self.tray = Tray(self) if tray and QSystemTrayIcon.isSystemTrayAvailable() else None
        self.nav.currentRowChanged.connect(self.choose_filter)
        self.nav.setCurrentRow(0)
        bridge.snapshot.connect(self.load)
        bridge.changes.connect(self.update_batch)
        bridge.preferences.connect(self.preferences)
        bridge.capabilities.connect(self.set_capabilities)
        bridge.error.connect(self.show_error)
        bridge.ready.connect(self.connected)
        QShortcut(QKeySequence.StandardKey.New, self, activated=self.add_button.click)
        QShortcut(QKeySequence.StandardKey.Quit, self, activated=QApplication.quit)

    def _sidebar(self):
        rail = QWidget(objectName="rail")
        rail.setFixedWidth(206)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(15, 25, 15, 18)
        layout.setSpacing(12)
        title = QHBoxLayout()
        title.setContentsMargins(8, 0, 0, 0)
        brand = QLabel()
        brand.setPixmap(self.windowIcon().pixmap(34, 34))
        title.addWidget(brand)
        title.addSpacing(3)
        title.addWidget(QLabel("Spoolix", objectName="brand"), 1)
        layout.addLayout(title)
        layout.addSpacing(20)
        layout.addWidget(QLabel("  LIBRARY", objectName="section"))
        self.nav = QListWidget()
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setSpacing(2)
        for name in FILTERS:
            self.nav.addItem(QListWidgetItem(icon(name), "  " + name))
        section = QListWidgetItem()
        section.setFlags(Qt.ItemFlag.NoItemFlags)
        section.setSizeHint(QSize(0, 48))
        self.nav.addItem(section)
        self.nav.setItemWidget(section, QLabel("  CATEGORIES", objectName="section"))
        layout.addWidget(self.nav)
        self.settings_button = QPushButton("Settings")
        self.settings_button.setEnabled(False)
        self.settings_button.clicked.connect(self.edit_settings)
        layout.addWidget(self.settings_button)
        return rail

    def _table(self, layout):
        self.model = DownloadModel(self)
        self.filtered = DownloadFilter(self)
        self.filtered.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.filtered)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(48)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i, width in enumerate([99, 155, 115, 116, 110], 1):
            self.table.setColumnWidth(i, width)
        self.table.setItemDelegateForColumn(2, ProgressDelegate(self.table))
        self.table.selectionModel().selectionChanged.connect(self.enable_actions)
        layout.addWidget(self.table, 1)
        self.empty = QWidget(self.table.viewport())
        empty = QVBoxLayout(self.empty)
        empty.addStretch()
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(48, 48))
        self.empty_title = QLabel(objectName="emptyTitle")
        self.hint = QLabel(objectName="subtle")
        for widget in (logo, self.empty_title, self.hint):
            empty.addWidget(widget, alignment=Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch()
        overlay = QVBoxLayout(self.table.viewport())
        overlay.addWidget(self.empty)

    def _actions(self, layout):
        actions = QHBoxLayout()
        self.buttons = {}
        for action in ("start", "pause", "resume", "cancel", "retry", "refresh_url"):
            label = "Refresh URL…" if action == "refresh_url" else action.capitalize()
            button = QPushButton(label)
            button.clicked.connect(lambda checked, key=action: self.dispatch(key))
            self.buttons[action] = button
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)

    def connected(self, address):
        self.status.setToolTip(address)
        self.add_button.setEnabled(True)
        self.settings_button.setEnabled(True)
        self.refresh()

    def set_capabilities(self, capabilities):
        self.capabilities = capabilities
        self.enable_actions()

    def preferences(self, settings):
        self.settings = settings

    def show_error(self, message):
        self.problem.setText(message)
        self.problem.show()

    def load(self, records, offsets):
        self.model.load(records, offsets)
        self._categories(records)
        self.refresh()

    def update_batch(self, events, records):
        self.model.update_batch(events, records)
        self._categories(records)
        self.refresh()

    def _categories(self, records):
        for name in sorted({job.category for job in records} - self.categories):
            item = QListWidgetItem(icon("folder"), "  " + name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.nav.addItem(item)
            self.categories.add(name)

    def choose_filter(self, index):
        if index < 0 or index == len(FILTERS):
            return
        item = self.nav.item(index)
        category = item.data(Qt.ItemDataRole.UserRole)
        section = item.text().strip()
        self.filtered.select(section, category)
        self.heading.setText(category or ("All downloads" if section == "All" else section))
        self.refresh()

    def refresh(self):
        count = self.filtered.rowCount()
        self.count.setText(str(count))
        self.empty.setVisible(count == 0)
        self.empty_title.setText("No downloads here" if self.model.rows else "Your downloads")
        self.hint.setText("Choose another view to see more files." if self.model.rows else
                          "Add a link or send a download from your browser.")
        active = [row for row in self.model.rows if row.record.status in ACTIVE]
        speed = size_text(sum(row.speed for row in active))
        summary = f"{len(active)} active   ·   {speed}/s   ·   {len(self.model.rows)} total"
        self.status.setText(summary)
        if self.tray:
            self.tray.status(summary)
        self.enable_actions()

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].data(DownloadModel.RowRole) if rows else None

    def enable_actions(self):
        job = self.selected()
        allowed = set()
        if job:
            allowed = {"queued": {"start"}, "downloading": {"pause", "cancel"},
                       "paused": {"resume"}, "failed": {"retry"}}.get(job.status, set())
            caps = self.capabilities.get(job.protocol)
            if caps:
                for name in ("pause", "resume", "cancel"):
                    if not getattr(caps, name):
                        allowed.discard(name)
            if job.error == "url_expired":
                allowed.add("refresh_url")
        for name, button in self.buttons.items():
            button.setEnabled(name in allowed)

    def dispatch(self, action):
        job = self.selected()
        if job is None:
            return
        self.problem.hide()
        if action == "refresh_url":
            dialog = RefreshUrlDialog(self)
            if dialog.exec():
                self.bridge.refresh_url(job.id, dialog.value)
        else:
            self.bridge.command(job.id, action)

    def add_download(self):
        dialog = AddDownloadDialog(self.settings.download_dir, self)
        if dialog.exec():
            self.nav.setCurrentRow(0)
            self.problem.hide()
            self.bridge.add(dialog.value)

    def edit_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            self.problem.hide()
            self.bridge.save_settings(dialog.value)

    def closeEvent(self, event):
        if self.tray and self.tray.isVisible():
            event.ignore()
            self.hide()
        else:
            super().closeEvent(event)
