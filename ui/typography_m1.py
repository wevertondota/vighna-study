"""VighnaTypography M1 — presentation only; no academic storage or session changes."""
from __future__ import annotations

import re
from dataclasses import dataclass
from PySide6.QtCore import Qt, QRect, QByteArray
from PySide6.QtGui import QFont, QFontDatabase, QTextDocument, QTextCursor, QTextBlockFormat, QTextCharFormat, QTextFormat
from PySide6.QtWidgets import (
    QLabel, QDialog, QVBoxLayout, QHBoxLayout, QComboBox, QSlider,
    QPushButton,
)

ORIGINAL = "Original"
FAMILIES = ("Source Sans 3", "Atkinson Hyperlegible", "Noto Sans", "Segoe UI", "Inter")
PREFIX = "tipografia_m1/"
SPACING = (125, 150, 175)
_loaded = False


@dataclass(frozen=True)
class ReadingPreferences:
    family: str
    px: int = 16
    spacing: int = 150


def available_families():
    """Register the bundled OFL Noto Sans only for this application."""
    global _loaded
    if not _loaded:
        _loaded = True
        if "Noto Sans" not in QFontDatabase.families():
            try:
                from ui.typography_m1_fonts import font_bytes
                for font in font_bytes():
                    QFontDatabase.addApplicationFontFromData(QByteArray(font))
            except (ImportError, RuntimeError, ValueError):
                pass
    installed = set(QFontDatabase.families())
    return tuple(f for f in FAMILIES if f in installed)


def recommended(families):
    for family in ("Source Sans 3", "Noto Sans", "Atkinson Hyperlegible", "Segoe UI", "Inter"):
        if family in families:
            return ReadingPreferences(family)
    return ReadingPreferences(ORIGINAL)


def normalize(family, px, spacing, families):
    default = recommended(families)
    if family not in (ORIGINAL, *families):
        family = default.family
    try:
        px = min(22, max(13, int(px)))
    except (ValueError, TypeError, OverflowError):
        px = 16
    try:
        spacing = int(spacing)
    except (ValueError, TypeError, OverflowError):
        spacing = 150
    if spacing not in SPACING:
        spacing = 150
    return ReadingPreferences(family, px, spacing)


def load_preferences(settings, families):
    default = recommended(families)
    return normalize(settings.value(PREFIX + "family", default.family),
                     settings.value(PREFIX + "size", 16),
                     settings.value(PREFIX + "spacing", 150), families)


def save_preferences(settings, pref):
    settings.setValue(PREFIX + "family", pref.family)
    settings.setValue(PREFIX + "size", pref.px)
    settings.setValue(PREFIX + "spacing", pref.spacing)
    settings.sync()


def _is_rich(text, format_):
    if format_ == Qt.RichText:
        return True
    if format_ == Qt.PlainText:
        return False
    return bool(re.search(r"<\s*(?:html|body|p|div|span|b|strong|i|em|u|br|ul|ol|li|table|h[1-6]|img|a)(?:\s|/?>)", text, re.I))


def make_document(text, format_, font, spacing):
    """Never mutate the original string. Preserve rich-format runs and lists."""
    doc = QTextDocument()
    doc.setDocumentMargin(0)
    doc.setDefaultFont(font)
    if _is_rich(text, format_):
        doc.setHtml(text)
        # Rich explanations may carry an old explicit Arial/9pt body.
        # Replace only the presentation family/size; preserve each run's
        # bold, italic, color, background, links, lists and original value.
        runs = []
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                if fragment.isValid():
                    fmt = fragment.charFormat()
                    if not fmt.isImageFormat():
                        runs.append((fragment.position(), fragment.length(), fmt))
                it += 1
            block = block.next()
        for pos, length, fmt in runs:
            for key in ("FontFamily", "FontFamilies", "FontPointSize", "FontPixelSize"):
                attr = getattr(QTextFormat, key, None)
                if attr is not None:
                    fmt.clearProperty(attr)
            if hasattr(fmt, "setFontFamilies"):
                fmt.setFontFamilies([font.family()])
            else:
                fmt.setFontFamily(font.family())
            fmt.setProperty(QTextFormat.FontPixelSize, font.pixelSize())
            cursor = QTextCursor(doc)
            cursor.setPosition(pos)
            cursor.setPosition(pos + length, QTextCursor.KeepAnchor)
            cursor.setCharFormat(fmt)
    else:
        doc.setPlainText(text)
    if font.strikeOut():
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.Document)
        char = QTextCharFormat()
        char.setFontStrikeOut(True)
        cursor.mergeCharFormat(char)
    block = doc.begin()
    while block.isValid():
        fmt = QTextBlockFormat()
        tipo = QTextBlockFormat.ProportionalHeight
        fmt.setLineHeight(float(spacing), getattr(tipo, "value", tipo))
        cursor = QTextCursor(block)
        cursor.mergeBlockFormat(fmt)
        block = block.next()
    return doc


