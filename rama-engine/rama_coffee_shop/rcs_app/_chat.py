"""Chat widgets + markdown (split from rcs_standalone)."""
from __future__ import annotations
from ._core import *  # noqa: F401,F403
from ._core import (validate_citations, validate_word_count, required_min_words, log_turn_diagnostics)
from ._core import _css, _ms  # noqa: F401

# =========================================================== chat widgets ====
def slot_guard(fn):
    """Wrap a Qt slot: log + toast on failure, never leave UI half-updated."""
    import functools, logging
    @functools.wraps(fn)
    def w(self, *a, **k):
        try:
            return fn(self, *a, **k)
        except Exception:
            logging.getLogger("rcs").exception("slot %s failed", fn.__name__)
            try:
                self.status.emit(f"⚠ {fn.__name__} failed — chat is safe")
            except Exception:
                pass
    return w


class FeedbackDialog(QDialog):
    """Schema-0 evaluation form (ported from rama_ifc): rating, correction,
    comment, categories, tags, source location -> feedback_default.tsv."""

    CATEGORIES = ["", "complete", "perfect", "true", "not_true", "in_complete", "false"]
    ERROR_CATEGORIES = ["", "no-error", "generation_err", "retrieval_error",
                        "knowledge_error", "context_error", "citation_error", "unknown_"]

    def __init__(self, question: str, answer: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Rate this answer")
        self.setMinimumWidth(520)
        form = QFormLayout(self)
        self.correct = QTextEdit(); self.correct.setPlaceholderText("Optional corrected or preferred answer")
        self.correct.setFixedHeight(90)
        self.comment = QTextEdit(); self.comment.setPlaceholderText("Additional feedback or explanation")
        self.comment.setFixedHeight(70)
        self.rating = QComboBox()
        self.rating.addItems(["No rating", "1 · Poor", "3 · OK", "5 · Excellent"])
        self.rating.setCurrentIndex(0)
        self.fcat = QComboBox(); self.fcat.setEditable(True); self.fcat.addItems(self.CATEGORIES)
        self.ecat = QComboBox(); self.ecat.setEditable(True); self.ecat.addItems(self.ERROR_CATEGORIES)
        self.tags = QLineEdit(); self.tags.setPlaceholderText("tags separated by semicolons")
        self.sloc = QLineEdit(); self.sloc.setPlaceholderText("page, section, URL, or location")
        form.addRow("Corrected answer", self.correct)
        form.addRow("Comment", self.comment)
        form.addRow("Rating", self.rating)
        form.addRow("Feedback category", self.fcat)
        form.addRow("Error category", self.ecat)
        form.addRow("Tags", self.tags)
        form.addRow("Source location", self.sloc)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)

    def values(self) -> dict:
        rating = self.rating.currentIndex()
        return {
            "correct_answer": self.correct.toPlainText().strip(),
            "user_comment": self.comment.toPlainText().strip(),
            # D-11: store on the 1-5 scale the dashboard histogram expects
            "rating": (1, 3, 5)[rating - 1] if rating else None,
            "feedback_category": self.fcat.currentText().strip(),
            "error_category": self.ecat.currentText().strip(),
            "tags": [t.strip() for t in self.tags.text().split(";") if t.strip()],
            "source_location": self.sloc.text().strip(),
        }


def chat_qss() -> str:
    """Chat-page QSS from design tokens. HoverButton surfaces (ghost/chip/send/prompt) are
    painted in code, so their rules only carry text colour, font and padding."""
    fh, fl, ln, mu = _css("fill_hover"), _css("fill"), _css("line"), _css("muted")
    ac, act, err = _css("accent"), _css("accent_text"), _css("err")
    return f"""
#rcChat {{ background: transparent; }}
#rcUser {{ background: {fh}; border-radius: {Radius.XL + 4}px; padding: {Space.MD}px {Space.LG}px; font-size: {Type.BODY}px; }}
#rcAvatar {{ background: {ac}; color: {act}; border-radius: {(Space.XL + Space.XS) // 2}px; font-weight: 800; font-size: 13px; }}
#rcMeta {{ color: {mu}; font-size: {Type.MICRO}px; }}
#rcSource {{ background: {fl}; border: 1px solid {ln}; border-left: 3px solid {ac}; border-radius: {Radius.MD}px; }}
#rcSrcBtn {{ background: transparent; border: none; color: {mu}; text-align: left; padding: {Space.XS}px {Space.SM}px; font-size: {Type.SMALL}px; }}
#rcSrcBtn:hover {{ color: palette(text); }}
#rcGhost {{ background: transparent; border: none; color: {mu}; padding: {Space.XS}px {Space.SM}px; font-size: {Type.SMALL}px; }}
#rcGhost:hover {{ color: palette(text); }}
#rcActions {{ background: {fl}; border: 1px solid {ln}; border-radius: {Radius.LG}px; }}

#rcComposer {{ background: {fl}; border: 1px solid {ln}; border-radius: {COMPOSER_RADIUS}px; }}
#rcEdit {{ background: transparent; border: none; font-size: {Type.BODY}px; }}
#rcChip {{ background: transparent; border: none; color: {mu}; padding: {Space.XS}px {Space.MD}px; font-size: {Type.SMALL}px; }}
#rcChip:hover {{ color: palette(text); }}
#rcChip:checked {{ color: palette(text); }}
#rcSend {{ background: transparent; border: none; color: {act}; font-size: {Space.LG}px; font-weight: 700; }}
#rcSend:disabled {{ color: {mu}; }}
#rcHint {{ color: {mu}; font-size: {Type.MICRO}px; }}

#rcMark {{ background: {ac}; color: {act}; border-radius: {Radius.XL}px; font-size: 26px; font-weight: 800; }}
#rcHello {{ font-size: {Type.TITLE}px; font-weight: 700; }}
#rcSub {{ color: {mu}; font-size: 13px; }}
#rcPrompt {{ background: transparent; border: none; text-align: left; padding: {Space.MD}px {Space.LG}px; }}

#rcCode {{ background: {fl}; border: 1px solid {ln}; border-radius: {Radius.LG}px; }}
#rcCodeBar {{ background: {fh}; border: none; border-bottom: 1px solid {ln};
             border-top-left-radius: {Radius.LG - 1}px; border-top-right-radius: {Radius.LG - 1}px; }}
#rcCodeLang {{ color: {mu}; font-size: {Type.MICRO}px; font-weight: 600; }}
#rcCodeCopy {{ background: transparent; border: none; color: {mu}; padding: {Space.XS}px {Space.SM}px {Space.XS}px 28px;
              font-size: {Type.SMALL}px; }}
#rcCodeCopy:hover {{ color: palette(text); }}
#rcCodeEdit {{ background: transparent; border: none; border-bottom-left-radius: {Radius.LG - 1}px;
              border-bottom-right-radius: {Radius.LG - 1}px; }}
#rcPill {{ background: transparent; border: none; color: palette(text); font-size: {Type.SMALL}px; font-weight: 600; }}
#rcSrcText {{ color: {mu}; font-size: {Type.SMALL}px; }}
#rcSrcScore {{ color: {mu}; }}
#rcErrText {{ color: {err}; }}
"""


def animate_fixed_height(w: QWidget, h: int, ms: int = Motion.HOVER_MS + 20, curve=Motion.TACTILE) -> None:
    """Ease a widget's fixed height toward `h` (retargets cleanly on every call)."""
    h = max(0, int(h))
    anim = w.__dict__.get("_h_anim")
    if anim is None:
        anim = w._h_anim = QVariantAnimation(w)
        anim.valueChanged.connect(lambda v: w.setFixedHeight(int(round(float(v)))))
    anim.stop()
    ms = _ms(ms)
    if ms == 0 or not w.isVisible() or abs(h - w.height()) <= 1:
        w.setFixedHeight(h)
        return
    anim.setStartValue(w.height())
    anim.setEndValue(h)
    anim.setDuration(ms)
    anim.setEasingCurve(QEasingCurve(curve))
    anim.start()


def stop_height_anim(w: QWidget) -> None:
    anim = w.__dict__.get("_h_anim")
    if anim is not None:
        anim.stop()


