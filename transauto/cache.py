import sqlite3
import time
import unicodedata
from threading import Lock

SIZE_LIMIT = 500 * 1024 * 1024
DROPPED_AT_ONCE = 1000
DAY = 24 * 60 * 60
# Pairs the OCR mixes up from one reading of a text to the next
LOOKALIKES = str.maketrans(
    "ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶへべぺりー―—–‐-〜~",
    "あいうえおつやゆよわアイウエオツヤユヨワカケヘベペリ一一一一一一一一",
)


def fold(text):
    text = unicodedata.normalize("NFKC", text).translate(LOOKALIKES)
    return "".join(char for char in text if unicodedata.category(char)[0] not in "PZ")


class Cache:
    """Translations by model, dropping the ones unseen for longest when full"""

    def __init__(self, path, size_limit=SIZE_LIMIT):
        self.lock = Lock()
        self.size_limit = size_limit
        path.parent.mkdir(exist_ok=True)
        self.database = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.database.execute("PRAGMA journal_mode = WAL")
        self.database.execute("PRAGMA synchronous = NORMAL")
        self.database.execute(
            "CREATE TABLE IF NOT EXISTS translation "
            "(model TEXT, text TEXT, translation TEXT, seen INTEGER, PRIMARY KEY (model, text)) WITHOUT ROWID"
        )
        self.database.execute("CREATE INDEX IF NOT EXISTS translation_seen ON translation (seen)")

    def get(self, model, text):
        key = model, fold(text)
        now = int(time.time())
        with self.lock:
            row = self.database.execute(
                "SELECT translation, seen FROM translation WHERE model = ? AND text = ?", key
            ).fetchone()
            if row is None:
                return None
            if now - row[1] > DAY:
                self.database.execute("UPDATE translation SET seen = ? WHERE model = ? AND text = ?", (now, *key))
            return row[0]

    def put(self, model, text, translation):
        with self.lock:
            self.database.execute(
                "INSERT OR REPLACE INTO translation VALUES (?, ?, ?, ?)",
                (model, fold(text), translation, int(time.time())),
            )
            if self._size() > self.size_limit:
                self.database.execute(
                    "DELETE FROM translation WHERE (model, text) IN (SELECT model, text FROM translation "
                    "ORDER BY seen LIMIT ?)",
                    (DROPPED_AT_ONCE,),
                )

    def _size(self):
        pages, free, page_size = (
            self.database.execute(f"PRAGMA {name}").fetchone()[0]
            for name in ("page_count", "freelist_count", "page_size")
        )
        return (pages - free) * page_size
