import ctypes
import logging
import time
from ctypes import wintypes
from dataclasses import dataclass

import cv2
import mss
import numpy as np
from PySide6.QtCore import QThread, Signal
from rapidfuzz.distance import Levenshtein

from .ocr import Block, Box, Ocr
from .words import Analyzer, Word

INTERVAL = 0.5
# Monitors take turns, so a busy one in the background would delay the one in use
BACKGROUND_INTERVAL = 3.0
MONITOR_DEFAULTTONULL = 0
CHANGED_PIXELS = 0.0005


user32 = ctypes.WinDLL("user32")
user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("area", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def position_in_use():
    monitor = user32.MonitorFromWindow(user32.GetForegroundWindow(), MONITOR_DEFAULTTONULL)
    info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    return info.area.left, info.area.top


@dataclass
class Entry:
    block: Block
    words: list[Word]


def differs(image, other):
    if other is None or image.shape != other.shape:
        return True
    return np.mean(cv2.absdiff(image, other).max(axis=2) > 24) > CHANGED_PIXELS


def same_place(box, other):
    smallest = min(box.width * box.height, other.width * other.height)
    return box.shared(other) > smallest * 0.6


def same_lines(block, other):
    if len(block.lines) != len(other.lines):
        return False
    pairs = zip(block.lines, other.lines)
    return all(abs(line.box.width - match.box.width) < line.box.height * 0.5 for line, match in pairs)


def same_text(block, other):
    # Text still being typed out is similar too, but its lines get wider
    if len(block.text) != len(other.text) and not same_lines(block, other):
        return False
    return Levenshtein.normalized_similarity(block.text, other.text) >= 0.8


class Monitor:
    def __init__(self, area):
        self.area = area
        self.position = area["left"], area["top"]
        self.due = 0.0
        self.memory = []
        self.frame = None
        self.entries = []
        self.pending = []

    def unchanged(self, box, image):
        area = np.s_[box.top : box.bottom, box.left : box.right]
        return self.frame is not None and not differs(image[area], self.frame[area])

    def update(self, image, blocks, analyzer):
        entries = []
        pending = []
        for block in blocks:
            known = next((entry for entry in self.entries if self._matches(entry.block, block)), None)
            if known:
                entries.append(known)
                continue
            seen = any(self._matches(other, block) for other in self.pending)
            if seen or self.unchanged(block.box, image):
                entries.append(Entry(block, analyzer.analyze(block.text, block.uncertain)))
                continue
            pending.append(block)

        # OCR can miss a text for one read even though it never left the screen
        for entry in self.entries:
            covering = [block for block in blocks if same_place(entry.block.box, block.box)]
            if self._awaits(entry, covering, pending):
                entries.append(entry)
                continue
            if not covering and self.unchanged(entry.block.box, image):
                entries.append(entry)
        self.entries = entries
        self.pending = pending
        self.frame = image

    @staticmethod
    def _awaits(entry, covering, pending):
        """Whether a similar text is about to replace the entry, but has only been read once"""
        if not all(block in pending for block in covering):
            return False
        return any(Levenshtein.normalized_similarity(entry.block.text, block.text) >= 0.5 for block in covering)

    @staticmethod
    def _matches(block, other):
        return same_place(block.box, other.box) and same_text(block, other)


class Watcher(QThread):
    changed = Signal(object, list)

    def __init__(self, only=None):
        super().__init__()
        self.only = only

    def run(self):
        ocr = Ocr()
        analyzer = Analyzer()
        with mss.MSS() as screen:
            monitors = [Monitor(area) for area in screen.monitors[1:]]
            while not self.isInterruptionRequested():
                in_use = position_in_use()
                for monitor in monitors:
                    if self.only not in (None, monitor.position):
                        self._clear(monitor)
                        continue
                    if monitor.position != in_use and time.monotonic() < monitor.due:
                        continue
                    try:
                        self._read(screen, ocr, analyzer, monitor)
                    except Exception:
                        logging.exception("Reading failed")
                    monitor.due = time.monotonic() + BACKGROUND_INTERVAL
                time.sleep(INTERVAL)

    def _clear(self, monitor):
        if monitor.frame is None:
            return
        monitor.frame = None
        monitor.entries = []
        monitor.pending = []
        monitor.due = 0.0
        self.changed.emit(monitor.position, [])

    def _read(self, screen, ocr, analyzer, monitor):
        image = np.ascontiguousarray(np.asarray(screen.grab(monitor.area))[:, :, :3])
        if not monitor.pending and not differs(image, monitor.frame):
            return
        monitor.update(image, ocr.read(image, monitor.memory), analyzer)
        self.changed.emit(monitor.position, list(monitor.entries))
