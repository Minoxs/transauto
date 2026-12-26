import json
import logging
import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from threading import Condition

from PySide6.QtCore import QThread, Signal

from .job import tie_to_this_process

DATA = Path(__file__).parent.parent / "data"
SERVER = DATA / "llama" / "llama-server.exe"
MODEL = DATA / "models" / "LFM2.gguf"
THREADS = 4
START_TIMEOUT = 120
PROMPT = "Translate to English."


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Translator(QThread):
    translated = Signal()

    def __init__(self):
        super().__init__()
        self.finished_texts = {}
        self.wanted = []
        self.stopping = False
        self.condition = Condition()

    def get(self, text):
        return self.finished_texts.get(text, "")

    def request(self, source, texts):
        with self.condition:
            # Text that has left a monitor is no longer worth translating
            kept = [item for item in self.wanted if item[0] != source]
            self.wanted = kept + [(source, text) for text in texts if text not in self.finished_texts]
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopping = True
            self.condition.notify()

    def run(self):
        missing = [path for path in (SERVER, MODEL) if not path.exists()]
        if missing:
            logging.warning("Translation is off, missing %s", " and ".join(map(str, missing)))
            return
        port = free_port()
        command = [SERVER, "-m", MODEL, "--host", "127.0.0.1", "--port", str(port)]
        command += ["-t", str(THREADS), "-c", "2048", "-np", "1", "-ngl", "0", "--jinja"]
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        )
        self.job = tie_to_this_process(process)
        self.address = f"http://127.0.0.1:{port}"
        try:
            if self._wait_until_loaded(process):
                self._serve()
        finally:
            process.kill()

    def _wait_until_loaded(self, process):
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline and not self.stopping:
            if process.poll() is not None:
                break
            try:
                urllib.request.urlopen(f"{self.address}/health", timeout=1).close()
                return True
            except OSError:
                time.sleep(0.3)
        if not self.stopping:
            logging.error("The translator did not start")
        return False

    def _serve(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.wanted or self.stopping)
                if self.stopping:
                    return
                _, text = self.wanted.pop(0)
            if text in self.finished_texts:
                continue
            try:
                self.finished_texts[text] = self._translate(text)
            except Exception:
                logging.exception("Translation failed")
                continue
            self.translated.emit()

    def _translate(self, text):
        body = {
            "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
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
