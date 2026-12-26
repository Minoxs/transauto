import logging
import sys

from PySide6.QtGui import QActionGroup, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import settings
from .build_dictionary import DATABASE, build
from .overlay import Overlay
from .paths import DATA, FROZEN, PACKAGE
from .translator import DEFAULT_MODEL, MODELS, Translator
from .watcher import Watcher

ICON = PACKAGE / "icon.ico"


def add_choices(menu, choices, current, choose):
    group = QActionGroup(menu)
    for value, name in choices.items():
        action = group.addAction(menu.addAction(name))
        action.setCheckable(True)
        action.setChecked(value == current)
        action.triggered.connect(lambda checked, value=value: choose(value))


def monitor_choices(screens):
    choices = {None: "All monitors"}
    for number, (position, screen) in enumerate(screens.items(), 1):
        size = screen.size() * screen.devicePixelRatio()
        choices[position] = f"Monitor {number} ({size.width()}x{size.height()})"
    return choices


def main():
    if FROZEN:
        # A windowed executable has no console, so libraries that print would crash
        DATA.mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(DATA / "transauto.log", "w", encoding="utf-8", buffering=1)
    logging.basicConfig(level=logging.WARNING)
    if not DATABASE.exists():
        build()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    screens = {(screen.geometry().x(), screen.geometry().y()): screen for screen in app.screens()}
    saved = settings.load()
    translator = Translator(saved.get("model", DEFAULT_MODEL))
    overlays = {}
    for position, screen in screens.items():
        overlays[position] = Overlay(screen, translator.get)
        overlays[position].show()

    monitor = tuple(saved.get("monitor") or ())
    # The saved monitor may have been unplugged since
    watcher = Watcher(monitor if monitor in screens else None)

    def request_translation(position):
        translator.request(position, [entry.block.text for entry in overlays[position].entries])

    def show(position, entries):
        overlays[position].show_entries(entries)
        request_translation(position)

    def choose_monitor(position):
        watcher.only = position
        settings.save("monitor", position)

    def choose_model(model):
        translator.use(model)
        settings.save("model", model)
        for position, overlay in overlays.items():
            request_translation(position)
            overlay.refresh()

    watcher.changed.connect(show)
    translator.translated.connect(lambda: [overlay.refresh() for overlay in overlays.values()])

    menu = QMenu()
    visible = menu.addAction("Overlay")
    visible.setCheckable(True)
    visible.setChecked(True)
    visible.toggled.connect(lambda shown: [overlay.setVisible(shown) for overlay in overlays.values()])
    menu.addSeparator()
    add_choices(menu, monitor_choices(screens), watcher.only, choose_monitor)
    menu.addSeparator()
    models = {path.name: path.stem for path in sorted(MODELS.glob("*.gguf"))}
    add_choices(menu.addMenu("Translation"), {None: "Off", **models}, translator.model, choose_model)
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