class AutoText(QTextBrowser):
    """Frameless, transparent, self-sizing rich-text view (no inner scrollbars).

    While `smooth` (streaming) height changes are eased instead of snapped, which removes the
    per-token jitter; `snap()` settles to the exact height when streaming ends.
    """

    def __init__(self):
        super().__init__()
        self._smooth, self._md = False, None
        self._rw_pending, self._last_w = False, -1
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # D12: never auto-open arbitrary schemes (file://, custom handlers);
        # anchorClicked -> allowlist http/https only, confirm on first use
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._open_link)
        self._link_confirmed = False
        self.setStyleSheet(f"background: transparent; border: none; font-size: {Type.BODY}px;")
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.setFixedHeight(24)

    def set_smooth(self, on: bool) -> None:
        self._smooth = on

    def snap(self) -> None:
        self._smooth = False
        stop_height_anim(self)
        self._fit(self.document().size())

    def set_markdown(self, text: str) -> None:
        if text != self._md:            # untouched paragraphs are never re-parsed while streaming
            self._md = text
            self.setMarkdown(self._linkify_citations(text) or "…")

    def _split_think(self, text: str) -> tuple[str, str]:
        """E2: extract <think>...</think> reasoning from answer body."""
        m = re.search(r"<think>(.*?)</think>", text, re.S)
        if not m:
            return "", text
        return m.group(1).strip(), text[:m.start()] + text[m.end():]

    def set_thinking_panel(self, think_text: str) -> None:
        """E2: show reasoning in a collapsible section above the answer."""
        if not think_text:
            return
        try:
            self.think_lbl = QLabel(f"💭 Reasoning ({len(think_text.split())} words)")
            self.think_lbl.setObjectName("rcMeta")
            self.think_body = QTextEdit()
            self.think_body.setPlainText(think_text)
            self.think_body.setReadOnly(True)
            self.think_body.setMaximumHeight(120)
            self.think_body.setVisible(False)
            self.think_lbl.mousePressEvent = lambda e: self.think_body.setVisible(not self.think_body.isVisible())
            self.layout().insertWidget(0, self.think_lbl)
            self.layout().insertWidget(1, self.think_body)
        except Exception:
            pass

    def _linkify_citations(self, text: str) -> str:
        """B5: turn [n] citations into links that open the source preview."""
        if not getattr(self, "_src_list", None):
            return text
        def _rep(m):
            n = int(m.group(1))
            if 1 <= n <= len(self._src_list):
                s = self._src_list[n - 1]
                label = s.get("source", f"src{n}")
                return f'[{n}](rcs-src:{n} "{label}")'
            return m.group(0)
        return re.sub(r"\[(\d{1,2})\]", _rep, text)

    def set_plain(self, text: str) -> None:
        self._md = None
        self.setPlainText(text)

    def _open_link(self, url) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QMessageBox
        u = url if isinstance(url, QUrl) else QUrl(str(url))
        if u.scheme() == "rcs-src":
            # B5: internal citation link -> open that source's preview
            try:
                n = int(u.path().lstrip("/"))
                if 1 <= n <= len(getattr(self, "_src_list", [])):
                    self._preview_source(self._src_list[n - 1])
            except Exception:
                pass
            return
        if u.scheme() not in ("http", "https"):
            return  # refuse file://, javascript:, custom schemes outright
        if not self._link_confirmed:
            r = QMessageBox.question(self, "Open link",
                f"Open this external link?\n{u.toString()[:200]}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
            self._link_confirmed = True
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(u)

    def _fit(self, size):
        h = max(22, int(size.height()) + 6)
        if self._smooth:
            animate_fixed_height(self, h)
        else:
            stop_height_anim(self)
            self.setFixedHeight(h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not self._rw_pending:
            self._rw_pending = True
            QTimer.singleShot(0, self._apply_width)         # coalesce bursts of resize events

    def _apply_width(self):
        self._rw_pending = False
        w = self.viewport().width()
        if w != self._last_w:                               # setTextWidth always relayouts the whole document
            self._last_w = w
            self.document().setTextWidth(w)


class UserMsg(QWidget):
    def __init__(self, text: str, page=None):
        super().__init__()
        self._text, self._page = text, page
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        h = QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.addStretch(1)
        b = QLabel(text)
        b.setObjectName("rcUser")
        b.setTextFormat(Qt.TextFormat.PlainText)   # D12: no HTML sniffing on user text
        b.setWordWrap(True)
        b.setMaximumWidth(580)
        b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        h.addWidget(b)
        v.addLayout(h)
        # action row: regenerate / copy / edit
        ar = QHBoxLayout()
        ar.setContentsMargins(0, 0, 0, 0); ar.setSpacing(4)
        ar.addStretch(1)
        for label, tip, fn in (
            ("Regenerate", "Regenerate answer", self._regen),
            ("Copy", "Copy prompt", self._copy),
            ("Edit", "Edit & resend", self._edit),
        ):
            btn = HoverButton(label, "ghost", Radius.PILL)
            btn.setObjectName("rcGhost"); btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(fn)
            ar.addWidget(btn)
        v.addLayout(ar)

    def _regen(self):
        try:
            if self._page is not None:
                self._page.regenerate_from(self._text)
        except Exception:
            pass

    def _copy(self):
        try:
            QApplication.clipboard().setText(self._text)
        except Exception:
            pass

    def _edit(self):
        try:
            if self._page is not None:
                self._page.edit_resend(self._text)
        except Exception:
            pass


# ------------------------------------------------ markdown / code presentation ----
_FENCE_OPEN = re.compile(r"^\s{0,3}```\s*([\w+#.\-]*)\s*$")
_FENCE_CLOSE = re.compile(r"^\s{0,3}```\s*$")


def split_blocks(text: str) -> list[tuple]:
    """Split markdown into ("md", text) and ("code", lang, code) segments.
    An unterminated fence (mid-stream) is treated as an open code block."""
    segs: list[tuple] = []
    md: list[str] = []
    code: list[str] | None = None
    lang = ""

    def flush_md():
        t = "\n".join(md).strip("\n")
        if t.strip():
            segs.append(("md", t))
        md.clear()

    for line in text.split("\n"):
        if code is None:
            m = _FENCE_OPEN.match(line)
            if m:
                flush_md()
                code, lang = [], m.group(1)
            else:
                md.append(line)
        elif _FENCE_CLOSE.match(line):
            segs.append(("code", lang, "\n".join(code)))
            code = None
        else:
            code.append(line)
    if code is not None:
        segs.append(("code", lang, "\n".join(code)))
    else:
        flush_md()
    return segs


class ThinkingIndicator(QWidget):
    """Living 'Thinking' state: label + three softly breathing dots (no static text)."""

    def __init__(self):
        super().__init__()
        self._phase = 0.0
        fm = self.fontMetrics()
        self._tw = fm.horizontalAdvance("Thinking")
        self.setFixedSize(self._tw + Space.SM + 3 * Space.MD, Space.XL)
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(1400)
        self._anim.setLoopCount(-1)
        self._anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutSine))
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, v):
        self._phase = float(v)
        self.update()

    def showEvent(self, e):
        if MOTION_ENABLED:
            self._anim.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._anim.stop()
        super().hideEvent(e)

    def paintEvent(self, ev):
        if self.width() <= 0 or self.height() <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mu = T.color("muted")
        p.setPen(mu)
        p.drawText(0, 0, self._tw, self.height(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Thinking")
        p.setPen(Qt.PenStyle.NoPen)
        x0, cy = self._tw + Space.SM + 3, self.height() / 2 + 1
        for i in range(3):
            a = 0.6 if not MOTION_ENABLED else 0.25 + 0.75 * (0.5 + 0.5 * math.sin(2 * math.pi * (self._phase - i * 0.16)))
            c = QColor(mu)
            c.setAlphaF(a)
            p.setBrush(c)
            p.drawEllipse(QPointF(x0 + i * Space.MD, cy), 3.0, 3.0)
        p.end()


class CopyButton(HoverButton):
    """Ghost button whose copy glyph morphs into an animated, stroke-drawn checkmark."""

    def __init__(self, text_fn, parent=None):
        super().__init__("Copy", "ghost", Radius.MD, parent)
        self.setObjectName("rcCodeCopy")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("Copied") + 28 + Space.SM + Space.LG)
        self._text_fn, self._done = text_fn, 0.0
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._set_done)
        self._anim.finished.connect(self._after)
        self._reset = QTimer(self)
        self._reset.setSingleShot(True)
        self._reset.timeout.connect(lambda: self._to(0.0))
        self.clicked.connect(self._copy)

    def _copy(self):
        QApplication.clipboard().setText(self._text_fn())
        self.setText("Copied")
        self._to(1.0)
        self._reset.start(1500)

    def _to(self, t: float):
        self._anim.stop()
        ms = _ms(Motion.ENTER_MS if t else Motion.EXIT_MS)
        if ms == 0:
            self._set_done(t)
            self._after()
            return
        self._anim.setStartValue(self._done)
        self._anim.setEndValue(t)
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(QEasingCurve(Motion.ENTER if t else Motion.EXIT))
        self._anim.start()

    def _set_done(self, v):
        self._done = float(v)
        self.update()

    def _after(self):
        if self._done <= 0.0:
            self.setText("Copy")

    def paintEvent(self, ev):
        super().paintEvent(ev)
        t = self._done
        if self.width() <= 0 or self.height() <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        dpr = self.devicePixelRatioF()
        s = 12.0
        x = round(float(Space.SM + 2) * dpr) / dpr          # glyph origin on the device-pixel grid
        y = round((self.height() - s) / 2 * dpr) / dpr
        if t < 1.0:                                   # copy glyph fades out
            c = T.color("muted")
            c.setAlphaF(c.alphaF() * (1 - t))
            p.setPen(QPen(c, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(x + 3.5, y + 0.5, s - 4, s - 4), 2, 2)       # +0.5: crisp 1px stroke
            p.drawRoundedRect(QRectF(x + 0.5, y + 3.5, s - 4, s - 4), 2, 2)
        if t > 0.0:                                   # check strokes in: short leg, then long leg
            c = T.color("accent")
            p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            a, b, d = QPointF(x + s * .18, y + s * .54), QPointF(x + s * .42, y + s * .76), QPointF(x + s * .84, y + s * .26)
            k = min(1.0, t / 0.4)
            p.drawLine(a, QPointF(a.x() + (b.x() - a.x()) * k, a.y() + (b.y() - a.y()) * k))
            if t > 0.4:
                k = (t - 0.4) / 0.6
                p.drawLine(b, QPointF(b.x() + (d.x() - b.x()) * k, b.y() + (d.y() - b.y()) * k))
        p.end()


class CodeBlock(QFrame):
    """Fenced code: header bar (language + animated Copy) over a mono, horizontally scrolling body."""

    def __init__(self, lang: str = "", code: str = ""):
        super().__init__()
        self.setObjectName("rcCode")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._lang, self._code, self._smooth = None, "", False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("rcCodeBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(Space.MD, Space.XS, Space.SM, Space.XS)
        self.lang_lbl = QLabel()
        self.lang_lbl.setObjectName("rcCodeLang")
        bl.addWidget(self.lang_lbl)
        bl.addStretch(1)
        self.copy_btn = CopyButton(lambda: self._code)
        bl.addWidget(self.copy_btn)
        lay.addWidget(bar)
        self.edit = QPlainTextEdit()
        self.edit.setObjectName("rcCodeEdit")
        self.edit.setReadOnly(True)
        self.edit.setFrameShape(QFrame.Shape.NoFrame)
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        f = QFont()
        f.setFamilies(["JetBrains Mono", "SF Mono", "Cascadia Code", "Menlo", "Consolas", "monospace"])
        f.setStyleHint(QFont.StyleHint.Monospace)
        f.setPointSizeF(10.5)
        self.edit.setFont(f)
        self.edit.document().setDocumentMargin(Space.MD)
        self._hb_on = False
        self.edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.edit.horizontalScrollBar().rangeChanged.connect(self._on_hb_range)
        lay.addWidget(self.edit)
        self.set_code(lang, code)

    def set_smooth(self, on: bool) -> None:
        self._smooth = on

    def snap(self) -> None:
        self._smooth = False
        stop_height_anim(self.edit)
        self._fit()

    def set_code(self, lang: str, code: str) -> None:
        if lang != self._lang:
            self._lang = lang
            self.lang_lbl.setText((lang or "text").upper())
        if code and code == self._code:
            return
        if code.startswith(self._code) and self._code:        # streaming: append only the delta
            cur = self.edit.textCursor()
            cur.movePosition(QTextCursor.MoveOperation.End)
            cur.insertText(code[len(self._code):])
        else:
            self.edit.setPlainText(code)
        self._code = code
        self._fit()

    def _on_hb_range(self, lo, hi) -> None:
        on = hi > 0
        if on != self._hb_on:
            self._hb_on = on
            self._fit()

    def _fit(self) -> None:
        doc = self.edit.document()
        h = doc.blockCount() * self.edit.fontMetrics().lineSpacing() + int(doc.documentMargin()) * 2 + 2
        hb = self.edit.horizontalScrollBar()
        if hb.maximum() > 0:
            h += hb.sizeHint().height()
        if self._smooth:
            animate_fixed_height(self.edit, h)
        else:
            stop_height_anim(self.edit)
            self.edit.setFixedHeight(h)


class _ClickFrame(QFrame):
    """QFrame that invokes a callback on click (B1 — Qt-safe)."""
    def __init__(self, payload, callback, parent=None):
        super().__init__(parent)
        self._payload, self._cb = payload, callback
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._cb(self._payload)
        super().mousePressEvent(e)


class AssistantMsg(QWidget):
    regen = Signal()
    branch = Signal()
    fu = Signal(str)

    def __init__(self, text="", sources=None, meta="", error=False, show_regen=False, busy=False, followups=None, question="", engine=None, telemetry=None):
        self._src_list = list(sources or [])
        self._engine_ref = engine
        super().__init__()
        self._text, self._error, self._streaming, self._busy = text, error, False, False
        self.question = question
        self._segw: list[QWidget] = []
        self._fuw = None
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(Space.MD)
        av = QLabel("R")
        av.setObjectName("rcAvatar")
        av.setFixedSize(Space.XL + Space.XS, Space.XL + Space.XS)
        av.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        av.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)

        col = self._col = QVBoxLayout()
        col.setSpacing(Space.SM)
        col.setContentsMargins(0, Space.XS, 0, 0)
        outer.addLayout(col, 1)

        self.thinking = ThinkingIndicator()
        self.thinking.hide()
        col.addWidget(self.thinking)
        self.blocks_w = QWidget()
        self.blocks = QVBoxLayout(self.blocks_w)
        self.blocks.setContentsMargins(0, 0, 0, 0)
        self.blocks.setSpacing(Space.MD)
        col.addWidget(self.blocks_w)

        self.src_btn = HoverButton("", "ghost", Radius.SM)      # gets the keyboard focus ring
        self.src_btn.setAccessibleName("Toggle sources")
        self.src_btn.setObjectName("rcSrcBtn")
        self.src_btn.setCheckable(True)
        self.src_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.src_btn.toggled.connect(self._toggle_src)
        self.src_wrap = AnimatedHeightContainer()
        self.src_box = self.src_wrap.layout()
        self.src_box.setSpacing(Space.SM)
        col.addWidget(self.src_btn)
        col.addWidget(self.src_wrap)

        self.actions = QWidget()
        self.actions.setObjectName("rcActions")
        # wrapping layout — on narrow columns the buttons reflow to a second
        # line instead of being clipped out of view (was QHBoxLayout)
        ar = _FlowLayout(self.actions, margin=0, spacing=Space.XS)
        ar.setContentsMargins(Space.SM, Space.XS, Space.SM, Space.XS)
        cp = HoverButton("Copy", "ghost"); cp.setObjectName("rcGhost"); cp.clicked.connect(self._copy)
        cp.setAccessibleName("Copy answer"); self.copy_btn = cp
        ar.addWidget(cp)
        # Feedback sits right after Copy — the row overflows on narrow widths
        # and trailing buttons get clipped out of view
        self.fb_btn = HoverButton("Feedback", "ghost"); self.fb_btn.setObjectName("rcGhost")
        self.fb_btn.setToolTip("Rate or correct this answer (saved to feedback store)")
        self.fb_btn.clicked.connect(self._feedback)
        self.fb_btn.setAccessibleName("Save feedback for this answer")
        ar.addWidget(self.fb_btn)
        self.regen_btn = HoverButton("↻ Regenerate", "ghost"); self.regen_btn.setObjectName("rcGhost")
        self.regen_btn.clicked.connect(self.regen.emit)
        self.branch_btn = HoverButton("⑂ Branch", "ghost"); self.branch_btn.setObjectName("rcGhost")
        self.branch_btn.clicked.connect(self.branch.emit)
        self.branch_btn.setAccessibleName("Branch conversation from this answer")
        self.regen_btn.setAccessibleName("Regenerate answer")
        self.regen_btn.setVisible(show_regen)
        ar.addWidget(self.regen_btn)
        # Branch is per-message (uses the message id) — show it under EVERY
        # answer, not just the last one
        ar.addWidget(self.branch_btn)
        self.md_btn = HoverButton("Copy MD", "ghost"); self.md_btn.setObjectName("rcGhost")
        self.md_btn.clicked.connect(self._copy_md)
        self.md_btn.setAccessibleName("Copy answer as markdown")
        self.quote_btn = HoverButton("Quote", "ghost"); self.quote_btn.setObjectName("rcGhost")
        self.quote_btn.clicked.connect(self._quote)
        self.quote_btn.setAccessibleName("Quote this answer in composer")
        self.speak_btn = HoverButton("Read aloud", "ghost"); self.speak_btn.setObjectName("rcGhost")
        self.speak_btn.setToolTip("Read answer aloud")
        self.speak_btn.setAccessibleName("Read answer aloud")
        self.speak_btn.clicked.connect(self._speak_toggle)
        self._speak_proc = None
        self.kb_btn2 = HoverButton("→ KB", "ghost"); self.kb_btn2.setObjectName("rcGhost")
        self.kb_btn2.clicked.connect(self._save_to_kb)
        self.kb_btn2.setAccessibleName("Save answer to knowledge base")
        self.stats_btn = HoverButton("Stats", "ghost"); self.stats_btn.setObjectName("rcGhost")
        self.stats_btn.setToolTip("Generation & retrieval diagnostics")
        self.stats_btn.clicked.connect(self._toggle_stats)
        self.stats_btn.setAccessibleName("Toggle generation stats")
        ar.addWidget(self.md_btn); ar.addWidget(self.quote_btn)
        ar.addWidget(self.speak_btn); ar.addWidget(self.kb_btn2); ar.addWidget(self.stats_btn)
        self.meta = QLabel(meta); self.meta.setObjectName("rcMeta")
        self.meta2 = QLabel(); self.meta2.setObjectName("rcMeta")
        self.meta2.setWordWrap(True)
        ar.addSpacing(Space.SM)
        ar.addWidget(self.meta)
        ar.addStretch(1)
        col.addWidget(self.actions)
        col.addWidget(self.meta2)
        self._stats_w = QLabel(); self._stats_w.setObjectName("rcMeta")
        self._stats_w.setWordWrap(True); self._stats_w.setTextFormat(Qt.TextFormat.PlainText)
        self._stats_w.hide()
        col.addWidget(self._stats_w)
        self._telemetry = telemetry
        self.set_telemetry(telemetry)
        self.set_followups(followups)

        self.set_sources(sources or [])
        if busy:
            self.actions.hide()
            self.set_thinking("Thinking")
        else:
            self.set_text(text)

    # -- stats drawer
    def set_telemetry(self, t):
        self._telemetry = t
        if t:
            self.stats_btn.setVisible(True)
            self._stats_w.setText(self._stats_text(t))
        else:
            self.stats_btn.setVisible(False)
            self._stats_w.hide()

    def _toggle_stats(self):
        self._stats_w.setVisible(not self._stats_w.isVisible())

    @staticmethod
    def _stats_text(t: dict) -> str:
        def f(v, unit="", nd=1):
            return "n/a" if v is None else f"{v:.{nd}f}{unit}" if isinstance(v, float) else f"{v}{unit}"
        eng = " | ".join(x for x in (t.get("engine"), t.get("model")) if x) or "n/a"
        ctx = (f"{t.get('ctx_used') or 0} / {t.get('ctx') or '?'}"
               + (f" ({t.get('ctx_pct')}%)" if t.get("ctx_pct") is not None else "")) if (t.get("ctx") or t.get("ctx_used")) else "n/a"
        rows = [
            f"engine: {eng}",
            f"stop: {t.get('stop') or 'n/a'}",
            f"TTFT: {f(t.get('ttft'),'s',2)}",
            f"elapsed: {f(t.get('elapsed'),'s')}  ·  tok/s: {f(t.get('tok_s'))}",
            f"tokens: {t.get('tokens','?')}{' (est)' if t.get('tokens_est') else ''} out · prompt ~{t.get('prompt_tokens') or '?'} est",
            f"ctx: {ctx}",
            f"conf: {str(round(t['conf']*100)) + '%' if t.get('conf') is not None else 'n/a'}  ·  ppl: {f(t.get('ppl'),'',2)}",
            f"stage: {('ret ' + str(t['stage_ms']['retrieval']) + 'ms · gen ' + str(int(t['stage_ms']['generation'] or 0)) + 'ms') if t.get('stage_ms') else 'n/a'}",
            f"uniq: {str(t.get('uniq')) + '%' if t.get('uniq') is not None else 'n/a'}  ·  top_sim: {f(t.get('top_sim'),'',3)}",
            f"grounded: {t.get('grounded') or 'n/a'}  ·  {t.get('retrieval') or 'off'} · {t.get('records') or 0} records",
            f"flags: {t.get('sentiment') or '—'} · rev {t.get('revisions') or 0}",
            f"RAM: {(t.get('peak_mem_mb') or 0)/1024:.1f} GB" if t.get('peak_mem_mb') else "RAM: n/a",
            f"words: {t.get('word_count') or '?'} · out cap: {t.get('max_new_tokens') or 'auto'}",
        ]
        return "\n".join(rows)

    # -- follow-up chips (AI-picked from Rama records)
    def set_followups(self, followups):
        if self._fuw is not None:
            self._col.removeWidget(self._fuw)
            self._fuw.deleteLater()
            self._fuw = None
        fus = [q for q in (followups or []) if q][:2]
        if not fus:
            return
        fuw = QWidget(); fw = QHBoxLayout(fuw)
        fw.setContentsMargins(0, Space.XS, 0, 0); fw.setSpacing(Space.SM)
        fw.addWidget(QLabel("Explore:"))
        for q in fus:
            b = HoverButton(q[:90] + ("…" if len(q) > 90 else ""), "ghost")
            b.setObjectName("rcGhost"); b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(q)
            b.clicked.connect(lambda _=False, qq=q: self.fu.emit(qq))
            fw.addWidget(b)
        fw.addStretch(1)
        self._col.addWidget(fuw)
        self._fuw = fuw

    def set_last(self, is_last: bool):
        self.regen_btn.setVisible(is_last)

    def tab_widgets(self) -> list:
        ws = [self.src_btn, self.copy_btn, self.regen_btn, self.fb_btn]
        if self._fuw is not None:
            ws += self._fuw.findChildren(HoverButton)
        return [w for w in ws if w.isVisibleTo(self)]

    def _copy(self):
        QApplication.clipboard().setText(self._text)

    def _copy_md(self):
        """G6: copy answer as markdown (role header + body)."""
        try:
            QApplication.clipboard().setText(f"**Rama:**\n\n{self._text}")
        except Exception:
            pass

    def _quote(self):
        """G6: insert a markdown quote of this answer into the composer."""
        try:
            page = self.window()
            cp = getattr(page, "chat_page", page)
            edit = getattr(cp, "edit", None)
            if edit is not None:
                cur = edit.toPlainText()
                edit.setPlainText((cur + "\n" if cur else "") +
                                  "\n".join("> " + ln for ln in self._text.splitlines()) + "\n")
                edit.setFocus()
        except Exception:
            pass

    def _save_to_kb(self):
        """G6: 'remember this' — append the answer as a text chunk to the KB."""
        try:
            kb = getattr(getattr(self, "_engine_ref", None), "kb", None)
            if kb is None:
                # engine doesn't hold kb; find via window
                w = self.window()
                kb = getattr(getattr(w, "chat_page", None), "kb", None)
            if kb is None or not self._text.strip():
                return
            import tempfile, os
            fd, tmp = tempfile.mkstemp(suffix=".txt", prefix="rcs_saved_")
            with os.fdopen(fd, "w") as f:
                f.write(f"Q: {self.question}\n\nA: {self._text}")
            kb.add(Path(tmp))
            self.kb_btn2.setText("Saved ✓")
        except Exception as exc:
            QMessageBox.warning(self, "Save to KB", str(exc))

    def regenerate_from(self, text: str) -> None:
        """User-card regenerate: resend this prompt as a new turn."""
        if self.worker:
            return
        self.edit.setPlainText(text)
        self.send()

    def edit_resend(self, text: str) -> None:
        """User-card edit: put the prompt back in the composer."""
        self.edit.setPlainText(text)
        self.edit.setFocus()

    def _speak_toggle(self):
        """Read-aloud via macOS `say` (offline TTS); click again to stop."""
        import subprocess, re as _re
        if self._speak_proc is not None and self._speak_proc.poll() is None:
            try: self._speak_proc.terminate()
            except Exception: pass
            self._speak_proc = None
            self.speak_btn.setText("Read aloud")
            return
        # strip markdown-ish noise for cleaner speech
        text = _re.sub(r"[#*`>\[\]()]", " ", self._text or "")
        text = _re.sub(r"\s+", " ", text).strip()[:4000]
        if not text:
            return
        try:
            self._speak_proc = subprocess.Popen(["say", text])
            self.speak_btn.setText("Stop")
            # poll until `say` exits, then restore the icon
            self._speak_timer = QTimer(self)
            self._speak_timer.setInterval(400)
            def _poll():
                if self._speak_proc is None or self._speak_proc.poll() is not None:
                    self._speak_timer.stop()
                    self.speak_btn.setText("Read aloud")
                    self._speak_proc = None
            self._speak_timer.timeout.connect(_poll)
            self._speak_timer.start()
        except Exception:
            self.speak_btn.setText("Read aloud")

    def _feedback(self):
        if self._busy or not self._text.strip():
            return
        dlg = FeedbackDialog(self.question, self._text, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        try:
            from rama_slm.data.feedback import append_feedback, ensure_feedback_file
            ensure_feedback_file(FEEDBACK_TSV)
            # D-a: provenance — enough context to adjudicate retrieval vs gen errors later
            _prov = {}
            try:
                _eng = getattr(self, "_engine_ref", None)
                _prov["model"] = getattr(_eng, "source", "") or getattr(_eng, "label", lambda: "")()
            except Exception:
                pass
            try:
                _prov["sources"] = [
                    {"chunk_id": s.get("chunk_id"), "source": s.get("source"), "score": s.get("score")}
                    for s in (getattr(self, "_src_list", None) or [])][:10]
            except Exception:
                pass
            _pf = getattr(self, "_platform", None)
            _u = getattr(_pf, "user", None) or {}
            # platform path: shared store + unified activity log + server-side user/timestamp
            if _pf is not None and _u:
                _pf._req("POST", "/api/feedback", {
                    "feedback_type": "correction" if v["correct_answer"] else "evaluation",
                    "question": self.question or self._text[:200],
                    "original_answer": self._text,
                    "correct_answer": v["correct_answer"],
                    "context": json.dumps(_prov, ensure_ascii=False)[:4000],
                    "messages": [{"role": "user", "content": self.question},
                                 {"role": "assistant", "content": self._text}],
                    "language": "en", "tags": v["tags"],
                    "source_location": v["source_location"],
                    "rating": v["rating"],
                    "feedback_category": v["feedback_category"],
                    "error_category": v["error_category"],
                    "user_comment": v["user_comment"],
                })
                self.fb_btn.setText("Saved ✓")
                self.fb_btn.setToolTip("Feedback saved to the shared platform store")
                return
            append_feedback(
                FEEDBACK_TSV,
                user_id=str(_u.get("user_id") or _u.get("id") or ""),
                username=str(_u.get("username") or ""),
                context=json.dumps(_prov, ensure_ascii=False)[:4000],
                question=self.question or self._text[:200],
                original_answer=self._text,
                correct_answer=v["correct_answer"],
                feedback_type="correction" if v["correct_answer"] else "evaluation",
                messages=[{"role": "user", "content": self.question},
                          {"role": "assistant", "content": self._text}],
                language="en",
                tags=v["tags"],
                source_location=v["source_location"],
                rating=v["rating"],
                feedback_category=v["feedback_category"],
                error_category=v["error_category"],
                user_comment=v["user_comment"],
            )
            self.fb_btn.setText("Saved ✓")
            self.fb_btn.setToolTip("Feedback saved to the feedback store")
        except Exception as e:
            QMessageBox.warning(self, "Feedback not saved", str(e))

    # -- body: thinking state + markdown/code segments
    def set_thinking(self, label: str):
        self._busy = True
        self.blocks_w.hide()
        self.thinking.show()

    def _new_md(self) -> AutoText:
        w = AutoText()
        w.set_smooth(self._streaming)
        if self._error:
            w.setObjectName("rcErrText")        # colour comes from chat_qss -> follows theme flips
        return w

    def _new_code(self) -> CodeBlock:
        w = CodeBlock()
        w.set_smooth(self._streaming)
        return w

    def _remove_seg(self, w: QWidget):
        self.blocks.removeWidget(w)
        w.setParent(None)
        w.deleteLater()

    def _sync_segments(self, segs: list[tuple]):
        for i, seg in enumerate(segs):
            want_md = seg[0] == "md"
            if i < len(self._segw) and isinstance(self._segw[i], AutoText) != want_md:
                for w in self._segw[i:]:
                    self._remove_seg(w)
                del self._segw[i:]
            if i >= len(self._segw):
                w = self._new_md() if want_md else self._new_code()
                self._segw.append(w)
                self.blocks.addWidget(w)
            w = self._segw[i]
            if want_md:
                w.set_markdown(seg[1])
            else:
                w.set_code(seg[1], seg[2])
        for w in self._segw[len(segs):]:
            self._remove_seg(w)
        del self._segw[len(segs):]

    def _show_body(self):
        self._busy = False
        self.thinking.hide()
        self.blocks_w.show()

    def set_text(self, text: str):
        self._text = text
        if self._busy and not text.strip():
            return                          # keep the living 'Thinking' state until the first token
        if self._busy:
            self._show_body()
        if self._error:
            if not self._segw:
                w = self._new_md()
                self._segw.append(w)
                self.blocks.addWidget(w)
            self._segw[0].set_plain(text)
            return
        self._sync_segments(split_blocks(text) or [("md", "")])

    def set_error(self, text: str):
        self._error = True
        for w in self._segw:
            self._remove_seg(w)
        self._segw.clear()
        self._show_body()
        self.set_text(text)
        # G5: error state gets Retry + Copy details
        try:
            self.actions.show()
            if not hasattr(self, "_err_retry"):
                self._err_retry = HoverButton("Retry", "ghost"); self._err_retry.setObjectName("rcGhost")
                self._err_retry.clicked.connect(self._retry_error)
                self._err_copy = HoverButton("Copy details", "ghost"); self._err_copy.setObjectName("rcGhost")
                self._err_copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
                self.actions.layout().addWidget(self._err_retry)
                self.actions.layout().addWidget(self._err_copy)
        except Exception:
            pass

    def _retry_error(self):
        try:
            w = self.window()
            cp = getattr(w, "chat_page", w)
            if hasattr(cp, "regenerate"):
                cp.regenerate()
        except Exception:
            pass

    def set_streaming(self, on: bool):
        self._streaming = on
        for w in self._segw:
            w.set_smooth(on)
            if not on:
                w.snap()                    # settle to exact heights once streaming ends

    def _split_think(self, text: str) -> tuple[str, str]:
        """E2: extract <think>...</think> reasoning from answer body."""
        m = re.search(r"<think>(.*?)</think>", text, re.S)
        if not m:
            return "", text
        return m.group(1).strip(), text[:m.start()] + text[m.end():]

    def set_thinking_panel(self, think_text: str) -> None:
        """E2: show reasoning in a collapsible section above the answer."""
        if not think_text:
            return
        try:
            self.think_lbl = QLabel(f"💭 Reasoning ({len(think_text.split())} words)")
            self.think_lbl.setObjectName("rcMeta")
            self.think_body = QTextEdit()
            self.think_body.setPlainText(think_text)
            self.think_body.setReadOnly(True)
            self.think_body.setMaximumHeight(120)
            self.think_body.setVisible(False)
            self.think_lbl.mousePressEvent = lambda e: self.think_body.setVisible(not self.think_body.isVisible())
            self.blocks.insertWidget(0, self.think_lbl)
            self.blocks.insertWidget(1, self.think_body)
        except Exception:
            pass

    def finish(self, meta):
        meta = meta if isinstance(meta, str) else ""   # D1: never crash on bool/None
        if "\n" in meta:
            l1, _, l2 = meta.partition("\n")
            self.meta.setText(l1); self.meta2.setText(l2)
        else:
            self.meta.setText(meta); self.meta2.setText("")
        if self._busy:
            self._show_body()
        if not self._segw:
            self.set_text(self._text)
        # E2: surface <think> reasoning if present
        _think, _body = self._split_think(self._text)
        if _think:
            self.set_thinking_panel(_think)
        self.actions.show()

    # -- sources accordion (animated height)
    def _toggle_src(self, on: bool):
        self.src_wrap.set_expanded(on)
        n = self.src_box.count()
        self.src_btn.setText(f"{'▾' if on else '▸'}  {n} source{'s' if n != 1 else ''}")

    def set_sources(self, sources: list[dict]):
        while self.src_box.count():
            w = self.src_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, s in enumerate(sources, 1):
            from html import escape as _esc
            # B5: real clickable frame opens the source viewer at the chunk offset
            cf = _ClickFrame(s, self._preview_source)
            cf.setObjectName("rcSource")
            cf.setCursor(Qt.CursorShape.PointingHandCursor)
            cf.setToolTip("Click to preview full chunk")
            cfl = QVBoxLayout(cf); cfl.setContentsMargins(Space.MD, Space.SM, Space.MD, Space.SM); cfl.setSpacing(Space.XS)
            chd = QHBoxLayout(); chd.setSpacing(Space.SM)
            chd.addWidget(QLabel(f"<b>[{i}] {_esc(str(s['source']))}</b>"))
            csc = QLabel(f"score {s['score']}"); csc.setObjectName("rcSrcScore")
            chd.addWidget(csc); chd.addStretch(1)
            cfl.addLayout(chd)
            cp = QLabel(s["text"][:260].replace("\n", " ") + ("…" if len(s["text"]) > 260 else ""))
            cp.setWordWrap(True); cp.setObjectName("rcSrcText")
            cp.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
            cfl.addWidget(cp)
            self.src_box.addWidget(cf)
        has = bool(sources)
        self.src_btn.setVisible(has)
        self.src_btn.blockSignals(True)
        self.src_btn.setChecked(False)
        self.src_btn.blockSignals(False)
        self.src_wrap.set_expanded(False, animate=False)
        if has:
            self.src_btn.setText(f"▸  {len(sources)} source{'s' if len(sources) != 1 else ''}")


    def _preview_source(self, s: dict) -> None:
        """#10+B5: show the chunk and offer to open the file at its real offset."""
        path = s.get("path") or s.get("source")
        off = s.get("offset", 0)
        dlg = QMessageBox(self)
        dlg.setWindowTitle(f"Source — {s.get('source','?')}")
        dlg.setText(f"chunk {s.get('chunk_id','?')} · offset {off} · score {s.get('score','?')}")
        dlg.setDetailedText(s.get("text", "")[:6000])
        if path and Path(path).exists():
            open_btn = dlg.addButton("Open file at offset", QMessageBox.ButtonRole.AcceptRole)
            dlg.addButton(QMessageBox.StandardButton.Close)
            dlg.exec()
            if dlg.clickedButton() is open_btn:
                self._open_source_at(path, off)
        else:
            dlg.exec()

    def _open_source_at(self, path: str, offset: int) -> None:
        """B5: reveal the matched span — open the file; for text files show
        surrounding context in a dialog since we can't scroll external editors."""
        try:
            raw = Path(path).read_text("utf-8", errors="replace")
            lo = max(0, offset - 400); hi = min(len(raw), offset + 1200)
            excerpt = raw[lo:hi]
            QMessageBox.information(self, f"Source at offset {offset}",
                f"{path}\n\n…{excerpt}…")
        except Exception as exc:
            QMessageBox.warning(self, "Open source", f"Could not open {path}: {exc}")


class JumpPill(HoverButton):
    """Floating 'Jump to latest' pill; fades in/out over the scroll viewport."""

    def __init__(self, parent: QWidget):
        super().__init__("↓  Jump to latest", "float", Radius.PILL, parent)
        self.setObjectName("rcPill")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(self.fontMetrics().horizontalAdvance(self.text()) + Space.XXL + Space.LG, Space.XXL)
        self._want = False
        self._fade = QVariantAnimation(self)
        self._fade.valueChanged.connect(self._fade_step)
        self._fade.finished.connect(self._fade_done)
        self.hide()

    def _fx(self) -> QGraphicsOpacityEffect:
        eff = self.graphicsEffect()
        if not isinstance(eff, QGraphicsOpacityEffect):
            eff = QGraphicsOpacityEffect(self)
            eff.setOpacity(1.0 if self.isVisible() else 0.0)
            self.setGraphicsEffect(eff)
        return eff

    def _fade_step(self, v) -> None:
        eff = self.graphicsEffect()
        if isinstance(eff, QGraphicsOpacityEffect):
            eff.setOpacity(float(v))

    def _fade_done(self) -> None:
        if not self._want:
            self.hide()
        self.setGraphicsEffect(None)            # removed when finished (deletes the effect)

    def reveal(self, on: bool) -> None:
        if not on and not self.isVisible():
            return
        self._fade.stop()
        self._want = on
        ms = _ms(Motion.ENTER_MS if on else Motion.EXIT_MS)
        if ms == 0:
            self.setGraphicsEffect(None)
            self.setVisible(on)
            if on:
                self.raise_()
            return
        start = self._fx().opacity()
        if on:
            self.show()
            self.raise_()
        self._fade.setStartValue(start)
        self._fade.setEndValue(1.0 if on else 0.0)
        self._fade.setDuration(ms)
        self._fade.setEasingCurve(QEasingCurve(Motion.ENTER if on else Motion.EXIT))
        self._fade.start()


class Composer(QPlainTextEdit):
    submit = Signal()
    heightSet = Signal()            # emitted on every height step so the frame can follow in lock-step
    MAX_LINES = 8

    def __init__(self):
        super().__init__()
        self.setObjectName("rcEdit")
        self.setPlaceholderText("Message Rama…")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setTabChangesFocus(True)       # Tab leaves the box (keyboard nav) instead of inserting a tab char
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._sb_on = False
        self.document().setDocumentMargin(2)
        self.document().documentLayout().documentSizeChanged.connect(lambda *_: self._fit())
        self._fit()

    def setFixedHeight(self, h: int) -> None:
        super().setFixedHeight(h)
        self.heightSet.emit()

    def _fit(self):
        doc = self.document()
        # QPlainTextEdit's document height is measured in *lines* and counts soft-wrapped lines,
        # so a long wrapped paragraph grows the box (blockCount() would not).
        lines = max(1, math.ceil(doc.size().height()))
        need = lines > self.MAX_LINES
        if need != self._sb_on:             # slim scrollbar only while the text overflows
            self._sb_on = need
            self.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded if need else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        h = min(lines, self.MAX_LINES) * self.fontMetrics().lineSpacing() + int(doc.documentMargin()) * 2 + Space.SM
        # OutCubic (not InOutCubic): a retarget on every keystroke must not restart from a slow ease-in.
        animate_fixed_height(self, max(Space.XXL, h), Motion.SHIFT_MS, Motion.ENTER)

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submit.emit()
            return
        super().keyPressEvent(e)


class ComposerFrame(SmoothHoverMixin, QFrame):
    """#rcComposer frame. QSS paints fill + hairline; the accent border (eased) and the 2px
    keyboard-focus ring are painted on top, because QSS cannot animate."""
    _fc = 0.0       # focus-border progress
    _kr = 0.0       # keyboard-ring progress (Tab focus only)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if self._fc <= 0.0 and self._kr <= 0.0:
            return
        acc = T.color("accent")
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self._fc > 0.0:
            c = QColor(acc)
            c.setAlphaF(acc.alphaF() * self._fc)
            p.setPen(QPen(c, 1))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                              COMPOSER_RADIUS - 0.5, COMPOSER_RADIUS - 0.5)
        if self._kr > 0.0:
            c = QColor(acc)
            c.setAlphaF(acc.alphaF() * self._kr)
            p.setPen(QPen(c, 2))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), COMPOSER_RADIUS - 2, COMPOSER_RADIUS - 2)
        p.end()


