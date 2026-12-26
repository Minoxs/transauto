# transauto

Reads the Japanese on your screen and puts the kana, romaji and an English translation right next to it.

I'm relearning kana and wanted to play games in Japanese without alt-tabbing to a dictionary every line. It watches the screen, not the game, so it should work on anything that shows text: games, browsers, videos. OCR, dictionary and translation all run on your machine, and nothing on your screen gets sent anywhere unless you pick Claude to translate.

**Windows only**, and it needs Windows 10 2004 or newer.

## Install

Needs Python 3.12.

```powershell
git clone https://github.com/Minoxs/transauto.git
cd transauto
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The OCR models and the dictionary download themselves on the first run.

## Translation

Bring your own model. Without one you still get the kana, romaji and definitions. Put it in `data\models`, and it shows up in the tray under whatever you named it. Three types work:

- **LLMs**, as a `.gguf` file. These also need [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) unpacked into `data\llama`, the Windows CPU build.
- **Plain translation models**, as a [CTranslate2](https://github.com/OpenNMT/CTranslate2) folder with its SentencePiece tokenizers inside. Japanese to English only.
- **Claude**, through [Claude Code](https://code.claude.com/docs). Nothing to put in `data`, it's in the tray if you have the native Windows install.

**Claude uses your Claude subscription.** Every new line of text counts against your usage limits, the same ones Claude Code uses. It also means **every bit of Japanese on the monitors you're watching gets sent to Anthropic**, not just the game's.

```
data
├── llama
│   └── llama-server.exe
└── models
    ├── Some LLM.gguf
    └── Some translation model
        ├── config.json
        ├── model.bin
        ├── source.spm
        └── target.spm
```

You can also pick a fallback, any of the above, for when the main one fails: no internet, out of usage, broken model. The main one gets another try a minute later.

Claude and most LLMs take context, under Context in the tray. Tell it what you're playing, who is talking or how a name is read, and it translates with that in mind.

Local models run on the CPU while you play, so go small. The LLMs I use are under 2B parameters. Plain models are a lot faster and lighter, but how good they are varies wildly.

## Usage

Run games in borderless windowed. An overlay can't draw over exclusive fullscreen.

```powershell
.venv\Scripts\python.exe -m transauto
```

Labels show up a second or two after the text does. The overlay is click-through, so just keep playing. Point at a Japanese word to get its dictionary form and definitions.

| Color  | Meaning                                                          |
|--------|------------------------------------------------------------------|
| White  | Kana, when the text has kanji.                                   |
| Blue   | Romaji.                                                          |
| Green  | English translation.                                             |
| Orange | The two OCR engines read it differently, so it's probably wrong. |

Everything else is in the tray icon: hide the overlay, pick a single monitor, change the translation, its fallback or its context, quit.

**The overlay doesn't show up in screenshots or recordings.** It hides itself from screen capture, otherwise it would end up reading its own labels.

## Executable

If you don't want to start it from a terminal, this builds `dist\transauto\transauto.exe`. It's around 600 MB, most of it dictionaries and OpenCV.

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

It reads its own `data` folder, the one next to the exe, so put `llama` and `models` in there. Building again leaves that folder alone.

## Accuracy

**Please don't learn from the green text.** Models small enough to run next to a game are confidently wrong all the time. For `手札確認` (check hand), one told me "I got my hand" and the other "Checking the notebook". It's there to give you the gist.

The readings are a lot better, but not perfect. Stylized fonts trip the OCR, small kana get read as full-size ones, and the definitions are the likeliest dictionary entry, not the one that fits the sentence. Vertical text is untested.

`tests/compare_ocr.py` is what I used to pick the OCR engines. It has its own requirements because one of the engines drags PyTorch in. Put screenshots in `tests/samples`, each with a `.txt` of the same name holding the correct text, and it scores them all.

```powershell
.venv\Scripts\python.exe -m pip install -r tests\requirements.txt
.venv\Scripts\python.exe tests\compare_ocr.py
```

## Performance

It runs on the CPU, so the GPU is left to your game. On my i5-12400F it uses up to 20% CPU or so while text keeps changing and a lot less when it doesn't, and the game I tested stayed at 60 FPS. Expect about 1 GB of RAM, plus whatever your translation model needs.

## Credits

The hard parts are other people's work:

- [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) and [meikiocr](https://pypi.org/project/meikiocr/) read the text.
- [SudachiPy](https://github.com/WorksApplications/SudachiPy) splits it into words.
- [JMdict](https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project) has the definitions, through [jmdict-simplified](https://github.com/scriptin/jmdict-simplified). It belongs to the [Electronic Dictionary Research and Development Group](https://www.edrdg.org/) and is used under [their license](https://www.edrdg.org/edrdg/licence.html).
- [llama.cpp](https://github.com/ggml-org/llama.cpp) and [CTranslate2](https://github.com/OpenNMT/CTranslate2) run the translation models.

## AI disclosure

This is entirely AI-written, this README included. I said what I wanted, complained until it did that, and tested it by playing. It is a personal tool, not production-ready software, and it sits there reading everything on your screen, so use it at your own risk.

The translations are AI too, and so is the "correct" text the OCR engines were scored against. It's slop all the way down, but it does let me play my game.
