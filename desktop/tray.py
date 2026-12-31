"""Keep the window reachable when hidden. Quit always goes through QApplication."""
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon


class Tray(QSystemTrayIcon):
    def __init__(self, window):
        super().__init__(window.windowIcon(), window)
        self.window = window
        self.menu = QMenu(window)
        self.summary = self.menu.addAction("Starting…")
        self.summary.setEnabled(False)
        self.menu.addSeparator()
        self.menu.addAction("Show / hide Spoolix", self.toggle)
        self.menu.addAction("Quit Spoolix", QApplication.quit)
        self.setContextMenu(self.menu)
        self.activated.connect(self.activate)
        self.show()

    def status(self, text):
        self.summary.setText(text)
        self.setToolTip("Spoolix · " + text)

    def activate(self, reason):
        if reason == self.ActivationReason.Trigger:
            self.toggle()

    def toggle(self):
        if self.window.isVisible() and not self.window.isMinimized():
            self.window.hide()
        else:
            self.window.showNormal()
            self.window.raise_()
            self.window.activateWindow()
