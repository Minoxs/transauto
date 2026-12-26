import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from threading import Timer

from .job import tie_to_this_process

CHOICES = {"claude:haiku": "Claude Haiku", "claude:sonnet": "Claude Sonnet"}
ANSWER_TIMEOUT = 20
# Every message is sent along with the conversation so far
LONGEST_CONVERSATION = 5000
PROMPT = (
    "Each message is a JSON array of Japanese texts from a screen, usually a game. "
    "Translate each into natural English. "
    "Output only a JSON array of the translations, same length and order, without a code fence."
)


def program():
    installed = Path.home() / ".local" / "bin" / "claude.exe"
    return shutil.which("claude.exe") or (installed if installed.exists() else None)


def choices():
    return CHOICES if program() else {}


def parse(answer, count):
    try:
        translations = json.loads(answer.strip().removeprefix("```json").removesuffix("```"))
    except ValueError:
        return None
    if not isinstance(translations, list) or len(translations) != count:
        return None
    if not all(isinstance(translation, str) for translation in translations):
        return None
    return [" ".join(translation.split()) for translation in translations]


class Claude:
    """A Claude model, through the Claude Code installed on this machine"""

    BATCH = 20

    def __init__(self, model, context):
        claude = program()
        if not claude:
            raise FileNotFoundError("Claude Code is not installed")
        command = [claude, "-p", "--model", model.removeprefix("claude:"), "--effort", "low"]
        # Whatever is on screen ends up in the conversation, so it gets no tools to misuse
        command += ["--safe-mode", "--strict-mcp-config", "--tools", "", "--no-session-persistence"]
        command += ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
        command += ["--system-prompt", f"{PROMPT}\n\nContext from the player:\n{context}" if context else PROMPT]
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            cwd=tempfile.gettempdir(),
            # Its own retries take minutes, and the fallback waits for them
            env={**os.environ, "CLAUDE_CODE_MAX_RETRIES": "1"},
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        )
        try:
            self.job = tie_to_this_process(self.process)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.process.kill()

    def translate(self, texts):
        translations = parse(self._ask(json.dumps(texts, ensure_ascii=False)), len(texts))
        if translations:
            return translations
        if len(texts) == 1:
            return [None]
        # One text it will not translate must not cost the others theirs
        return [self.translate([text])[0] for text in texts]

    def _ask(self, message):
        result = self._send(message)
        usage = result.get("usage", {})
        kinds = "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"
        if sum(usage.get(kind, 0) for kind in kinds) > LONGEST_CONVERSATION:
            self._send("/clear")
        return result.get("result") or ""

    def _send(self, message):
        line = {"type": "user", "message": {"role": "user", "content": message}}
        timer = Timer(ANSWER_TIMEOUT, self.process.kill)
        timer.start()
        try:
            self.process.stdin.write(json.dumps(line) + "\n")
            self.process.stdin.flush()
            for output in self.process.stdout:
                event = json.loads(output)
                if event["type"] != "result":
                    continue
                if event.get("is_error") and event.get("stop_reason") != "refusal":
                    raise RuntimeError(f"Claude Code failed: {event.get('result')}")
                return event
        finally:
            timer.cancel()
        raise RuntimeError("Claude Code closed or took too long")
