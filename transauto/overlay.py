import ctypes
from ctypes import wintypes

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QRegion
from PySide6.QtWidgets import QWidget

WDA_EXCLUDEFROMCAPTURE = 0x11
HWND_TOPMOST = -1
SWP_KEEP_PLACE = 0x0001 | 0x0002 | 0x0010
KANA = QColor("#ffffff")
ROMAJI = QColor("#8fd0ff")
ENGLISH = QColor("#c9f2b4")
UNCERTAIN = QColor("#ffb347")
BACKGROUND = QColor(16, 20, 26)
OPACITY = 0.92
FAMILY = "Yu Gothic UI"
PADDING = 5
GAP = 9
CARD_WIDTH = 400
WRAPPED = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]


class Label:
    def __init__(self, entry, translation, scale, limit):
        block = entry.block
        size = min(max(round(block.lines[0].box.height * scale * 0.42), 12), 20)
        self.entry = entry
        self.translation = translation
        self.font = QFont(FAMILY)
        self.font.setPixelSize(size)
        self.font.setWeight(QFont.Weight.DemiBold)
        self.words = [word for word in entry.words if word.is_japanese]
        self.has_kana_row = any(word.has_kanji for word in self.words)
        self.row = QFontMetrics(self.font).height()

        box = block.box
        self.source = QRect(
            round(box.left * scale), round(box.top * scale), round(box.width * scale), round(box.height * scale)
        )
        self.cells = []
        self.rect = QRect(QPoint(0, 0), self._arrange(min(max(self.source.width() * 1.3, 320), limit)))

    def _arrange(self, limit):
        metrics = QFontMetrics(self.font)
        height = self.row * (2 if self.has_kana_row else 1)
        x = y = right = 0
        for word in self.words:
            width = metrics.horizontalAdvance(word.romaji)
            if self.has_kana_row:
                width = max(width, metrics.horizontalAdvance(word.reading))
            if x and x + width > limit:
                x, y = 0, y + height + 3
            self.cells.append(QRect(x, y, width, height))
            right = max(right, x + width)
            x += width + GAP
        bottom = y + height
        self.english = QRect()
        if self.translation:
            width = max(right, int(limit))
            bounds = QFontMetrics(self.font).boundingRect(QRect(0, 0, width, 1000), WRAPPED, self.translation)
            self.english = QRect(0, bottom + 2, bounds.width() + 2, bounds.height())
            right = max(right, self.english.width())
            bottom = self.english.bottom()
        return QSize(right + 2 * PADDING, bottom + 2 * PADDING)

    def place(self, bounds, taken):
        size = self.rect.size()
        middle = self.source.center().x() - size.width() // 2
        candidates = [
            QPoint(middle, self.source.bottom() + 3),
            QPoint(middle, self.source.top() - size.height() - 3),
            QPoint(self.source.left(), self.source.bottom() + 3),
            QPoint(self.source.left(), self.source.top() - size.height() - 3),
            QPoint(self.source.right() + 6, self.source.center().y() - size.height() // 2),
            QPoint(self.source.left() - size.width() - 6, self.source.center().y() - size.height() // 2),
        ]
        best = None
        for candidate in candidates:
            candidate.setX(min(max(candidate.x(), 0), bounds.width() - size.width()))
            candidate.setY(min(max(candidate.y(), 0), bounds.height() - size.height()))
            rect = QRect(candidate, size)
            hidden = sum(_area(rect.intersected(other)) for other in taken)
            if best is None or hidden < best[0]:
                best = (hidden, rect)
        self.rect = best[1]

    def paint(self, painter):
        painter.fillRect(self.rect, BACKGROUND)
        painter.setFont(self.font)
        origin = self.rect.topLeft() + QPoint(PADDING, PADDING)
        for word, cell in zip(self.words, self.cells):
            place = cell.translated(origin)
            if self.has_kana_row:
                painter.setPen(UNCERTAIN if word.uncertain else KANA)
                painter.drawText(place, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter, word.reading)
            painter.setPen(UNCERTAIN if word.uncertain else ROMAJI)
            painter.drawText(place, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, word.romaji)
        if self.translation:
            painter.setPen(ENGLISH)
            painter.drawText(self.english.translated(origin), WRAPPED, self.translation)


def _area(rect):
    return rect.width() * rect.height() if rect.isValid() else 0


class Overlay(QWidget):
    def __init__(self, screen, translate):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        # Windows refuses to hide per-pixel transparent windows from capture, so the window is cut to its content
        self.setWindowOpacity(OPACITY)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setGeometry(screen.geometry())
        self.scale = 1 / screen.devicePixelRatio()
        self.translate = translate
        self.entries = []
        self.labels = []
        self.word = None
        self.card = QRect()
        self.card_rows = []
        self.reshape()
        # The overlay would otherwise read its own labels
        if not user32.SetWindowDisplayAffinity(int(self.winId()), WDA_EXCLUDEFROMCAPTURE):
            raise ctypes.WinError(ctypes.get_last_error())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.follow_pointer)
        self.timer.start(60)
        # Windows can push a topmost window behind a game that takes the screen
        self.raiser = QTimer(self)
        self.raiser.timeout.connect(self.stay_on_top)
        self.raiser.start(1000)

    def stay_on_top(self):
        user32.SetWindowPos(int(self.winId()), HWND_TOPMOST, 0, 0, 0, 0, SWP_KEEP_PLACE)

    def show_entries(self, entries):
        self.entries = [entry for entry in entries if any(word.is_japanese for word in entry.words)]
        self.refresh()

    def refresh(self):
        limit = self.width() * 0.6
        labels = [Label(entry, self.translate(entry.block.text), self.scale, limit) for entry in self.entries]
        taken = [label.source for label in labels]
        for label in labels:
            label.place(self.rect(), taken)
            taken.append(label.rect)
        self.labels = labels
        self.word = None
        self.card = QRect()
        self.follow_pointer()
        self.reshape()

    def reshape(self):
        region = QRegion(self.card)
        for label in self.labels:
            region += label.rect
        # An empty mask would uncover the whole window
        self.setMask(region if not region.isEmpty() else QRegion(-1, -1, 1, 1))
        self.update()

    def follow_pointer(self):
        pointer = self.mapFromGlobal(QCursor.pos())
        word = self._word_at(pointer)
        if word is self.word:
            return
        self.word = word
        self.card = self._arrange_card(pointer) if word else QRect()
        self.reshape()

    def _word_at(self, pointer):
        for label in self.labels:
            index = label.entry.block.index_at(pointer.x() / self.scale, pointer.y() / self.scale)
            if index is None:
                continue
            for word in label.words:
                if word.start <= index < word.end:
                    return word
        return None

    def paintEvent(self, event):
        painter = QPainter(self)
        for label in self.labels:
            label.paint(painter)
        if self.word:
            self._paint_card(painter)

    def _arrange_card(self, pointer):
        word = self.word
        title = QFont(FAMILY)
        title.setPixelSize(26)
        body = QFont(FAMILY)
        body.setPixelSize(16)
        heading = word.surface if word.base == word.surface else f"{word.surface}  ({word.base})"
        rows = [(title, UNCERTAIN if word.uncertain else KANA, heading)]
        rows.append((body, ROMAJI, f"{word.reading}   {word.romaji}"))
        rows += [(body, KANA, f"{number}. {sense}") for number, sense in enumerate(word.senses, 1)]

        self.card_rows = []
        width = y = 0
        for font, color, text in rows:
            size = QFontMetrics(font).boundingRect(QRect(0, 0, CARD_WIDTH, 1000), WRAPPED, text)
            self.card_rows.append((font, color, text, QRect(12, 10 + y, CARD_WIDTH, size.height())))
            width = max(width, size.width())
            y += size.height() + 4

        card = QRect(pointer.x() + 18, pointer.y() + 24, width + 24, y + 16)
        if card.bottom() > self.height():
            card.moveBottom(max(pointer.y() - 18, card.height()))
        if card.right() > self.width():
            card.moveRight(self.width() - 1)
        return card

    def _paint_card(self, painter):
        painter.setPen(QColor("#4a5a6a"))
        painter.setBrush(BACKGROUND)
        painter.drawRect(self.card.adjusted(0, 0, -1, -1))
        for font, color, text, place in self.card_rows:
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(place.translated(self.card.topLeft()), WRAPPED, text)
