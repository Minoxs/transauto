import io
import json
import sqlite3
import urllib.request
import zipfile
from pathlib import Path

RELEASE = "3.6.2%2B20261221203755"
URL = f"https://github.com/scriptin/jmdict-simplified/releases/download/{RELEASE}/jmdict-eng-{RELEASE}.json.zip"
DATABASE = Path(__file__).parent.parent / "data" / "jmdict.db"


def build():
    with urllib.request.urlopen(URL, timeout=60) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    entries = json.loads(archive.read(archive.namelist()[0]))["words"]

    DATABASE.parent.mkdir(exist_ok=True)
    partial = DATABASE.with_suffix(".partial")
    partial.unlink(missing_ok=True)
    database = sqlite3.connect(partial)
    database.execute("CREATE TABLE entry (id INTEGER PRIMARY KEY, content TEXT NOT NULL)")
    database.execute("CREATE TABLE form (text TEXT NOT NULL, entry INTEGER NOT NULL)")
    for entry in entries:
        identifier = int(entry["id"])
        content = {
            "kanji": [[form["text"], form["common"]] for form in entry["kanji"]],
            "kana": [[form["text"], form["common"]] for form in entry["kana"]],
            "senses": [
                {
                    "pos": sense["partOfSpeech"],
                    "misc": sense["misc"],
                    "gloss": [gloss["text"] for gloss in sense["gloss"]],
                }
                for sense in entry["sense"]
            ],
        }
        database.execute("INSERT INTO entry VALUES (?, ?)", (identifier, json.dumps(content, ensure_ascii=False)))
        forms = {form["text"] for form in entry["kanji"] + entry["kana"]}
        database.executemany("INSERT INTO form VALUES (?, ?)", [(form, identifier) for form in forms])
    database.execute("CREATE INDEX form_text ON form (text)")
    database.commit()
    database.close()
    partial.replace(DATABASE)
    print(f"{len(entries)} entries in {DATABASE}")


if __name__ == "__main__":
    build()