class _QCardButton(HoverButton):
    """Welcome question card — elides its label to the actual column width so
    two-column grid cells can shrink below the text's sizeHint (long corpus
    questions would otherwise force the scroll area twice as wide)."""

    def __init__(self, text: str = "", *args, **kwargs):
        super().__init__(text, *args, **kwargs)
        self._full_text = text

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = max(24, self.width() - 30)   # 14px left padding + right margin
        elided = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, w)
        if self.text() != elided:
            self.setText(elided)


class PlatformGenWorker(QThread):
    """Streams a chat turn through the Rama Platform backend (shared with web app)."""
    token = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, client, question: str, history: list, conv_id):
        super().__init__()
        self.client, self.question, self.history, self.conv_id = client, question, history, conv_id

    def run(self):
        try:
            result = self.client.chat_stream(
                self.question, conversation_id=self.conv_id, history=self.history,
                use_knowledge=True,
                on_event=lambda ev: self.token.emit(ev["text"]) if ev.get("type") == "token" else None)
            from types import SimpleNamespace
            turn = SimpleNamespace(
                text=result["answer"], error=None, tokens=0, elapsed=0.0,
                records=result.get("sources") or [], tokens_estimated=False,
                context_length=0, max_new_tokens=0, prompt_tokens=0,
                finish_reason="stop", word_count=len(result["answer"].split()),
                retrieval_mode="platform", record_count=len(result.get("sources") or []),
                telemetry=result.get("telemetry"),
                follow_ups=result.get("follow_ups") or [],
                saved=result.get("saved"),
                conversation_id=result.get("conversation_id"))
            self.done.emit(turn)
        except Exception as exc:
            self.failed.emit(str(exc))


