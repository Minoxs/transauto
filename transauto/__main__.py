import logging
import sys
from pathlib import Path

from PySide6.QtGui import QActionGroup, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .build_dictionary import DATABASE, build
from .overlay import Overlay
from .settings import load_monitor, save_monitor
from .translator import Translator
from .watcher import Watcher

ICON = Path(__file__).parent / "icon.ico"


def add_monitor_choices(menu, screens, watcher):
    def choose(position):
        watcher.only = position
        save_monitor(position)

    group = QActionGroup(menu)
    choices = {None: "All monitors"}
    for number, (position, screen) in enumerate(screens.items(), 1):
        size = screen.size() * screen.devicePixelRatio()
        choices[position] = f"Monitor {number} ({size.width()}x{size.height()})"
    for position, name in choices.items():
        action = group.addAction(menu.addAction(name))
        action.setCheckable(True)
        action.setChecked(position == watcher.only)
        action.triggered.connect(lambda checked, position=position: choose(position))


def main():
    logging.basicConfig(level=logging.WARNING)
    if not DATABASE.exists():
        build()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    screens = {(screen.geometry().x(), screen.geometry().y()): screen for screen in app.screens()}
    translator = Translator()
    overlays = {}
    for position, screen in screens.items():
        overlays[position] = Overlay(screen, translator.get)
        overlays[position].show()

    chosen = load_monitor()
    # The saved monitor may have been unplugged since
    watcher = Watcher(chosen if chosen in screens else None)

    def show(position, entries):
        overlays[position].show_entries(entries)
        translator.request(position, [entry.block.text for entry in overlays[position].entries])

    watcher.changed.connect(show)
    translator.translated.connect(lambda: [overlay.refresh() for overlay in overlays.values()])

    menu = QMenu()
    visible = menu.addAction("Overlay")
    visible.setCheckable(True)
    visible.setChecked(True)
    visible.toggled.connect(lambda shown: [overlay.setVisible(shown) for overlay in overlays.values()])
    menu.addSeparator()
    add_monitor_choices(menu, screens, watcher)
    menu.addSeparator()
    menu.addAction("Quit").triggered.connect(app.quit)
    tray = QSystemTrayIcon(QIcon(str(ICON)))
    tray.setToolTip("Transauto")
    tray.setContextMenu(menu)
    tray.show()

    watcher.start()
    translator.start()
    status = app.exec()
    watcher.requestInterruption()
    translator.stop()
    watcher.wait()
    translator.wait()
    sys.exit(status)


if __name__ == "__main__":
    main()