class ReadingLabel(QLabel):
    """QLabel preserving selection, original text and native height-for-width.

    Only presentation is converted to HTML. text() returns the original value,
    including when history saves/restores an enunciado.
    """
    def __init__(self, text="", parent=None, *, preferences=None, dark=False):
        super().__init__("", parent)
        self._source = str(text or "")
        self._source_format = Qt.AutoText
        self._pref = preferences or ReadingPreferences(ORIGINAL)
        self._dark = dark
        self._rendered = ""
        self._geometry_cache = None
        self._base_style = self.styleSheet()
        self.setWordWrap(True)
        self._render()

    def text(self):
        return self._source

    def setText(self, value):
        self._source = str(value or "")
        self._render()

    def setTextFormat(self, format_):
        self._source_format = format_
        self._render()

    def set_preferences(self, pref, dark):
        if self._pref == pref and self._dark == dark:
            return
        self._pref = pref
        self._dark = dark
        self._render()

    def refresh_elimination(self):
        # Existing answer elimination remains the source of truth.
        if self._pref.family != ORIGINAL:
            self._render()

    def _font_reading(self):
        font = QFont(self._pref.family)
        font.setPixelSize(self._pref.px)
        font.setWeight(QFont.Normal)
        font.setStrikeOut(bool(self.property("eliminated")))
        return font

    def _render(self):
        self._geometry_cache = None
        if self._pref.family == ORIGINAL:
            self.setStyleSheet(self._base_style)
            super().setTextFormat(self._source_format)
            super().setText(self._source)
            font = self.font()
            font.setStrikeOut(bool(self.property("eliminated")))
            self.setFont(font)
            self._rendered = ""
        else:
            font = self._font_reading()
            css = (f'QLabel {{font-family:"{self._pref.family}"; '
                   f'font-size:{self._pref.px}px; font-weight:400;}}')
            # Respect the existing muted state of eliminated answers and light theme.
            if self._dark:
                color = "#E0E0E0" if self._dark == "pb" else "#DCE3E9"
                css += (f' QLabel[eliminated="false"] {{color:{color};}}'
                        if self.property("eliminated") is not None else
                        f' QLabel {{color:{color};}}')
            self.setStyleSheet(self._base_style + css)
            doc = make_document(self._source, self._source_format, font, self._pref.spacing)
            self._rendered = doc.toHtml()
            super().setTextFormat(Qt.RichText)
            super().setText(self._rendered)
        self.updateGeometry()
        self.update()

    def reading_line_rect(self, y, forced=None):
        """Geometry for B16 derived from the same rich content, not old font metrics."""
        if self._pref.family == ORIGINAL:
            return None
        rect = self.contentsRect().adjusted(self.margin(), self.margin(), -self.margin(), -self.margin())
        if rect.width() <= 0:
            return QRect()
        key = (rect.width(), rect.height(), self._rendered, self.alignment())
        if self._geometry_cache is None or self._geometry_cache[0] != key:
            doc = QTextDocument()
            doc.setDocumentMargin(0)
            doc.setDefaultFont(self._font_reading())
            doc.setHtml(self._rendered)
            doc.setTextWidth(rect.width())
            height = doc.size().height()
            offset = rect.y()
            if self.alignment() & Qt.AlignVCenter:
                offset += max(0, (rect.height() - height) / 2)
            elif self.alignment() & Qt.AlignBottom:
                offset += max(0, rect.height() - height)
            lines = []
            block = doc.begin()
            while block.isValid():
                layout = block.layout()
                top = doc.documentLayout().blockBoundingRect(block).top()
                for i in range(layout.lineCount()):
                    line = layout.lineAt(i)
                    lines.append((round(offset + top + line.y()), max(1, round(line.height()))))
                block = block.next()
            self._geometry_cache = (key, lines)
        lines = self._geometry_cache[1]
        if not lines:
            return QRect()
        if forced is not None:
            index = max(0, min(len(lines)-1, int(forced)))
        else:
            index = min(range(len(lines)), key=lambda j: abs(y - (lines[j][0] + lines[j][1]/2)))
        top, h = lines[index]
        return QRect(rect.x(), top, rect.width(), h).intersected(rect)


