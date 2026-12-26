import argparse
import html
import json
import os
import statistics
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).parent
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def load_meiki():
    from meikiocr import MeikiOCR

    ocr = MeikiOCR()
    return lambda image: [line["text"] for line in ocr.run_ocr(image)]


def load_manga():
    # Transformers otherwise fetches a converted model on a thread that keeps the process alive
    os.environ["DISABLE_SAFETENSORS_CONVERSION"] = "1"

    import cv2
    from manga_ocr import MangaOcr
    from meikiocr import MeikiOCR
    from PIL import Image

    # manga-ocr only recognizes text, so it borrows the boxes found by meikiocr
    detector = MeikiOCR()
    recognizer = MangaOcr()

    def read(image):
        rgb = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        boxes = [box["bbox"] for box in detector.run_detection(image)]
        return [recognizer(rgb.crop(box)) for box in boxes if box[2] > box[0] and box[3] > box[1]]

    return read


def load_paddle(size):
    from paddleocr import PaddleOCR

    ocr = PaddleOCR(
        text_detection_model_name=f"PP-OCRv6_{size}_det",
        text_recognition_model_name=f"PP-OCRv6_{size}_rec",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        engine="onnxruntime",
    )
    return lambda image: [text for page in ocr.predict(image) for text in page["rec_texts"]]


ENGINES = {
    "meikiocr": load_meiki,
    "manga-ocr": load_manga,
    "paddle-small": lambda: load_paddle("small"),
    "paddle-medium": lambda: load_paddle("medium"),
}


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def accuracy(expected, lines):
    from rapidfuzz.distance import Levenshtein

    found = [normalize(line) for line in lines]
    total = sum(len(line) for line in expected)
    matched = 0
    for line in expected:
        best = max((Levenshtein.normalized_similarity(line, other) for other in found), default=0)
        matched += best * len(line)
    return matched / total


def read_expected(image_path):
    path = image_path.with_suffix(".txt")
    if not path.exists():
        return []
    lines = [normalize(line) for line in path.read_text(encoding="utf-8-sig").splitlines()]
    return [line for line in lines if line]


def run_engine(name, images, output, repeats):
    import cv2
    import numpy as np

    read = ENGINES[name]()
    results = {}
    for index, path in enumerate(images):
        # cv2.imread cannot open non-ASCII paths on Windows
        image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if index == 0:
            read(image)

        timings = []
        for _ in range(repeats):
            start = time.perf_counter()
            lines = read(image)
            timings.append((time.perf_counter() - start) * 1000)

        results[path.name] = {"lines": lines, "ms": statistics.median(timings)}
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


def write_report(images, results, report):
    parts = [
        "<!DOCTYPE html><html lang='ja'><meta charset='utf-8'><title>OCR comparison</title>",
        "<style>body{font:16px 'Yu Gothic UI',sans-serif;margin:2rem;background:#fff;color:#111}"
        "img{max-width:100%;max-height:70vh}table{border-collapse:collapse;margin:1rem 0 3rem}"
        "td,th{border:1px solid #bbb;padding:.5rem;text-align:left;vertical-align:top}</style>",
        "<h1>OCR comparison</h1>",
    ]
    for path in images:
        source = html.escape(os.path.relpath(path, report.parent).replace("\\", "/"))
        parts.append(f"<h2>{html.escape(path.name)}</h2><img src='{source}' alt=''>")
        parts.append("<table><tr><th>Engine</th><th>Accuracy</th><th>ms</th><th>Text</th></tr>")

        expected = read_expected(path)
        if expected:
            text = "<br>".join(html.escape(line) for line in expected)
            parts.append(f"<tr><th>expected</th><td></td><td></td><td>{text}</td></tr>")

        for name, pages in results.items():
            page = pages[path.name]
            score = f"{accuracy(expected, page['lines']):.1%}" if expected else ""
            text = "<br>".join(html.escape(line) for line in page["lines"])
            parts.append(f"<tr><th>{name}</th><td>{score}</td><td>{page['ms']:.0f}</td><td>{text}</td></tr>")
        parts.append("</table>")
    report.write_text("".join(parts), encoding="utf-8")


def print_summary(images, results):
    scored = [path for path in images if read_expected(path)]
    print(f"\n{'engine':<15}{'accuracy':>10}{'median ms':>11}{'worst ms':>10}")
    for name, pages in results.items():
        timings = [page["ms"] for page in pages.values()]
        scores = [accuracy(read_expected(path), pages[path.name]["lines"]) for path in scored]
        score = f"{statistics.mean(scores):.1%}" if scores else "n/a"
        print(f"{name:<15}{score:>10}{statistics.median(timings):>11.0f}{max(timings):>10.0f}")
    print(f"\n{len(scored)} of {len(images)} images scored")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=Path, default=ROOT / "samples")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--engines", nargs="+", choices=ENGINES, default=list(ENGINES))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--worker", choices=ENGINES, help=argparse.SUPPRESS)
    args = parser.parse_args()

    images = sorted(path for path in args.samples.glob("*") if path.suffix.lower() in IMAGE_SUFFIXES)
    if not images:
        sys.exit(f"No images in {args.samples}")

    args.output.mkdir(parents=True, exist_ok=True)
    if args.worker:
        run_engine(args.worker, images, args.output / f"{args.worker}.json", args.repeats)
        return

    results = {}
    for name in args.engines:
        print(f"Running {name}", flush=True)
        # Torch and Paddle load conflicting native libraries, so each engine gets its own process
        command = [sys.executable, __file__, "--worker", name, "--samples", str(args.samples)]
        command += ["--output", str(args.output), "--repeats", str(args.repeats)]
        if subprocess.run(command).returncode != 0:
            print(f"{name} failed", file=sys.stderr)
            continue
        results[name] = json.loads((args.output / f"{name}.json").read_text(encoding="utf-8"))

    if not results:
        sys.exit("Every engine failed")

    report = args.output / "report.html"
    write_report(images, results, report)
    print_summary(images, results)
    print(report)


if __name__ == "__main__":
    main()
