import hashlib
import logging
import time
from threading import Condition

from PySide6.QtCore import QThread, Signal

from . import claude, engines
from .cache import Cache, fold
from .engines import is_language_model, is_translation_model, open_engine
from .paths import DATA

MODELS = DATA / "models"
RETRY_AFTER = 60
CLAUDE_KIND = "Claude (uses your Claude subscription)"


def local_models(is_kind):
    if not MODELS.exists():
        return {}
    return {path.name: path.name.removesuffix(".gguf") for path in sorted(MODELS.iterdir()) if is_kind(path)}


def model_kinds():
    return {
        "Plain models": local_models(is_translation_model),
        "LLMs": local_models(is_language_model),
        CLAUDE_KIND: claude.choices(),
    }


def takes_context(model):
    return bool(model) and (model in claude.CHOICES or engines.takes_context(MODELS / model))


def identity(model, context):
    if context and takes_context(model):
        digest = hashlib.sha256(context.encode()).hexdigest()[:16]
        return f"{identity(model, '')} {digest}"
    path = MODELS / model
    weights = path / "model.bin" if path.is_dir() else path
    # A file replaced under the same name must not answer with the old one's translations
    return f"{model} {weights.stat().st_size}" if weights.exists() else model


class Worker:
    """One model, opened when first needed and left alone for a while after it fails"""

    def __init__(self, model, context, cache, cancelled):
        self.model = model
        self.context = context
        self.identity = identity(model, context)
        self.cache = cache
        self.cancelled = cancelled
        self.batch = claude.Claude.BATCH if model in claude.CHOICES else 1
        self.engine = None
        self.retry_at = 0
        self.declined = set()

    def resting(self):
        return time.monotonic() < self.retry_at

    def open(self):
        if self.engine or self.resting():
            return
        try:
            if self.model in claude.CHOICES:
                self.engine = claude.Claude(self.model, self.context)
            else:
                self.engine = open_engine(MODELS / self.model, self.context, self.cancelled)
        except Exception:
            self._fail()

    def close(self):
        if self.engine:
            self.engine.close()
        self.engine = None

    def translate(self, texts):
        """Returns the texts it has no translation for"""
        missing = self._missing(texts)
        wanted = [text for text in missing if fold(text) not in self.declined]
        if not wanted:
            return missing
        self.open()
        if not self.engine or self.cancelled():
            return missing
        try:
            translations = self.engine.translate(wanted)
        except Exception:
            self._fail()
            return missing
        for text, translation in zip(wanted, translations):
            if translation is None:
                self.declined.add(fold(text))
                continue
            self.cache.put(self.identity, text, translation)
        return self._missing(texts)

    def _missing(self, texts):
        return [text for text in texts if self.cache.get(self.identity, text) is None]

    def _fail(self):
        logging.exception("%s failed", self.model)
        self.close()
        self.retry_at = time.monotonic() + RETRY_AFTER


class Translator(QThread):
    translated = Signal()

    def __init__(self, model, fallback, context):
        super().__init__()
        self.cache = Cache(DATA / "translations.db")
        self.wanted = []
        self.stopping = False
        self.condition = Condition()
        self.use(model, fallback, context)

    def get(self, text):
        if not self.model:
            return ""
        translation = self.cache.get(self.identity, text)
        if translation is None and fold(text) in self.covered:
            translation = self.cache.get(self.fallback_identity, text)
        return translation or ""

    def use(self, model, fallback, context):
        with self.condition:
            self.model = model
            self.fallback = fallback
            self.context = context
            self.identity = model and identity(model, context)
            self.fallback_identity = fallback and identity(fallback, context)
            # Texts the fallback had to translate
            self.covered = set()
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
            chosen = self.model, self.fallback, self.context

            def cancelled():
                return self.stopping or (self.model, self.fallback, self.context) != chosen

            if self.model:
                self._serve(*chosen, cancelled)
            with self.condition:
                self.condition.wait_for(cancelled)

    def _serve(self, model, fallback, context, cancelled):
        main = Worker(model, context, self.cache, cancelled)
        spare = Worker(fallback, context, self.cache, cancelled) if fallback and fallback != model else None
        main.open()
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.wanted or cancelled())
                    if cancelled():
                        return
                    batch = spare.batch if spare and main.resting() else main.batch
                    texts = [text for _, text in self.wanted[:batch]]
                    del self.wanted[:batch]
                left = main.translate(texts)
                self.translated.emit()
                if spare:
                    self._cover(spare, left, cancelled)
        finally:
            main.close()
            if spare:
                spare.close()

    def _cover(self, spare, texts, cancelled):
        for start in range(0, len(texts), spare.batch):
            batch = texts[start : start + spare.batch]
            spare.translate(batch)
            if cancelled():
                return
            self.covered.update(fold(text) for text in batch)
            self.translated.emit()
