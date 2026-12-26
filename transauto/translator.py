import json
import logging
import socket
import subprocess
import time
import urllib.request
from threading import Condition

from PySide6.QtCore import QThread, Signal

from .cache import Cache
from .job import tie_to_this_process
from .paths import DATA

SERVER = DATA / "llama" / "llama-server.exe"
MODELS = DATA / "models"
DEFAULT_MODEL = "LFM2.gguf"
NAMES = {DEFAULT_MODEL: "Faster", "Hy-MT2-1.8B-Q4_K_M.gguf": "More accurate"}
THREADS = 4
START_TIMEOUT = 120
PROMPT = (
    "Translate the following text into English. "
    "Note that you should only output the translated result without any additional explanation:\n\n"
)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def model_choices():
    files = {path.name: path.stem for path in sorted(MODELS.glob("*.gguf"))}
    known = {file: name for file, name in NAMES.items() if file in files}
    return {None: "Off", **known, **{file: name for file, name in files.items() if file not in known}}


def conversation(model, text):
    if model.lower().startswith("lfm2"):
        return [{"role": "system", "content": "Translate to English."}, {"role": "user", "content": text}]
    return [{"role": "user", "content": PROMPT + text}]


class Translator(QThread):
    translated = Signal()

    def __init__(self, model):
        super().__init__()
        self.model = model
        self.cache = Cache(DATA / "translations.db")
        self.wanted = []
        self.stopping = False
        self.condition = Condition()

    def get(self, text):
        return self.model and self.cache.get(self.model, text) or ""

    def use(self, model):
        with self.condition:
            self.model = model
            self.wanted = []
            self.condition.notify()

    def request(self, source, texts):
        model = self.model
        missing = [text for text in texts if model and self.cache.get(model, text) is None]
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
        missing = [path for path in (SERVER, MODELS / model) if not path.exists()]
        if missing:
            logging.warning("Translation is off, missing %s", " and ".join(map(str, missing)))
            return
        port = free_port()
        command = [SERVER, "-m", MODELS / model, "--host", "127.0.0.1", "--port", str(port)]
        command += ["-t", str(THREADS), "-c", "2048", "-np", "1", "-ngl", "0", "--jinja", "--load-mode", "none"]
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        )
        self.job = tie_to_this_process(process)
        self.address = f"http://127.0.0.1:{port}"
        try:
            if self._wait_until_loaded(process, model):
                self._serve(model)
        finally:
            process.kill()

    def _wait_until_loaded(self, process, model):
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self.stopping or self.model != model:
                return False
            if process.poll() is not None:
                break
            try:
                urllib.request.urlopen(f"{self.address}/health", timeout=1).close()
                return True
            except OSError:
                time.sleep(0.3)
        logging.error("The translator did not start")
        return False

    def _serve(self, model):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.wanted or self.stopping or self.model != model)
                if self.stopping or self.model != model:
                    return
                _, text = self.wanted.pop(0)
            if self.cache.get(model, text) is not None:
                continue
            try:
                self.cache.put(model, text, self._translate(model, text))
            except Exception:
                logging.exception("Translation failed")
                continue
            self.translated.emit()

    def _translate(self, model, text):
        body = {
            "messages": conversation(model, text),
            "temperature": 0,
            "max_tokens": 160,
        }
        request = urllib.request.Request(
            f"{self.address}/v1/chat/completions",
            json.dumps(body).encode(),
            {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            answer = json.load(response)["choices"][0]["message"]["content"]
        # The model was trained on subtitles and marks speakers with dashes
        return " ".join(answer.removeprefix("- ").replace(" - ", " ").split())
