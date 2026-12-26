import json
import socket
import struct
import subprocess
import time
import urllib.request

from .job import tie_to_this_process
from .paths import DATA

SERVER = DATA / "llama" / "llama-server.exe"
THREADS = 4
START_TIMEOUT = 120
LONGEST_ANSWER = 160
CONTEXT = "Use this context to translate, but do not translate the context itself:\n{}\n\n"
PROMPT = (
    "Translate the following text into English. "
    "Note that you should only output the translated result without any additional explanation:\n\n"
)


def is_language_model(path):
    return path.suffix == ".gguf"


def is_translation_model(path):
    return (path / "model.bin").exists()


def takes_context(path):
    # LFM2 only follows the one instruction it was trained with
    return is_language_model(path) and path.exists() and architecture(path) != "lfm2"


def open_engine(path, context, cancelled):
    if is_language_model(path):
        return LanguageModel(path, context, cancelled)
    return TranslationModel(path)


def architecture(path):
    with open(path, "rb") as file:
        file.seek(24)
        name = file.read(*struct.unpack("<Q", file.read(8)))
        file.seek(4, 1)
        value = file.read(*struct.unpack("<Q", file.read(8)))
    return value.decode() if name == b"general.architecture" else ""


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class LanguageModel:
    """An LLM in a GGUF file, run by llama.cpp"""

    def __init__(self, path, context, cancelled):
        self.context = CONTEXT.format(context) if context else ""
        self.architecture = architecture(path)
        port = free_port()
        command = [SERVER, "-m", path, "--host", "127.0.0.1", "--port", str(port)]
        command += ["-t", str(THREADS), "-c", "2048", "-np", "1", "-ngl", "0", "--jinja", "--load-mode", "none"]
        self.process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        )
        self.address = f"http://127.0.0.1:{port}"
        try:
            self.job = tie_to_this_process(self.process)
            self._wait_until_loaded(cancelled)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.process.kill()

    def translate(self, texts):
        return [self._translate(text) for text in texts]

    def _translate(self, text):
        body = {"messages": self._conversation(text), "temperature": 0, "max_tokens": LONGEST_ANSWER}
        request = urllib.request.Request(
            f"{self.address}/v1/chat/completions",
            json.dumps(body).encode(),
            {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            answer = json.load(response)["choices"][0]["message"]["content"]
        if self.architecture != "lfm2":
            return " ".join(answer.split())
        # It was trained on subtitles and marks speakers with dashes
        return " ".join(answer.removeprefix("- ").replace(" - ", " ").split())

    def _conversation(self, text):
        if self.architecture == "lfm2":
            return [{"role": "system", "content": "Translate to English."}, {"role": "user", "content": text}]
        return [{"role": "user", "content": self.context + PROMPT + text}]

    def _wait_until_loaded(self, cancelled):
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline and not cancelled():
            if self.process.poll() is not None:
                raise RuntimeError("llama.cpp could not load the model")
            try:
                urllib.request.urlopen(f"{self.address}/health", timeout=1).close()
                return
            except OSError:
                time.sleep(0.3)
        if not cancelled():
            raise TimeoutError("The model took too long to load")


class TranslationModel:
    """A plain translation model in a CTranslate2 folder, with its SentencePiece tokenizers"""

    def __init__(self, path):
        from ctranslate2 import Translator
        from sentencepiece import SentencePieceProcessor

        tokenizers = [*path.rglob("*.spm"), *path.rglob("*.model")]
        self.source = SentencePieceProcessor(str(pick(tokenizers, "source", "ja")))
        self.target = SentencePieceProcessor(str(pick(tokenizers, "target", "en")))
        config = json.loads((path / "config.json").read_text(encoding="utf-8"))
        self.ending = [] if config.get("add_source_eos") else [config.get("eos_token", "</s>")]
        self.model = Translator(str(path), device="cpu", compute_type="int8", intra_threads=THREADS)

    def close(self):
        self.model.unload_model()

    def translate(self, texts):
        return [self._translate(text) for text in texts]

    def _translate(self, text):
        tokens = self.source.encode(text, out_type=str) + self.ending
        result = self.model.translate_batch([tokens], beam_size=5, max_decoding_length=LONGEST_ANSWER)
        return self.target.decode(result[0].hypotheses[0])


def pick(paths, *names):
    for name in names:
        for path in paths:
            if name in path.name.split("."):
                return path
    raise FileNotFoundError(f"No {names[0]} tokenizer among {[path.name for path in paths]}")
