import re
import unicodedata
from dataclasses import dataclass, field

from rapidfuzz.distance import Levenshtein

from .words import JAPANESE

THREADS = 4
LOWEST_SCORE = 0.6
HIRAGANA = re.compile(r"[\u3041-\u3096ー]+")
LINE_START = "「『※・"
# A long vowel mark needs a kana before it, so a lone one is the kanji for one
MISREAD_ONE = re.compile(r"(?<![\u3041-\u3096\u30a1-\u30faー])ー")


@dataclass
class Box:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.bottom - self.top

    @property
    def middle(self):
        return (self.top + self.bottom) / 2

    def union(self, other):
        return Box(
            min(self.left, other.left),
            min(self.top, other.top),
            max(self.right, other.right),
            max(self.bottom, other.bottom),
        )

    def shared(self, other):
        width = min(self.right, other.right) - max(self.left, other.left)
        height = min(self.bottom, other.bottom) - max(self.top, other.top)
        return max(width, 0) * max(height, 0)


@dataclass
class Line:
    box: Box
    text: str
    uncertain: set[int] = field(default_factory=set)


@dataclass
class Block:
    lines: list[Line]

    @property
    def text(self):
        return "".join(line.text for line in self.lines)

    @property
    def box(self):
        box = self.lines[0].box
        for line in self.lines[1:]:
            box = box.union(line.box)
        return box

    @property
    def uncertain(self):
        found = set()
        offset = 0
        for line in self.lines:
            found.update(offset + index for index in line.uncertain)
            offset += len(line.text)
        return found

    def index_at(self, x, y):
        offset = 0
        for line in self.lines:
            box = line.box
            if box.left <= x < box.right and box.top <= y < box.bottom:
                return offset + int((x - box.left) / box.width * len(line.text))
            offset += len(line.text)
        return None


def same_line(box, other):
    if max(box.height, other.height) > min(box.height, other.height) * 1.8:
        return False
    overlap = min(box.bottom, other.bottom) - max(box.top, other.top)
    if overlap < min(box.height, other.height) * 0.5:
        return False
    return min(box.right, other.right) > max(box.left, other.left)


def merge(boxes):
    merged = []
    for box in boxes:
        while match := next((other for other in merged if same_line(box, other)), None):
            merged.remove(match)
            box = box.union(match)
        merged.append(box)
    return merged


def is_artwork(line):
    positions, _ = comparable(line.text)
    return len(positions) <= 2 and line.uncertain.issuperset(positions)


def is_furigana(line, lines):
    if not HIRAGANA.fullmatch(line.text):
        return False
    box = line.box
    for other in lines:
        if other.box.height < box.height * 1.5:
            continue
        beside = other.box.left <= (box.left + box.right) / 2 <= other.box.right
        if beside and abs(other.box.top - box.bottom) < other.box.height * 0.5:
            return True
    return False


def continues(previous, line):
    if line.text[0] in LINE_START:
        return False
    if max(previous.box.height, line.box.height) > min(previous.box.height, line.box.height) * 1.4:
        return False
    if abs(line.box.left - previous.box.left) > line.box.height:
        return False
    if not -line.box.height * 0.3 < line.box.top - previous.box.bottom < line.box.height * 0.8:
        return False
    # A wrapped line fills its box, unlike the short entries of a menu
    return len(previous.text) >= 8 and previous.box.width > line.box.width * 0.7


def group(lines):
    blocks = []
    for line in sorted(lines, key=lambda line: line.box.middle):
        block = next((block for block in blocks if continues(block.lines[-1], line)), None)
        if block:
            block.lines.append(line)
            continue
        blocks.append(Block([line]))
    return blocks


def comparable(text):
    kept = [(index, char) for index, char in enumerate(text) if JAPANESE.match(char)]
    return [index for index, _ in kept], "".join(unicodedata.normalize("NFKC", char) for _, char in kept)


def disagreements(text, other):
    positions, left = comparable(text)
    _, right = comparable(other)
    uncertain = set()
    for operation in Levenshtein.opcodes(left, right):
        if operation.tag == "equal":
            continue
        start, end = operation.src_start, operation.src_end
        # Text only the other engine saw is charged to the character before the gap
        if operation.tag == "insert":
            start, end = max(start - 1, 0), max(start, 1)
        uncertain.update(positions[start:end])
    return uncertain


class Ocr:
    def __init__(self):
        from meikiocr import MeikiOCR
        from paddleocr import TextDetection, TextRecognition

        engine = {"engine": "onnxruntime", "engine_config": {"intra_op_num_threads": THREADS}}
        self.detector = TextDetection(model_name="PP-OCRv6_small_det", **engine)
        self.recognizer = TextRecognition(model_name="PP-OCRv6_small_rec", **engine)
        self.checker = MeikiOCR()

    def read(self, image):
        candidates = []
        for box in merge(self._detect(image)):
            crop = image[box.top : box.bottom, box.left : box.right]
            text = self.checker.run_recognition([crop])[0]["text"]
            # The checker is far faster, so it spares the recognizer from text in other languages
            if JAPANESE.search(text):
                candidates.append((box, crop, text))
        if not candidates:
            return []

        lines = []
        crops = [crop for _, crop, _ in candidates]
        for (box, _, other), result in zip(candidates, self.recognizer.predict(crops, batch_size=8)):
            text = MISREAD_ONE.sub("一", re.sub(r"\s+", "", result["rec_text"]))
            if result["rec_score"] < LOWEST_SCORE or not JAPANESE.search(text):
                continue
            line = Line(box, text, disagreements(text, other))
            if not is_artwork(line):
                lines.append(line)
        return group([line for line in lines if not is_furigana(line, lines)])

    def _detect(self, image):
        height, width = image.shape[:2]
        corners = [line["bbox"] for line in self.checker.run_detection(image)]
        for page in self.detector.predict(image):
            for polygon in page["dt_polys"]:
                xs, ys = zip(*polygon)
                corners.append([min(xs), min(ys), max(xs), max(ys)])
        for left, top, right, bottom in corners:
            box = Box(max(int(left), 0), max(int(top), 0), min(int(right), width), min(int(bottom), height))
            if box.width > 4 and box.height > 4:
                yield box
