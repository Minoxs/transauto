import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QActionGroup, QIcon
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QSystemTrayIcon

from . import settings
from .build_dictionary import DATABASE, build
from .overlay import Overlay
from .paths import DATA, FROZEN, PACKAGE
from .translator import CLAUDE_KIND, Translator, model_kinds, takes_context
from .watcher import Watcher

ICON = PACKAGE / "icon.ico"


def add_choices(menu, group, choices, current, choose):
    for value, name in choices.items():
        action = group.addAction(menu.addAction(name))
        action.setCheckable(True)
        action.setChecked(value == current)
        action.triggered.connect(lambda checked, value=value: choose(value))


def add_model_menu(menu, kinds, current, choose):
    group = QActionGroup(menu)
    add_choices(menu, group, {None: "Off"}, current, choose)
    for kind, models in kinds.items():
        if not models:
            continue
        menu.addSeparator()
        menu.addAction(kind).setEnabled(False)
        add_choices(menu, group, models, current, choose)


def ask_context(context):
    dialog = QInputDialog()
    dialog.setWindowFlag(Qt.WindowStaysOnTopHint)
    dialog.setWindowTitle("Transauto")
    dialog.setLabelText("Context")
    dialog.setOption(QInputDialog.UsePlainTextEditForTextInput)
    dialog.setTextValue(context)
    return dialog.textValue().strip() if dialog.exec() else context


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
    app.setWindowIcon(QIcon(str(ICON)))
    screens = {(screen.geometry().x(), screen.geometry().y()): screen for screen in app.screens()}
    saved = settings.load()
    kinds = model_kinds()
    # Claude has to be chosen, so only a local model can be the default
    default = next((model for kind, models in kinds.items() for model in models if kind != CLAUDE_KIND), None)
    translator = Translator(saved.get("model", default), saved.get("fallback"), saved.get("context", ""))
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

    def configure(**changes):
        chosen = {"model": translator.model, "fallback": translator.fallback, "context": translator.context, **changes}
        translator.use(**chosen)
        for name, value in chosen.items():
            settings.save(name, value)
        context_action.setEnabled(takes_context(translator.model) or takes_context(translator.fallback))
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
    add_choices(menu, QActionGroup(menu), monitor_choices(screens), watcher.only, choose_monitor)
    menu.addSeparator()
    add_model_menu(menu.addMenu("Translation"), kinds, translator.model, lambda model: configure(model=model))
    add_model_menu(menu.addMenu("Fallback"), kinds, translator.fallback, lambda model: configure(fallback=model))
    context_action = menu.addAction("Context...")
    context_action.setEnabled(takes_context(translator.model) or takes_context(translator.fallback))
    context_action.triggered.connect(lambda: configure(context=ask_context(translator.context)))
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