class ChatPage(QWidget):
    changed = Signal()
    status = Signal()

    def __init__(self, engine: Engine, kb: Knowledge, settings: dict):
        super().__init__()
        self.setObjectName("rcChat")
        self._apply_theme()
        T.changed.connect(self._apply_theme)
        self.engine, self.kb, self.s = engine, kb, settings
        self._plugin_host = None   # set by shell after construction
        self._queue: list[str] = []          # A3: pending messages
        self.session = ChatSession(Store.new())
        # F4: tab strip — several ChatSessions share one engine/kb
        self._tabs: list[ChatSession] = [self.session]
        self._tab_idx = 0
        self.chat = self.session.chat   # compat alias — prefer self.session
        self.worker: GenWorker | None = None
        self.live: AssistantMsg | None = None
        self.buf, self.live_sources = "", []
        self._wel_visible, self._wel_ctx, self._wel_anims, self._glide_token = True, None, [], 0
        self._wel_anim = QVariantAnimation(self)            # fade-out + upward drift of the welcome
        self._wel_anim.valueChanged.connect(self._wel_step)
        self._wel_anim.finished.connect(self._wel_out_done)

        self._flush = QTimer(self); self._flush.setSingleShot(True); self._flush.setInterval(50)
        self._flush.timeout.connect(self._do_flush)
        self._final: dict | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- message scroller (centered column) ---
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(Space.XL, Space.LG + Space.XS, Space.XL, Space.MD)
        hl.addStretch(1)
        col = QWidget()
        col.setMaximumWidth(780)
        col.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.col = QVBoxLayout(col)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.col.setSpacing(Space.XL)
        hl.addWidget(col, 100)
        hl.addStretch(1)
        self.welcome = self._build_welcome()
        self.welcome_wrap = AnimatedHeightContainer(expanded=True)      # collapses smoothly after the fade
        self.welcome_wrap.layout().addWidget(self.welcome)
        self.welcome_wrap._anim.finished.connect(self._wel_collapsed)
        self.col.addWidget(self.welcome_wrap)
        self.msgs = QVBoxLayout()
        self.msgs.setSpacing(Space.XL)
        self.col.addLayout(self.msgs)
        self.col.addStretch(1)
        self.scroll.setWidget(holder)
        self.scroller = SmoothScrollController(self.scroll)
        self.pill = JumpPill(self.scroll.viewport())
        self.pill.clicked.connect(lambda: self.scroller.scroll_to_end(True))
        self.scroller.lockChanged.connect(self._on_lock)
        self.scroll.viewport().installEventFilter(self)
        self.scroll.installEventFilter(self)                # End key -> eased scroll_to_end
        root.addWidget(self.scroll, 1)

        # --- composer (centered, rounded) ---
        wrap = QHBoxLayout()
        wrap.setContentsMargins(Space.XL, Space.XS, Space.XL, Space.MD)
        wrap.addStretch(1)
        cw = QWidget()
        cw.setMaximumWidth(780)
        cw.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        cl = QVBoxLayout(cw)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(Space.SM)

        self.box = ComposerFrame(); self.box.setObjectName("rcComposer")
        bl = QVBoxLayout(self.box)
        bl.setContentsMargins(Space.LG, Space.SM, Space.SM, Space.SM)
        bl.setSpacing(4)
        self.edit = Composer()
        self.edit.submit.connect(self.send)
        self.edit.textChanged.connect(self._update_ctx_meter)
        self.edit.setAccessibleName("Message input")
        self.edit.installEventFilter(self)
        self.edit.heightSet.connect(self._sync_composer)
        bl.addWidget(self.edit)

        bar = QHBoxLayout()
        bar.setSpacing(Space.SM)
        self.kb_btn = HoverButton("", "outline", Radius.PILL)
        self.kb_btn.setObjectName("rcChip")
        self.kb_btn.setCheckable(True)
        self.kb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.kb_btn.setToolTip("Ground answers in your Knowledge base")
        self.kb_btn.setAccessibleName("Ground answers in knowledge base")
        self.kb_btn.setChecked(bool(self.s.get("use_rag", True)))
        self.kb_btn.toggled.connect(lambda v: self.s.update(use_rag=v))
        bar.addWidget(self.kb_btn)
        # A10: ephemeral attachments — paperclip adds files to THIS message only
        self.attach_btn = HoverButton("📎", "outline", Radius.PILL)
        self.attach_btn.setObjectName("rcChip")
        self.attach_btn.setToolTip("Attach files to this message (not saved to KB)")
        self.attach_btn.clicked.connect(self._attach_files)
        bar.addWidget(self.attach_btn)
        self._attachments: list[dict] = []
        # A9: compare mode — run prompt against two presets
        self.compare_btn = HoverButton("⇄", "outline", Radius.PILL)
        self.compare_btn.setObjectName("rcChip")
        self.compare_btn.setToolTip("Compare answer across two presets")
        self.compare_btn.clicked.connect(self._compare_dialog)
        bar.addWidget(self.compare_btn)
        # copy whole conversation to clipboard
        self.copychat_btn = HoverButton("⧉ chat", "outline", Radius.PILL)
        self.copychat_btn.setObjectName("rcChip")
        self.copychat_btn.setToolTip("Copy entire conversation")
        self.copychat_btn.clicked.connect(self._copy_chat)
        bar.addWidget(self.copychat_btn)
        # A4: context-usage meter — est tokens of history+draft vs model ctx
        self._ctx_lbl = QLabel("")
        self._ctx_lbl.setObjectName("rcMeta")
        self._ctx_lbl.setToolTip("Estimated context usage · click when messages are queued")
        self._ctx_lbl.mousePressEvent = lambda e: self._manage_queue()
        bar.addWidget(self._ctx_lbl)
        bar.addStretch(1)
        self.send_btn = HoverButton("↑", "accent", Radius.PILL)
        self.send_btn.setObjectName("rcSend")
        self.send_btn.setFixedSize(Space.XXL, Space.XXL)
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setToolTip("Send (Enter)")
        self.send_btn.setAccessibleName("Send message")
        self.send_btn.clicked.connect(self._send_or_stop)
        bar.addWidget(self.send_btn)
        bl.addLayout(bar)
        cl.addWidget(self.box)

        foot = QLabel(t("foot_hint", self.s.get("lang", "en"))
                      if t("foot_hint", self.s.get("lang", "en")) != "foot_hint"
                      else "Rama runs locally and can make mistakes. Enter to send · Shift+Enter for a new line")
        foot.setObjectName("rcHint")
        # H5: LOCAL badge — amber while a network task (HF download) is active
        self.status_lbl = QLabel("")
        self.status_lbl.setAccessibleName("Generation status")
        self.status_lbl.setProperty("role", "status")   # G2: live region
        self.local_badge = QLabel("● LOCAL")
        self.local_badge.setStyleSheet("color:#3fb950;")
        self.local_badge.setToolTip("Inference is local; badge turns amber during downloads")
        foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        foot_row = QHBoxLayout(); foot_row.setContentsMargins(0, 0, 0, 0)
        foot_row.addWidget(foot); foot_row.addStretch(1)
        foot_row.addWidget(self.status_lbl); foot_row.addWidget(self.local_badge)
        cl.addLayout(foot_row)
        wrap.addWidget(cw, 100)
        wrap.addStretch(1)
        root.addLayout(wrap)
        self.refresh_kb_label()
        self.render()

    def _apply_theme(self):
        self.setStyleSheet(chat_qss() + scrollbar_qss())
        for b in self.findChildren(HoverButton):            # painted surfaces read T.* at paint time
            b.update()
        for f in self.findChildren(ComposerFrame):
            f.update()
        self.update()

    # -- small helpers
    def eventFilter(self, obj, ev):
        t = ev.type()
        if getattr(self, "scroll", None) is not None and obj is self.scroll.viewport() and t == QEvent.Type.Resize:
            self._place_pill()
        if getattr(self, "edit", None) is not None and obj is self.edit and t in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            on = t == QEvent.Type.FocusIn
            kb = on and ev.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
            self.box.setProperty("focus", on)
            self.box._tween("_fc", 1.0 if on else 0.0, Motion.HOVER_MS)     # accent border eases in/out (~120ms)
            self.box._tween("_kr", 1.0 if kb else 0.0, Motion.HOVER_MS)     # 2px ring only for Tab focus
        if getattr(self, "scroll", None) is not None and obj is self.scroll and t == QEvent.Type.KeyPress and ev.key() == Qt.Key.Key_End:
            self.scroller.scroll_to_end(True)
            return True
        if getattr(self, "edit", None) is not None and obj is self.edit and t == QEvent.Type.KeyPress:
            if ev.key() == Qt.Key.Key_Escape and self.worker:
                self._send_or_stop()                        # same path as the Stop button
                return True
            ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if ev.key() == Qt.Key.Key_End and ctrl and not self.edit.toPlainText():
                self.scroller.scroll_to_end(True)           # Ctrl+End jumps only when it isn't editing text
                return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Escape and self.worker:
            self._send_or_stop()
            e.accept()
            return
        if k == Qt.Key.Key_End:                             # text widgets consume End themselves, so only
            self.scroller.scroll_to_end(True)               # buttons / non-text focus reach this
            e.accept()
            return
        super().keyPressEvent(e)

    def relink_tab_order(self) -> None:
        """send -> message scroller -> each message's action buttons (history -> composer -> chip -> send
        is wired by CoffeeShell once both widgets share a window)."""
        prev = self.send_btn
        chain = [self.scroll]
        for a in self._assistants():
            chain.extend(a.tab_widgets())
        for w in chain:
            if w.window() is prev.window():
                QWidget.setTabOrder(prev, w)
                prev = w

    def _update_ctx_meter(self, *_a):
        """A4: show est. context tokens used / available (amber>75%, red>90%)."""
        try:
            est = sum(max(1, len(str(m.get("text") or "")) // 4)
                      for m in self.chat.get("messages", []) if m.get("role") in ("user", "assistant"))
            est += max(1, len(self.edit.toPlainText()) // 4)
            ctx = 0
            try:
                st = self.engine.backend.status()
                ctx = int(getattr(st, "context_length", 0) or 0)
            except Exception:
                pass
            ctx = ctx or int(self.s.get("context", 0) or 0) or 32768
            pct = min(100, int(est / max(ctx, 1) * 100))
            self._ctx_lbl.setText(f"{est//1000}.{est%1000:03d}k / {ctx//1000}k ({pct}%)")
            col = "#e5484d" if pct >= 90 else ("#f5a524" if pct >= 75 else "")
            self._ctx_lbl.setStyleSheet(f"color:{col};" if col else "")
        except Exception:
            pass

    def _sync_composer(self):
        """Resolve edit -> frame layout immediately each height step (no one-frame lag)."""
        self.box.layout().activate()
        self.box.parentWidget().layout().activate()

    def _build_welcome(self) -> QWidget:
        from ._questions import QUESTIONS
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(Space.MD)
        v.setContentsMargins(Space.XL, WELCOME_TOP, Space.XL, 0)
        # heading + subtitle left-aligned
        h = QLabel("How can I help you today?"); h.setObjectName("rcHello")
        h.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        v.addWidget(h)
        _kb_n = sum(len(v) for v in getattr(self.kb, "docs", {}).values())
        _kb_txt = (f"the {_kb_n:,} indexed chunks in your Knowledge base"
                   if _kb_n else "your local model")
        c = QLabel(f"Chat with {_kb_txt} — or ask anything below.")
        c.setObjectName("rcSub"); c.setWordWrap(True)
        c.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        v.addWidget(c)
        v.addSpacing(Space.SM)

        # topic filter chips
        topics = []
        for t, _ in QUESTIONS:
            if t not in topics:
                topics.append(t)
        if getattr(self.kb, "questions", None):
            topics.insert(0, "Corpus")   # harvested knowledge-base questions
        chip_row = _FlowLayout(chip_host := QWidget(), margin=0, spacing=Space.XS)
        chips = {}
        # D11: exclusive selection — picking a topic unchecks "All" (was: both stayed on)
        from PySide6.QtWidgets import QButtonGroup
        self._chip_group = QButtonGroup(chip_host)
        self._chip_group.setExclusive(True)
        for t in ["All"] + topics:
            b = HoverButton(t, "chip", Radius.PILL)
            b.setObjectName("rcChip")
            b.setCheckable(True)
            b.setChecked(t == "All")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self._chip_group.addButton(b)
            chips[t] = b
            chip_row.addWidget(b)
        v.addWidget(chip_host)

        # question cards — up to 100 drawn at random, all from the corpus
        # when it can fill the page (curated bank only tops up a thin corpus),
        # reshuffled on every welcome render (new chat / refresh)
        scroll = QScrollArea()
        scroll.setObjectName("rcQScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        # vertical scroll only — no horizontal scrollbar ever
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._qscroll = scroll
        inner = QWidget()
        # strict grid — exactly two question cards per row
        self._qgrid = QGridLayout(inner)
        self._qgrid.setSpacing(Space.SM)
        self._qgrid.setContentsMargins(Space.SM, Space.SM, Space.SM, Space.SM)
        self._qgrid.setColumnStretch(0, 1)
        self._qgrid.setColumnStretch(1, 1)
        scroll.setWidget(inner)
        v.addWidget(scroll, 1)
        self._deal_questions()
        # topic chips now reshuffle within the filtered topic
        chips["All"].clicked.connect(lambda: self._deal_questions())
        for t in topics:
            chips[t].clicked.connect(lambda _=False, tt=t: self._deal_questions(tt))

        # entrance order for the reverse transition: mark, heading (+ subtitle), then panels
        self._wel_groups = [[h, c], [chip_host], [scroll]]
        return w

    _Q_PER_PAGE = 100  # cards shown per welcome render

    def _deal_questions(self, topic: str = "All") -> None:
        """Deal question cards across two columns (alternating left/right).
        Fresh random set each call — new chat / refresh / topic chip."""
        import random
        from ._questions import QUESTIONS
        corpus: list[str] = []
        try:
            corpus = [str(q).strip() for q in getattr(self.kb, "questions", [])
                      if str(q).strip()]
        except Exception:
            pass
        curated = [(t, q.strip()) for t, q in QUESTIONS if q.strip()]

        def _uniq(items):
            seen, out = set(), []
            for t, q in items:
                k = q.lower()
                if k and k not in seen:
                    seen.add(k); out.append((t, q))
            return out

        if topic == "All":
            # every card comes from the corpus when it can fill the page;
            # the curated bank only tops up a thin corpus
            deal = _uniq([("Corpus", q) for q in corpus])
            random.shuffle(deal)
            deal = deal[: self._Q_PER_PAGE]
            if len(deal) < self._Q_PER_PAGE:
                have = {q.lower() for _, q in deal}
                fill = [p for p in _uniq(curated) if p[1].lower() not in have]
                random.shuffle(fill)
                deal += fill[: self._Q_PER_PAGE - len(deal)]
        else:
            items = ([("Corpus", q) for q in corpus] if topic == "Corpus" else []) + \
                    [(t, q) for t, q in curated if t == topic]
            pool = _uniq(items)
            random.shuffle(pool)
            deal = pool[: self._Q_PER_PAGE]
        # clear old cards
        while self._qgrid.count():
            it = self._qgrid.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        for i, (t, q) in enumerate(deal):
            b = _QCardButton(q, "ghost", Radius.MD)
            b.setObjectName("rcQBtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"{t} — {q}")
            b.setMinimumHeight(52)
            b.setMinimumWidth(0)
            # Ignored: column width comes from the grid, not the text hint —
            # the button elides instead of pushing the second column off-view
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            b.setStyleSheet("text-align: left; padding-left: 14px;")
            b.clicked.connect(lambda _=False, text=q: self.ask(text))
            self._qgrid.addWidget(b, i // 2, i % 2)
        # pin cards to the top — empty rows below collapse
        self._qgrid.setRowStretch((len(deal) + 1) // 2, 1)
        if not deal:
            lbl = QLabel("Ask anything — your Knowledge base has no questions indexed yet.")
            lbl.setObjectName("rcSub"); lbl.setWordWrap(True)
            self._qgrid.addWidget(lbl, 0, 0, 1, 2)

    # -- welcome <-> conversation transition -------------------------------------------------
    def _wel_reset(self) -> None:
        """Stop every welcome animation and drop its effects/offsets (visibility is left alone)."""
        self._wel_ctx = None
        self._wel_anim.stop()
        self.welcome_wrap._anim.stop()
        for a in self._wel_anims:
            a.stop()
            a.deleteLater()
        self._wel_anims.clear()
        self.welcome.setGraphicsEffect(None)
        for grp in self._wel_groups:
            for x in grp:
                x.setGraphicsEffect(None)
        self.welcome.layout().setContentsMargins(0, WELCOME_TOP, 0, 0)

    def _wel_hide_now(self) -> None:
        self._glide_token += 1
        self._wel_reset()
        self.welcome_wrap.set_expanded(False, animate=False)
        self.welcome_wrap.setVisible(False)
        self._wel_visible = False

    def _wel_show(self, animate: bool) -> None:
        self._glide_token += 1
        self._wel_reset()
        # fresh shuffle each time the welcome appears (new chat, refresh, return)
        try:
            self._deal_questions()
        except Exception:
            pass
        self.welcome_wrap.setVisible(True)
        self.welcome_wrap.set_expanded(True, animate=False)
        self._wel_visible = True
        if not animate or _ms(Motion.ENTER_MS) == 0:
            return
        tok = self._glide_token
        for i, grp in enumerate(self._wel_groups):          # staggered: +40ms each, 200ms OutCubic
            effs = []
            for x in grp:
                e = QGraphicsOpacityEffect(x)
                e.setOpacity(0.0)                           # set before the first paint: no flash
                x.setGraphicsEffect(e)
                effs.append(e)
            a = QVariantAnimation(self)
            a.setStartValue(0.0)
            a.setEndValue(1.0)
            a.setDuration(_ms(Motion.ENTER_MS - 20))
            a.setEasingCurve(QEasingCurve(Motion.ENTER))
            a.valueChanged.connect(lambda v, es=effs: self._wel_fx_set(es, v))
            a.finished.connect(lambda g=grp, t=tok: self._wel_fx_clear(g, t))
            self._wel_anims.append(a)
            QTimer.singleShot(i * 40, lambda a=a, t=tok: a.start() if t == self._glide_token else None)

    @staticmethod
    def _wel_fx_set(effs, v) -> None:
        for e in effs:
            e.setOpacity(float(v))

    def _wel_fx_clear(self, grp, tok) -> None:
        if tok != self._glide_token:
            return
        for x in grp:
            x.setGraphicsEffect(None)                       # effect only lives for the fade

    def _enter_chat(self, build) -> None:
        """Welcome -> conversation. Order: (1) welcome fades out + drifts up 16px (InCubic, 160ms),
        (2) THEN the height collapses (InCubic) and `build()` adds the first messages (FadeSlide).
        The welcome is at opacity 0 before anything else appears, so the two never overlap."""
        if not self._wel_visible:
            build()
            return
        self._wel_visible = False
        self._glide_token += 1
        self._wel_reset()
        if _ms(Motion.EXIT_MS) == 0:
            self.welcome_wrap.set_expanded(False, animate=False)
            self.welcome_wrap.setVisible(False)
            build()
            return
        eff = QGraphicsOpacityEffect(self.welcome)
        eff.setOpacity(1.0)
        self.welcome.setGraphicsEffect(eff)
        self._wel_ctx = build
        a = self._wel_anim
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setDuration(_ms(Motion.EXIT_MS))
        a.setEasingCurve(QEasingCurve(Motion.EXIT))
        a.start()

    def _wel_step(self, t) -> None:
        t = float(t)
        eff = self.welcome.graphicsEffect()
        if isinstance(eff, QGraphicsOpacityEffect):
            eff.setOpacity(1.0 - t)
        self.welcome.layout().setContentsMargins(0, WELCOME_TOP - round(Space.LG * t), 0, 0)

    def _wel_out_done(self) -> None:
        build, self._wel_ctx = self._wel_ctx, None
        if build is None:                                   # cancelled (render / reset)
            return
        self.welcome_wrap.set_expanded(False)               # smooth collapse, InCubic
        build()

    def _wel_collapsed(self) -> None:
        if self.welcome_wrap.is_expanded() or self._wel_visible:
            return
        self.welcome_wrap.setVisible(False)                 # fully out of the layout (no spacing left behind)
        self.welcome.setGraphicsEffect(None)                # safe now: hidden, so no frame at full opacity
        self.welcome.layout().setContentsMargins(0, WELCOME_TOP, 0, 0)

    def refresh_kb_label(self):
        n = self.kb.chunk_count
        self.kb_btn.setText(f"📚  Knowledge · {len(self.kb.docs)} docs" if n else "📚  Knowledge · empty")

    def _scroll_end(self, animated: bool = False):
        QTimer.singleShot(30, lambda: self.scroller.scroll_to_end(animated))

    def _place_pill(self):
        vp = self.scroll.viewport()
        self.pill.move((vp.width() - self.pill.width()) // 2, vp.height() - self.pill.height() - Space.LG)

    def _on_lock(self, locked: bool):
        """User scrolled away mid-generation -> auto-scroll yields and the pill fades in."""
        self._place_pill()
        self.pill.reveal(locked and self.worker is not None)

    def _append(self, w: QWidget) -> QWidget:
        """Add a message with the fade + 10px upward-slide entrance."""
        a = FadeSlideAnimator(w)
        self.msgs.addWidget(a)
        a.play()
        QTimer.singleShot(0, self.relink_tab_order)
        return a

    def _assistants(self):
        for i in range(self.msgs.count()):
            w = self.msgs.itemAt(i).widget()
            w = w.child if isinstance(w, FadeSlideAnimator) else w
            if isinstance(w, AssistantMsg):
                yield w

    def _set_busy(self, busy: bool):
        b = self.send_btn
        b.setText("■" if busy else "↑")
        b.setToolTip("Stop generating (Esc)" if busy else "Send (Enter)")
        b.setAccessibleName("Stop generating" if busy else "Send message")
        b.setProperty("stop", busy)
        b._tween("_st", 1.0 if busy else 0.0, Motion.HOVER_MS)

    def _turn_telemetry(self, m: dict) -> dict:
        text = m.get("text") or ""
        words = re.findall(r"\w+", text.casefold())
        uniq = None
        if len(words) >= 6:
            grams = [tuple(words[i:i + 3]) for i in range(len(words) - 2)]
            uniq = round(100 * len(set(grams)) / len(grams)) if grams else None
        st = {}
        try:
            if not self.engine.demo:
                _s = self.engine.backend.status()
                st = {"engine": getattr(_s, "engine", None), "model": getattr(_s, "model", None),
                      "context_length": getattr(_s, "context_length", 0)}
        except Exception:
            pass
        ctx = m.get("context_length") or st.get("context_length") or 0
        used = (m.get("prompt_tokens") or 0) + (m.get("tokens") or 0)
        elapsed = m.get("elapsed") or 0
        tokens = m.get("tokens") or 0
        recs = m.get("records") or []
        scores = [r.get("score") for r in recs if isinstance(r, dict) and r.get("score") is not None]
        try:
            import resource
            peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
        except Exception:
            peak_mb = None
        return {
            "engine": st.get("engine"), "model": st.get("model") or st.get("source"),
            "stop": m.get("finish_reason"), "elapsed": round(elapsed, 2),
            "ttft": round(self._gen_ttft, 2) if getattr(self, "_gen_ttft", None) is not None else None,
            "tok_s": round(tokens / elapsed, 1) if elapsed else None,
            "tokens": tokens, "tokens_est": bool(m.get("tokens_estimated")),
            "prompt_tokens": m.get("prompt_tokens"), "ctx": ctx or None,
            "ctx_used": used or None,
            "ctx_pct": round(used / ctx * 100, 1) if ctx else None,
            "uniq": uniq, "retrieval": m.get("retrieval_mode"),
            "records": m.get("record_count"), "word_count": m.get("word_count"),
            "max_new_tokens": m.get("max_new_tokens"),
            "top_sim": max(scores) if scores else None,
            "stage_ms": {"retrieval": getattr(getattr(self.engine, "backend", None), "_last_retrieval_ms", None),
                         "generation": round(max(0.0, elapsed - (getattr(getattr(self.engine, "backend", None), "_last_retrieval_ms", 0) or 0) / 1000), 1) * 1000 if elapsed else None,
                         "eval": None},
            "grounded": f"{len(m.get('sources') or [])}/{m.get('record_count') or 0}" if (m.get("record_count") or 0) else "n/a",
            "conf": None, "ppl": None, "sentiment": None, "revisions": 0,
            "peak_mem_mb": round(peak_mb) if peak_mb else None,
        }

    def _meta(self, m: dict) -> str:
        if m.get("error"):
            return ""          # D1: error text already carries the ⚠ line
        if not m.get("tokens") and m.get("finish_reason") != "stopped":
            return ""
        elapsed = m.get("elapsed") or 0
        tps = m["tokens"] / elapsed if elapsed else 0
        est = " (est)" if m.get("tokens_estimated") else ""
        perf = [f"{m['tokens']}{est} tokens", f"{elapsed:.1f}s", f"{tps:.1f} tok/s"]
        try:
            if not self.engine.demo:
                st = self.engine.backend.status()
                if st.engine:
                    perf.append(st.engine)
        except Exception:
            pass
        diag = []
        if m.get("word_count"):
            diag.append(f"{m['word_count']} words")
        if m.get("retrieval_mode") and m.get("retrieval_mode") != "off":
            diag.append(f"retrieval: {m['retrieval_mode']}")
        if m.get("record_count"):
            diag.append(f"{m['record_count']} records")
        if m.get("context_length"):
            diag.append(f"ctx {m['context_length']}")
        if m.get("max_new_tokens"):
            diag.append(f"out {m['max_new_tokens']}")
        if m.get("prompt_tokens"):
            diag.append(f"prompt ~{m['prompt_tokens']} est")
        if m.get("finish_reason") and m.get("finish_reason") != "stop":
            diag.append(m["finish_reason"])
        line1 = " · ".join(perf)
        return line1 + ("\n" + " · ".join(diag) if diag else "")

    # -- rendering
    def _clear(self):
        while self.msgs.count():
            w = self.msgs.takeAt(0).widget()
            if w:
                w.deleteLater()

    _WINDOW = 60   # R7: render at most this many messages; older collapse

    def render(self, welcome_anim: bool = False):
        self._sweep_interrupted()
        self._clear()
        ms = self.chat["messages"]
        _total = len(ms)
        if _total > self._WINDOW and not getattr(self, "_show_all", False):
            ms = ms[-self._WINDOW:]
        if ms:
            self._wel_hide_now()                            # saved chats load instantly (also cancels a pending glide)
        else:
            self._wel_show(animate=welcome_anim and not self._wel_visible)
        last_q = ""
        for i, m in enumerate(ms):
            if m["role"] == "user":
                last_q = m["text"]
                self.msgs.addWidget(UserMsg(m["text"], page=self))
            else:
                a = AssistantMsg(m["text"], m.get("sources"), self._meta(m), bool(m.get("error")),
                                 show_regen=(i == len(ms) - 1), followups=m.get("followups"),
                                 question=last_q, engine=self.engine, telemetry=self._turn_telemetry(m))
                a.regen.connect(self.regenerate)
                a.fu.connect(self._ask_followup)
                a.branch.connect(lambda mid=m.get("id"): self._branch_from(mid))
                self.msgs.addWidget(a)
        if _total > self._WINDOW and not getattr(self, "_show_all", False):
            earlier = HoverButton(f"↑ Show {_total - self._WINDOW} earlier messages", "ghost", Radius.PILL)
            earlier.clicked.connect(self._show_earlier)
            self.msgs.insertWidget(0, earlier)
        self._scroll_end()
        QTimer.singleShot(0, self.relink_tab_order)

    def _show_earlier(self) -> None:
        self._show_all = True
        self.render(welcome_anim=False)

    def _sweep_interrupted(self) -> None:
        """Crash recovery: messages stuck in 'streaming' status get marked
        interrupted — their partial text is already persisted."""
        for m in self.chat.get("messages", []):
            if m.get("status") == "streaming":
                m.pop("status", None)
                if m.get("text") and not m.get("error"):
                    m["finish_reason"] = "interrupted"
                elif not m.get("text"):
                    m["text"] = "(interrupted)"
                    m["error"] = True

    def load_chat(self, chat: dict):
        if self.worker:
            return
        chat = dict(chat)
        chat["messages"] = [dict(m) for m in chat.get("messages", [])]
        # F4: if this chat is already an open tab, switch to it; else open new tab
        for i, t in enumerate(self._tabs):
            if t.id == chat.get("id"):
                self.switch_tab(i); return
        self.session = ChatSession(chat)
        self._tabs.append(self.session)
        self._tab_idx = len(self._tabs) - 1
        self.chat = self.session.chat
        self.render(welcome_anim=not chat.get("messages"))
        self._sync_tabs()
        self.changed.emit()

    def load_platform_conversation(self, conv_id: str) -> None:
        """Open a server-side platform conversation (shared with web app)."""
        pf = getattr(self, "_platform", None)
        if pf is None or not getattr(pf, "user", None):
            return
        try:
            conv = pf.conversation(conv_id)
        except Exception:
            return
        msgs = [{"role": m.get("role", ""), "text": m.get("text", "")}
                for m in conv.get("messages", [])
                if m.get("role") in ("user", "assistant") and m.get("text")]
        chat = {"id": f"plat_{conv_id}", "platform_conv_id": conv_id,
                "title": conv.get("title") or "Platform chat",
                "messages": msgs,
                "updated": (conv.get("updatedAt") or 0) / 1000.0}
        self.load_chat(chat)

    def new_chat(self):
        if self.worker:
            return
        self.session = ChatSession(Store.new())
        self._tabs.append(self.session)
        self._tab_idx = len(self._tabs) - 1
        self.chat = self.session.chat
        self.render(welcome_anim=True)                      # staggered welcome entrance
        self.edit.setFocus()
        self._sync_tabs()
        self.changed.emit()

    def switch_tab(self, idx: int) -> None:
        """F4: switch between open chat tabs (same engine, different session)."""
        if self.worker or not (0 <= idx < len(self._tabs)):
            return
        self._tab_idx = idx
        self.session = self._tabs[idx]
        self.chat = self.session.chat
        self.render(welcome_anim=False)
        self._sync_tabs()
        self.changed.emit()

    def _sync_tabs(self) -> None:
        """F4: rebuild the tab strip from self._tabs.
        The strip was removed (it cluttered the composer with up to 6
        un-closable pills) — kept as a no-op so callers stay safe."""

    # -- actions
    def ask(self, text: str):
        self.edit.setPlainText(text)
        self.send()

    def regenerate_from(self, text: str) -> None:
        """User-card Regenerate: resend this prompt as a new turn."""
        if self.worker:
            return
        self.ask(text)

    def edit_resend(self, text: str) -> None:
        """User-card Edit: put the prompt back in the composer for editing."""
        self.edit.setPlainText(text)
        self.edit.setFocus()

    def regenerate(self):
        if self.worker:
            return
        # D16: verify engine ready BEFORE mutating — a failed send must not
        # lose the previous answer (was: pop-then-ask diverged on disk)
        if not self.engine.ready:
            return
        msgs = self.chat["messages"]
        # keep the old answer as an alternate variant instead of dropping it
        dropped = []
        while msgs and msgs[-1]["role"] == "assistant":
            dropped.append(msgs.pop())
        if msgs and msgs[-1]["role"] == "user":
            text = msgs.pop()["text"]
            # D-17: stash alternates for the NEW user turn ask() is about to
            # append — re-appending a stub here duplicated the user message
            self._pending_variants = ([d.get("text", "") for d in reversed(dropped)]
                                      if dropped else None)
            self.render()
            self.ask(text)
        else:
            # nothing to regenerate — restore what we popped
            msgs.extend(reversed(dropped))
            Store.save(self.chat)
            self.render()

    def _branch_from(self, msg_id):
        """A2: copy the conversation up to msg_id into a new chat."""
        try:
            new_session = self.session.branch_from(msg_id)
            Store.save(new_session.chat)
            self.session = new_session
            self.chat = self.session.chat
            self.render(welcome_anim=False)
            self.changed.emit()
        except Exception as exc:
            self.status.emit(f"branch failed: {exc}")

    def _send_queued(self, text: str) -> None:
        """A3: dispatch a queued message through the normal send path."""
        if self.worker:
            self._queue.insert(0, text)   # still busy — requeue at front
            return
        # bypass send()'s queue branch by calling the inner logic directly
        self._dispatch(text)

    def _dispatch(self, text: str) -> None:
        """A3: shared send body — send() and _send_queued both land here."""
        _pf = getattr(self, "_platform", None)
        if _pf is not None and getattr(_pf, "user", None):
            return self._dispatch_platform(text, _pf)
        if not self.engine.ready:
            err = AssistantMsg("No model loaded — load a local model or connect to the shared backend.", error=True, engine=self.engine)
            # one-click attach: tries the live daemon; on success resends the prompt
            b = HoverButton("Connect to shared backend", "ghost")
            b.setObjectName("rcGhost")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            def _connect(_=False):
                ok, msg = try_attach_daemon(getattr(self.engine, "backend", None))
                if ok:
                    b.setText("Connected ✓ — sending…")
                    b.setEnabled(False)
                    QTimer.singleShot(150, lambda: self._dispatch(text))
                else:
                    b.setText("Connect failed — see Configuration")
                    b.setToolTip(msg)
            b.clicked.connect(_connect)
            err.actions.layout().addWidget(b)
            self._enter_chat(lambda: (self._append(err), self._scroll_end(True)))
            return
        self.edit.clear()
        # A8: per-chat overrides win over globals for this message only
        _eff = dict(self.s)
        _eff.update(self.chat.get("overrides") or {})
        _q = rewrite_query(text, self.chat.get("messages", [])[:-1])
        if self.kb_btn.isChecked():
            # B4: hybrid BM25+dense when embedding engine loaded, else BM25
            _dense = getattr(getattr(self.engine, "backend", None), "embed_engine", None)
            _dense_fn = None
            if _dense is not None and getattr(_dense, "is_loaded", lambda: False)():
                def _dense_fn(q, _e=_dense):
                    try:
                        import numpy as np
                        qv = _e.embed([q])[0]
                        scored = []
                        for path, chunks in self.kb.docs.items():
                            for i, c in enumerate(chunks):
                                cv = _e.embed([c])[0]
                                sim = float(np.dot(qv, cv) / (np.linalg.norm(qv) * np.linalg.norm(cv) + 1e-9))
                                scored.append((f"{path}#c{i}", sim))
                        return sorted(scored, key=lambda x: -x[1])[:12]
                    except Exception:
                        return []
            sources = hybrid_search(self.kb, _q, k=int(_eff.get("rag_k", 4)), dense_fn=_dense_fn)
        else:
            sources = []
        _umsg = {"role": "user", "text": text,
                 "id": f"m_{uuid.uuid4().hex[:12]}"}
        _pv = getattr(self, "_pending_variants", None)
        if _pv:
            _umsg["_variants"] = _pv
            self._pending_variants = None
        self.chat["messages"].append(_umsg)
        if self.chat["title"] == "New conversation":
            self.chat["title"] = text[:60]
        # autosave: streaming placeholder persisted from the start so a
        # crash/close mid-generation never loses the in-progress answer
        self._live_msg = {"role": "assistant", "text": "", "status": "streaming",
                          "sources": sources, "id": f"m_{uuid.uuid4().hex[:12]}"}
        self._last_question = text
        self._wc_attempts = 0
        self.chat["messages"].append(self._live_msg)
        Store.save(self.chat)
        user = UserMsg(text, page=self)
        self.live = live = AssistantMsg("", sources, busy=True, question=text, engine=self.engine)
        live.set_streaming(True)
        live.branch.connect(lambda mid=self._live_msg.get("id"): self._branch_from(mid))
        live.regen.connect(self.regenerate)
        live.fu.connect(self._ask_followup)
        self.buf, self.live_sources = "", sources
        # I3: crash-safe autosave — partial answer survives a crash
        self._partial_path = Path.home() / ".rama" / "partials" / f"{self.chat['id']}.partial"
        self._partial_timer = QTimer(self)
        self._partial_timer.setInterval(2000)
        self._partial_timer.timeout.connect(self._write_partial)
        self._partial_timer.start()
        self._enter_chat(lambda: (self._append(user), self._append(live), self._scroll_end(True)))
        self.engine.apply(_eff)
        # F5: on_send plugin hook (may annotate/transform — results logged)
        try:
            _ph = getattr(getattr(self, "_plugin_host", None), "call", None)
            if _ph is None:
                _ph = getattr(getattr(self.window(), "plugin_host", None), "call", None)
            if _ph:
                _ph("on_send", question=text, chat_id=self.chat["id"])
        except Exception:
            pass
        _host = getattr(self.engine, "_host", None)
        if _host is not None:
            _host.begin_generation()
        # D-25: clear stale cancel HERE (before the worker thread starts) —
        # resetting inside stream() raced with a Stop pressed pre-start
        try:
            self.engine.backend._worker_cancel = False
        except Exception:
            pass
        # D-09: exclude the just-appended user turn — build_prompt_full adds
        # "### Question" itself, so including it duplicated the question
        _msgs = self.chat["messages"]
        _hist_src = _msgs[:-1] if (_msgs and _msgs[-1].get("role") == "user"
                                   and _msgs[-1].get("text") == text) else _msgs
        _hist = [m for m in _hist_src if m.get("role") in ("user", "assistant", "summary")
                 and m.get("text") and not m.get("error")]
        # A6: compact when history exceeds budget (rolling summary, no model call)
        _hist = compact_history(_hist, budget_tokens=int(_eff.get("history_budget", 1500)))
        _sys = (self.s.get("system_prompt")
                or getattr(getattr(self.engine, "backend", None), "config", None)
                and self.engine.backend.config.system_prompt) or ""
        self.engine.sync(_hist)
        _att = self._attachment_context()
        if _att:
            text_prompt = text + "\n\n" + _att
        else:
            text_prompt = text
        self._last_prompt = build_prompt_full(
            text_prompt, sources, history=_hist, system_prompt=_sys)
        # D-23: structured messages for engines with a real chat template;
        # word-count asks keep the flat path (continuation needs text)
        _mw = required_min_words(text)
        self._last_messages = (None if _mw else build_messages(
            text_prompt, sources, history=_hist, system_prompt=_sys))
        self.worker = GenWorker(self.engine, self._last_prompt, sources,
                                min_words=_mw, messages=self._last_messages)
        # A10: attachments are ephemeral — clear after dispatch
        self._attachments.clear()
        self.attach_btn.setText("📎")
        self._gen_t0 = time.time()
        self._gen_ttft = None
        self.engine._active_worker = self.worker
        self.worker.token.connect(self._on_token)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_fail)
        # Qt owns teardown: without this, dropping the last Python ref while
        # the thread is still finishing aborts in ~QThread (crash A6F1E405)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.finished.connect(lambda: setattr(self.engine, "_active_worker", None))
        self.worker.finished.connect(self._cleanup)
        self._set_busy(True)
        self._set_status_text("Generating…")
        self.changed.emit()
        self.worker.start()

    def _attach_files(self) -> None:
        """A10: pick files, read text, hold for next message (ephemeral)."""
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Attach files", "",
            "Text (*.txt *.md *.csv *.json *.py *.html);;All files (*)")
        for p in paths:
            try:
                raw = Path(p).read_text("utf-8", errors="replace")[:8000]
                self._attachments.append({"name": Path(p).name, "path": p, "text": raw})
            except Exception:
                pass
        if self._attachments:
            self.attach_btn.setText(f"📎{len(self._attachments)}")

    def _attachment_context(self) -> str:
        if not self._attachments:
            return ""
        parts = ["### Attached files (ephemeral — this message only)"]
        for a in self._attachments:
            parts.append(f"--- {a['name']} ---\n{a['text'][:4000]}")
        return "\n\n".join(parts)

    def _compare_dialog(self) -> None:
        """A9: pick two presets, run the last user question against both."""
        presets = load_presets()
        if len(presets) < 2:
            QMessageBox.information(self, "Compare", "Save at least two presets on the Configuration page first.")
            return
        names = [p["name"] for p in presets]
        a, ok1 = QInputDialog.getItem(self, "Compare — model A", "Preset:", names, 0, False)
        b, ok2 = QInputDialog.getItem(self, "Compare — model B", "Preset:", names, 1, False)
        if not (ok1 and ok2) or a == b:
            return
        # last user message as the question
        q = next((m["text"] for m in reversed(self.chat["messages"]) if m.get("role") == "user"), "")
        if not q:
            QMessageBox.information(self, "Compare", "Send a message first.")
            return
        self.compare_btn.setEnabled(False)
        self.compare_btn.setText("…")
        def _run():
            try:
                runner = CompareRunner(self.engine, self.kb, self.s)
                results = runner.run(q, [a, b])
                QTimer.singleShot(0, lambda: self._show_compare(results, a, b))
            except Exception as exc:
                QTimer.singleShot(0, lambda: QMessageBox.warning(self, "Compare", str(exc)))
            finally:
                QTimer.singleShot(0, lambda: (self.compare_btn.setEnabled(True), self.compare_btn.setText("⇄")))
        import threading
        threading.Thread(target=_run, daemon=True).start()

    def _show_compare(self, results: list[dict], a: str, b: str) -> None:
        dlg = QDialog(self); dlg.setWindowTitle("Compare results"); dlg.resize(720, 520)
        v = QVBoxLayout(dlg)
        for r in results:
            name = r.get("preset", "?")
            body = r.get("error") or r.get("text", "")
            box = QTextEdit(); box.setReadOnly(True)
            box.setPlainText(f"=== {name} ({r.get('model','')}) ===\n\n{body}")
            v.addWidget(box)
        dlg.exec()

    def _set_status_text(self, text: str) -> None:
        """G2: visible + accessible status announcements."""
        try:
            self.status_lbl.setText(text)
            self.status_lbl.setAccessibleName(text)
        except Exception:
            pass

    def _update_queue_hint(self) -> None:
        n = len(self._queue)
        if hasattr(self, "_ctx_lbl"):
            self._ctx_lbl.setText(f"{n} queued" if n else "")
        # A3+: visible queue — clicking the hint opens a manager dialog
        if n and hasattr(self, "_ctx_lbl"):
            self._ctx_lbl.setToolTip("\n".join(self._queue[:5]) + "\n(click to manage)")
            self._ctx_lbl.setCursor(Qt.CursorShape.PointingHandCursor)

    def _copy_chat(self) -> None:
        """Copy the whole conversation as readable text."""
        lines = [f"# {self.chat.get('title','Chat')}", ""]
        for m in self.chat.get("messages", []):
            if m.get("status") == "streaming":
                continue
            who = "You" if m.get("role") == "user" else "Rama"
            lines += [f"**{who}:**", str(m.get("text", "")), ""]
        try:
            QApplication.clipboard().setText("\n".join(lines))
            self.status.emit("conversation copied")
        except Exception:
            pass

    def _manage_queue(self) -> None:
        """A3+: view/edit/clear the pending queue."""
        if not self._queue:
            return
        dlg = QDialog(self); dlg.setWindowTitle("Message queue")
        v = QVBoxLayout(dlg)
        lst = QListWidget()
        for i, q in enumerate(self._queue):
            lst.addItem(f"{i+1}. {q[:80]}")
        v.addWidget(lst)
        row = QHBoxLayout()
        rm = QPushButton("Remove selected"); rm.clicked.connect(
            lambda: (self._queue.pop(lst.currentRow()) if 0 <= lst.currentRow() < len(self._queue) else None,
                     lst.takeItem(lst.currentRow()), self._update_queue_hint()))
        clr = QPushButton("Clear all"); clr.clicked.connect(
            lambda: (self._queue.clear(), lst.clear(), self._update_queue_hint()))
        row.addWidget(rm); row.addWidget(clr); v.addLayout(row)
        dlg.exec()

    def _send_or_stop(self):
        if self.worker:
            self.engine.cancel()
        else:
            self.send()

    def _ask_followup(self, q: str):
        self.edit.setPlainText(q)
        self.edit.setFocus()
        self.send()

    _SECRET_RE = re.compile(r"(sk-[A-Za-z0-9]{20,}|api[_-]?key\s*[:=]\s*\S+|"
                            r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                            r"ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})")

    def send(self):
        text = self.edit.toPlainText().strip()
        if not text:
            return
        # H6: warn before sending something that looks like a credential
        if self._SECRET_RE.search(text):
            r = QMessageBox.warning(self, "Possible secret",
                "This message looks like it contains an API key or private key.\n"
                "It will be sent to the local model and may be saved in chat history.\n\nSend anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
        if self.worker:
            # A3: queue the message instead of dropping it; visible count in hint
            self._queue.append(text)
            self.edit.clear()
            self._update_queue_hint()
            return
        self.edit.clear()                                   # composer height eases back to one line
        self._dispatch(text)
    def _dispatch_platform(self, text: str, pf) -> None:
        """Platform-backed turn: same UI scaffolding, shared backend data."""
        self.edit.clear()
        _umsg = {"role": "user", "text": text, "id": f"m_{uuid.uuid4().hex[:12]}"}
        self.chat["messages"].append(_umsg)
        if self.chat["title"] == "New conversation":
            self.chat["title"] = text[:60]
        self._live_msg = {"role": "assistant", "text": "", "status": "streaming",
                          "sources": [], "id": f"m_{uuid.uuid4().hex[:12]}"}
        self.chat["messages"].append(self._live_msg)
        Store.save(self.chat)
        user = UserMsg(text, page=self)
        self.live = live = AssistantMsg("", [], busy=True, question=text, engine=self.engine)
        live.set_streaming(True)
        live.branch.connect(lambda mid=self._live_msg.get("id"): self._branch_from(mid))
        live.regen.connect(self.regenerate)
        live.fu.connect(self._ask_followup)
        self.buf, self.live_sources = "", []
        self._partial_path = Path.home() / ".rama" / "partials" / f"{self.chat['id']}.partial"
        self._partial_timer = QTimer(self)
        self._partial_timer.setInterval(2000)
        self._partial_timer.timeout.connect(self._write_partial)
        self._partial_timer.start()
        self._enter_chat(lambda: (self._append(user), self._append(live), self._scroll_end(True)))
        _hist = [{"role": m["role"], "content": m.get("text", "")}
                 for m in self.chat["messages"][:-2]
                 if m.get("role") in ("user", "assistant") and m.get("text") and not m.get("error")][-20:]
        self.worker = PlatformGenWorker(
            pf, text, _hist, self.chat.get("platform_conv_id"))
        self._platform_followups = None
        self._gen_t0 = time.time()
        self._gen_ttft = None
        self.worker.token.connect(self._on_token)
        def _plat_done(turn):
            self._platform_followups = getattr(turn, "follow_ups", None) or []
            _saved = getattr(turn, "saved", None) or {}
            _cid = _saved.get("conversation_id") or getattr(turn, "conversation_id", None)
            if _cid:
                self.chat["platform_conv_id"] = _cid
                if _saved.get("title"):
                    self.chat["title"] = _saved["title"]
                Store.save(self.chat)
                self.changed.emit()
            self._on_done(turn)
        self.worker.done.connect(_plat_done)
        self.worker.failed.connect(self._on_fail)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.finished.connect(self._cleanup)
        self._set_busy(True)
        self._set_status_text("Generating… (platform)")
        self.worker.start()

    def _write_partial(self) -> None:
        try:
            if not self.buf:
                return
            self._partial_path.parent.mkdir(parents=True, exist_ok=True)
            self._partial_path.write_text(
                json.dumps({"chat_id": self.chat["id"], "buf": self.buf,
                            "ts": time.time()}, ensure_ascii=False), "utf-8")
            # persist progress into the chat itself — survives app kill
            if getattr(self, "_live_msg", None) is not None:
                self._live_msg["text"] = self.buf
                Store.save(self.chat)
        except Exception:
            pass

    def _on_token(self, tok: str):
        self.buf += tok
        if not self._flush.isActive():
            self._flush.start()

    def _do_flush(self):
        if self.live:
            if self._gen_ttft is None:
                self._gen_ttft = time.time() - self._gen_t0
            self.live.set_text(self.buf)
            QTimer.singleShot(0, self.scroller.follow)      # eased follow; yields if the user scrolled up

    @slot_guard
    def _on_done(self, turn):
        self._flush.stop()
        err = getattr(turn, "error", None)
        # D5: prefer the cleaned turn.text (meta-leak stripped) over raw buf
        _clean = getattr(turn, "text", "") if not err else ""
        _final_text = (_clean.strip() if _clean.strip() else (self.buf if not err else f"⚠ {err}"))
        # citation integrity gate — strip unresolved markers/placeholders
        _cit = sanitize_citations(_final_text, getattr(self, "live_sources", None))
        _final_text = _cit["text"]
        # D13: a stopped/empty answer is not a message — drop it from history
        msg = {"role": "assistant", "text": _final_text,
               "tokens": getattr(turn, "tokens", 0), "elapsed": getattr(turn, "elapsed", 0.0),
               "sources": self.live_sources, "records": getattr(turn, "records", []) or [], "error": bool(err),
               "tokens_estimated": getattr(turn, "tokens_estimated", True),
               "context_length": getattr(turn, "context_length", 0),
               "max_new_tokens": getattr(turn, "max_new_tokens", 0),
               "prompt_tokens": getattr(turn, "prompt_tokens", 0),
               "finish_reason": getattr(turn, "finish_reason", "stop"),
               "word_count": getattr(turn, "word_count", 0),
               "retrieval_mode": getattr(turn, "retrieval_mode", "off"),
               "record_count": getattr(turn, "record_count", 0)}
        # Follow-ups: up to 2 questions — prefer questions from the retrieval
        # records (most related to this answer), top up from the corpus bank
        # by keyword overlap with the user's prompt when records run short.
        try:
            _qs, _seen = [], set()
            _last_user = next((mm_["text"] for mm_ in reversed(self.chat["messages"])
                               if mm_["role"] == "user"), "")
            _last_cf = _last_user.casefold()

            def _take(q: str) -> bool:
                q = (q or "").strip()
                if not q or q == _last_user or q.casefold() in _seen or len(q) > 160:
                    return False
                _seen.add(q.casefold())
                _qs.append(q)
                return len(_qs) >= 2

            for r in (getattr(turn, "records", None) or []):
                if _take(str(r.get("question") or "")):
                    break
            if len(_qs) < 2 and getattr(self.kb, "questions", None):
                # corpus top-up: rank by shared content words with the prompt
                _words = {w for w in re.findall(r"[a-z0-9]{4,}", _last_cf)}
                _cands = []
                for q in self.kb.questions:
                    q = str(q).strip()
                    if not q or q == _last_user or q.casefold() in _seen or len(q) > 160:
                        continue
                    _score = len(_words & set(re.findall(r"[a-z0-9]{4,}", q.casefold())))
                    if _score:
                        _cands.append((_score, q))
                for _score, q in sorted(_cands, key=lambda t: -t[0])[: 2 - len(_qs)]:
                    _take(q)
            _pfu = getattr(self, "_platform_followups", None)
            msg["followups"] = (_pfu[:4] if _pfu else _qs[:2])
        except Exception:
            msg["followups"] = []
        # D13: stop before first token -> no empty bubble persisted
        if not msg.get("error") and not msg.get("text", "").strip() \
                and msg.get("finish_reason") == "stopped" and not msg.get("tokens"):
            self._final = None
            _lm = getattr(self, "_live_msg", None)
            if _lm is not None and _lm in self.chat["messages"]:
                self.chat["messages"].remove(_lm)
            self._live_msg = None
            Store.save(self.chat)
            self.changed.emit()
            return
        self._partial_timer.stop()
        try: self._partial_path.unlink(missing_ok=True)
        except Exception: pass
        # deterministic word-count gate — model's own count is never trusted
        _req = required_min_words(getattr(self, "_last_question", ""))
        _wc = validate_word_count(_final_text, _req)
        _cont = getattr(self, "_wc_attempts", 0)
        # D-03: continuation now happens inside ONE GenWorker via
        # Engine.stream_continuing — no second worker/UI rebuild here.
        msg["word_count"] = _wc["word_count"]
        msg["word_count_ok"] = _wc["passed"] if _req else None
        if _cit["removed"]:
            msg["citations_removed"] = _cit["removed"][:10]
        # structured turn log — prompt shape + retrieval + stats (no prompt body)
        try:
            log_turn({
                "chat_id": getattr(self.chat, "id", None),
                "prompt_len": len(getattr(self, "_last_prompt", "") or ""),
                "sources": [r.get("record_id") for r in (getattr(self, "live_sources", None) or [])][:20],
                "retrieval_mode": getattr(turn, "retrieval_mode", None),
                "tokens": getattr(turn, "tokens", None),
                "finish_reason": getattr(turn, "finish_reason", None),
                "elapsed": round(getattr(turn, "elapsed", 0.0) or 0.0, 2),
                "word_count": _wc["word_count"],
                "word_count_ok": _wc["passed"] if _req else None,
                "citations_removed": len(_cit["removed"]),
                "error": err,
                "model": getattr(getattr(self.engine, "backend", None), "config", None)
                         and getattr(self.engine.backend.config, "model_id", None),
            })
        except Exception:
            pass
        # citation-integrity gate + turn diagnostics (eval P0/P4)
        _cit = validate_citations(_final_text, len(self.live_sources or []))
        msg["citation_ok"] = _cit["ok"]
        if not _cit["ok"]:
            msg["citation_issues"] = {k: _cit[k] for k in ("out_of_range", "placeholders") if _cit[k]}
        # D-15: diagnostics are opt-in (RAMARCS_DIAG=1) — they log full prompts
        # incl. KB text; also fixes chat_id which read getattr(dict,"id") -> None
        if os.environ.get("RAMARCS_DIAG") == "1":
            try:
                _priv = bool(self.chat.get("private")) if isinstance(self.chat, dict) else False
                if not _priv:
                    log_turn_diagnostics(
                        Path.home() / ".rama" / "diagnostics" / "turns.jsonl",
                        chat_id=(self.chat.get("id") if isinstance(self.chat, dict) else "") or "",
                        question=getattr(self, "_last_question", ""),
                        prompt=getattr(self, "_last_prompt", ""),
                        sources=self.live_sources,
                        word_count=_wc["word_count"], citation=_cit, error=err)
            except Exception:
                pass
        # update the streaming placeholder in place (fallback: append)
        _lm = getattr(self, "_live_msg", None)
        if _lm is not None and _lm in self.chat["messages"]:
            _lm.update(msg); _lm.pop("status", None)
        else:
            self.chat["messages"].append(msg)
        self._live_msg = None
        self._final = msg
        self._maybe_auto_title()
        Store.save(self.chat)
        self.changed.emit()

    def _maybe_auto_title(self) -> None:
        """A5: after the first answer, replace 'New conversation' with a clean
        title derived from the opening question (title_source=auto)."""
        try:
            if self.chat.get("title_source") != "auto":
                return
            if self.chat.get("title") not in ("New conversation", "", None):
                return
            first_user = next((m.get("text", "") for m in self.chat["messages"]
                               if m.get("role") == "user"), "")
            if not first_user.strip():
                return
            t = re.sub(r"\s+", " ", first_user.strip())
            t = t.rstrip("?.!")
            if len(t) > 52:
                t = t[:52].rsplit(" ", 1)[0] + "…"
            self.chat["title"] = t[:1].upper() + t[1:] if t else "New conversation"
        except Exception:
            pass

    @slot_guard
    def _on_fail(self, err: str):
        self._flush.stop()
        try:
            self._partial_timer.stop()
            self._partial_path.unlink(missing_ok=True)
        except Exception:
            pass
        self._final = {"role": "assistant", "text": f"⚠ {err}", "error": True}
        _lm = getattr(self, "_live_msg", None)
        if _lm is not None and _lm in self.chat["messages"]:
            _lm.update(self._final); _lm.pop("status", None)
        else:
            self.chat["messages"].append(self._final)
        self._live_msg = None
        Store.save(self.chat)

    def _finalize_live(self, live: AssistantMsg, msg: dict):
        """Settle the streamed bubble in place (no teardown/rebuild -> no flash or scroll jump)."""
        if msg.get("error"):
            live.set_error(msg["text"])
        else:
            live.set_text(msg["text"])
        live.set_streaming(False)
        live.finish(self._meta(msg))
        live.set_telemetry(self._turn_telemetry(msg))
        live.set_followups(msg.get("followups"))
        for a in self._assistants():
            a.set_last(a is live)

    @slot_guard
    def _cleanup(self):
        _host = getattr(self.engine, "_host", None)
        if _host is not None:
            _host.end_generation()
        live, final = self.live, self._final
        # wait() before dropping the ref — done/failed are emitted inside
        # run(), so the QThread can still be "running" when we get here and
        # ~QThread on a live thread aborts the process (crash 20CCE992)
        _w = self.worker
        if _w is not None:
            try:
                _w.wait(3000)
            except Exception:
                pass
        self.worker, self.live, self._final = None, None, None
        self._set_busy(False)
        self._set_status_text("")
        # A3: fire the next queued message, if any
        if self._queue:
            nxt = self._queue.pop(0)
            self._update_queue_hint()
            QTimer.singleShot(50, lambda: self._send_queued(nxt))
        self.scroller.release()
        self.pill.reveal(False)
        if live is not None and final is not None:
            self._finalize_live(live, final)
        else:
            self.render()       # fallback: rebuild from saved state
        QTimer.singleShot(0, self.relink_tab_order)
        self.status.emit()




from PySide6.QtCore import QRect, QSize
from PySide6.QtWidgets import QLayout


class _FlowLayout(QLayout):
    """Wrapping horizontal layout — chips flow into as many rows as needed,
    every label fully visible (no elision, no horizontal scroll)."""
    def __init__(self, parent=None, margin=0, spacing=6):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(margin, margin, margin, margin)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)

    def addStretch(self, stretch: int = 1):
        # zero-size spacer — flow layout has no right-alignment, kept for API parity
        from PySide6.QtWidgets import QSpacerItem
        self.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum))

    def addSpacing(self, size: int):
        from PySide6.QtWidgets import QSpacerItem
        self.addItem(QSpacerItem(size, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed))

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, row_h = effective.x(), effective.y(), 0
        for it in self._items:
            w = it.sizeHint().width()
            if x + w > effective.right() + 1 and row_h > 0:
                x = effective.x(); y += row_h + self.spacing(); row_h = 0
            if not test_only:
                it.setGeometry(QRect(x, y, w, it.sizeHint().height()))
            x += w + self.spacing()
            row_h = max(row_h, it.sizeHint().height())
        return y + row_h - rect.y() + m.bottom()
