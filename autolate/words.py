import json
import re
import sqlite3
from dataclasses import dataclass, field

import jaconv
from sudachipy import Dictionary, SplitMode

from .build_dictionary import DATABASE
from .romaji import romanize

KANJI = re.compile(r"[\u3400-\u9fff々]")
JAPANESE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u30fc\u3400-\u9fff々]")
LONGEST_PHRASE = 6
# Sudachi prefers a rare reading for these
READINGS = {"手札": "てふだ"}
FUNCTIONAL = ("助詞", "助動詞")
SPOKEN = {"は": "わ", "へ": "え"}
POS_PREFIXES = {
    "名詞": ("n", "adj-na", "vs"),
    "代名詞": ("pn",),
    "動詞": ("v",),
    "形容詞": ("adj-i",),
    "形状詞": ("adj-na",),
    "副詞": ("adv",),
    "助詞": ("prt",),
    "助動詞": ("aux", "cop"),
    "接続詞": ("conj",),
    "連体詞": ("adj-pn",),
    "感動詞": ("int",),
    "接尾辞": ("suf", "n-suf"),
    "接頭辞": ("pref", "n-pref"),
}


@dataclass
class Word:
    surface: str
    reading: str
    romaji: str
    base: str
    uncertain: bool
    start: int
    end: int
    senses: list[str] = field(default_factory=list)

    @property
    def has_kanji(self):
        return bool(KANJI.search(self.surface))

    @property
    def is_japanese(self):
        return bool(JAPANESE.search(self.surface))


def attaches(token, head, previous):
    if head.part_of_speech()[0] not in ("動詞", "形容詞"):
        return False
    pos, detail = token.part_of_speech()[:2]
    if pos == "助動詞":
        # A copula after a verb starts a new phrase, as in やるじゃないか
        return token.dictionary_form() != "だ"
    if pos == "助詞":
        return detail == "接続助詞" and token.surface() in ("て", "で", "ば")
    if pos == "動詞" and detail == "非自立可能":
        return previous.surface() in ("て", "で") or token.normalized_form() == "過ぎる"
    return False


def reading_of(token):
    return READINGS.get(token.surface()) or jaconv.kata2hira(token.reading_form())


class Analyzer:
    def __init__(self):
        self.tokenizer = Dictionary().tokenizer()
        self.database = sqlite3.connect(DATABASE)

    def analyze(self, text, uncertain):
        tokens = list(self.tokenizer.tokenize(text, SplitMode.C))
        words = []
        index = 0
        while index < len(tokens):
            size, entry = self._phrase(tokens[index : index + LONGEST_PHRASE])
            if not entry:
                size = self._inflected(tokens, index)
            group = tokens[index : index + size]
            index += size

            start, end = group[0].begin(), group[-1].end()
            surface = text[start:end]
            if surface.isspace():
                continue
            words.append(self._word(surface, group, entry, uncertain))
        return words

    def _word(self, surface, group, entry, uncertain):
        head = group[0]
        reading = "".join(reading_of(token) for token in group)
        base = head.dictionary_form()
        pos = head.part_of_speech()[0]
        if entry:
            reading = jaconv.kata2hira(entry["kana"][0][0])
            base = surface
            pos = None
        if not KANJI.search(surface):
            reading = jaconv.kata2hira(surface)

        spoken = reading
        if group[-1].part_of_speech()[0] == "助詞":
            spoken = reading[:-1] + SPOKEN.get(reading[-1], reading[-1])
        start, end = head.begin(), group[-1].end()
        doubtful = any(index in uncertain for index in range(start, end))
        word = Word(surface, reading, romanize(spoken), base, doubtful, start, end)
        if not word.is_japanese:
            return word
        entry = entry or self._entry(head)
        if entry:
            word.senses = self._glosses(entry, pos)
        return word

    @staticmethod
    def _inflected(tokens, index):
        end = index + 1
        while end < len(tokens) and attaches(tokens[end], tokens[index], tokens[end - 1]):
            end += 1
        return end - index

    def _phrase(self, tokens):
        for size in range(len(tokens), 1, -1):
            group = tokens[:size]
            surface = "".join(token.surface() for token in group)
            if not all(JAPANESE.match(char) for char in surface):
                continue
            functional = [token.part_of_speech()[0] in FUNCTIONAL for token in group]
            if functional[0] and not all(functional):
                continue
            counter = group[-1].part_of_speech()[0] == "接尾辞"
            if not functional[0] and not counter and not KANJI.search(surface):
                continue
            entries = self._entries(surface)
            if functional[0]:
                entries = [entry for entry in entries if self._is_functional(entry)]
            if entries:
                return size, max(entries, key=lambda entry: self._rank(entry, surface, surface, None, None))
        return 1, None

    @staticmethod
    def _is_functional(entry):
        return any(tag.startswith(("prt", "exp", "aux", "conj", "cop")) for sense in entry["senses"] for tag in sense["pos"])

    def _entries(self, form):
        rows = self.database.execute(
            "SELECT content FROM entry JOIN form ON form.entry = entry.id WHERE form.text = ?", (form,)
        )
        return [json.loads(row[0]) for row in rows]

    def _entry(self, token):
        pos = token.part_of_speech()[0]
        normalized = token.normalized_form()
        reading = None
        if token.surface() == token.dictionary_form():
            reading = reading_of(token)
        for form in dict.fromkeys([token.dictionary_form(), normalized]):
            entries = self._entries(form)
            if entries:
                return max(entries, key=lambda entry: self._rank(entry, form, normalized, reading, pos))
        return None

    @staticmethod
    def _matches(sense, pos):
        return any(tag.startswith(POS_PREFIXES.get(pos, ())) for tag in sense["pos"])

    def _rank(self, entry, form, normalized, reading, pos):
        same_reading = any(jaconv.kata2hira(text) == reading for text, _ in entry["kana"])
        same_pos = any(self._matches(sense, pos) for sense in entry["senses"])
        canonical = any(text == normalized for text, _ in entry["kanji"])
        written_in_kana = not entry["kanji"] or any("uk" in sense["misc"] for sense in entry["senses"])
        natural = bool(KANJI.search(form)) or written_in_kana
        common = any(is_common for _, is_common in entry["kanji"] + entry["kana"])
        # JMdict has no frequencies, and everyday words tend to carry more senses
        return same_pos, same_reading, canonical, natural, common, len(entry["senses"])

    def _glosses(self, entry, pos):
        senses = sorted(entry["senses"], key=lambda sense: not self._matches(sense, pos))
        return ["; ".join(sense["gloss"]) for sense in senses[:3]]