def choose_preferences(parent, current, families, dark):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Tipografia de leitura")
    dialog.setObjectName("vighnaTypographyM1")
    dialog.setMinimumWidth(465)
    dialog.setModal(True)
    if dark:
        dialog.setStyleSheet(
            "QDialog#vighnaTypographyM1 {background:#15232D;}"
            "QLabel {color:#DCE3E9; font-size:13px;}"
            "QComboBox,QPushButton {color:#E0E8ED;background:#203743;"
            "border:1px solid #46616D;border-radius:6px; padding:7px 10px;}"
            "QComboBox QAbstractItemView {background:#203743;color:#E0E8ED;"
            "selection-background-color:#386477;}"
            "QPushButton:hover {background:#345364;}"
            "QSlider::groove:horizontal {height:5px;background:#3B5664;}"
            "QSlider::handle:horizontal {background:#86CDD8;width:15px;"
            "margin:-5px 0;border-radius:7px;}")
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(12)
    intro = QLabel("Configure apenas enunciados, alternativas e explicações. O HUD e os comandos permanecem como estão.")
    intro.setWordWrap(True)
    layout.addWidget(intro)
    layout.addWidget(QLabel("Família tipográfica"))
    combo = QComboBox(dialog)
    combo.setAccessibleName("Família tipográfica")
    combo.addItem("Original do VighnaStudy", ORIGINAL)
    for family in families:
        combo.addItem(family + (" — recomendada" if family == recommended(families).family else ""), family)
    combo.setCurrentIndex(max(0, combo.findData(current.family)))
    layout.addWidget(combo)
    unavailable = [f for f in ("Source Sans 3", "Atkinson Hyperlegible", "Inter") if f not in families]
    if unavailable:
        note = QLabel("Fontes opcionais não instaladas: " + ", ".join(unavailable) + ". A Noto Sans é incluída no VighnaStudy.")
        note.setWordWrap(True)
        layout.addWidget(note)
    row = QHBoxLayout()
    row.addWidget(QLabel("Tamanho do texto"))
    row.addStretch(1)
    size_label = QLabel()
    row.addWidget(size_label)
    layout.addLayout(row)
    slider = QSlider(Qt.Horizontal, dialog)
    slider.setRange(13, 22)
    slider.setValue(current.px)
    slider.setAccessibleName("Tamanho do texto em pixels")
    layout.addWidget(slider)
    layout.addWidget(QLabel("Espaçamento entre linhas"))
    spacing = QComboBox(dialog)
    spacing.setAccessibleName("Espaçamento entre linhas")
    for label, value in (("Compacto · 1,25", 125), ("Confortável · 1,5", 150), ("Amplo · 1,75", 175)):
        spacing.addItem(label, value)
    spacing.setCurrentIndex(max(0, spacing.findData(current.spacing)))
    layout.addWidget(spacing)
    layout.addWidget(QLabel("Prévia · texto ilustrativo"))
    preview = ReadingLabel("Uma leitura confortável permite comparar as alternativas com atenção, "
                           "distinguir termos semelhantes e observar as exceções previstas na norma.",
                           dialog, preferences=current, dark=dark)
    preview.setObjectName("questionSolverAlternativeText")
    preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
    preview.setMinimumHeight(90)
    preview.setMargin(10)
    layout.addWidget(preview)
    buttons = QHBoxLayout()
    reset = QPushButton("Restaurar recomendado")
    cancel = QPushButton("Cancelar")
    apply = QPushButton("Aplicar")
    buttons.addWidget(reset)
    buttons.addStretch(1)
    buttons.addWidget(cancel)
    buttons.addWidget(apply)
    layout.addLayout(buttons)

    def selected():
        return normalize(combo.currentData(), slider.value(), spacing.currentData(), families)

    def update(*_):
        pref = selected()
        enabled = pref.family != ORIGINAL
        slider.setEnabled(enabled)
        spacing.setEnabled(enabled)
        size_label.setText(f"{pref.px} px" if enabled else "Original")
        preview.set_preferences(pref, dark)

    def restore():
        pref = recommended(families)
        combo.setCurrentIndex(combo.findData(pref.family))
        slider.setValue(pref.px)
        spacing.setCurrentIndex(spacing.findData(pref.spacing))
        update()

    combo.currentIndexChanged.connect(update)
    slider.valueChanged.connect(update)
    spacing.currentIndexChanged.connect(update)
    reset.clicked.connect(restore)
    cancel.clicked.connect(dialog.reject)
    apply.clicked.connect(dialog.accept)
    update()
    result = selected() if dialog.exec() == QDialog.Accepted else None
    dialog.deleteLater()
    return result
