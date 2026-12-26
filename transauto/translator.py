import logging
from threading import Condition

from PySide6.QtCore import QThread, Signal

from .cache import Cache
from .engines import is_model, open_engine
from .paths import DATA

MODELS = DATA / "models"


def model_choices():
    if not MODELS.exists():
        return {}
    return {path.name: path.name.removesuffix(".gguf") for path in sorted(MODELS.iterdir()) if is_model(path)}


def identity(model):
    path = MODELS / model
    weights = path / "model.bin" if path.is_dir() else path
    # A file replaced under the same name must not answer with the old one's translations
    return f"{model} {weights.stat().st_size}" if weights.exists() else model


class Translator(QThread):
    translated = Signal()

    def __init__(self, model):
        super().__init__()
        self.cache = Cache(DATA / "translations.db")
        self.wanted = []
        self.stopping = False
        self.condition = Condition()
        self.use(model)

    def get(self, text):
        return self.model and self.cache.get(self.identity, text) or ""

    def use(self, model):
        with self.condition:
            self.model = model
            self.identity = model and identity(model)
            self.wanted = []
            self.condition.notify()

    def request(self, source, texts):
        missing = [text for text in texts if self.model and self.cache.get(self.identity, text) is None]
        with self.condition:
            # Text that has left a monitor is no longer worth translating
            kept = [item for item in self.wanted if item[0] != source]
            self.wanted = kept + [(source, text) for text in missing]
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopping = True
            self.condition.notify()

    def run(self):
        while not self.stopping:
            model = self.model
            if model:
                self._run_model(model)
            with self.condition:
                self.condition.wait_for(lambda: self.stopping or self.model != model)

    def _run_model(self, model):
        def cancelled():
            return self.stopping or self.model != model

        try:
            engine = open_engine(MODELS / model, cancelled)
        except Exception:
            logging.exception("Translation is off, %s did not load", model)
            return
        try:
            self._serve(engine, identity(model), cancelled)
        finally:
            engine.close()

    def _serve(self, engine, model, cancelled):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.wanted or cancelled())
                if cancelled():
                    return
                _, text = self.wanted.pop(0)
            if self.cache.get(model, text) is not None:
                continue
            try:
                self.cache.put(model, text, engine.translate(text))
            except Exception:
                logging.exception("Translation failed")
                continue
            self.translated.emit()
