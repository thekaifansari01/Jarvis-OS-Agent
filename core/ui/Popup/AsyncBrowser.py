import html as html_lib
import json
import math
import os
import re
import threading
import time
import base64
import urllib.parse
from collections import OrderedDict
from PyQt5.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PyQt5.QtCore import Qt, QUrl, QTimer, QRectF, QPointF, QByteArray
from PyQt5.QtWidgets import QTextBrowser, QFrame, QSizePolicy, QApplication, QTextEdit
from PyQt5.QtGui import (
    QColor, QImage, QPainter, QPainterPath, QPen, QBrush,
    QTextDocument, QPalette, QDesktopServices, QFont,
    QFontMetrics, QLinearGradient, QRadialGradient,
    QTextBlockFormat, QTextCursor, QTextCharFormat,
    QTextFormat, QTextTable
)
from PyQt5.QtSvg import QSvgRenderer


def _decode_resource_payload(encoded):
    try:
        s = str(encoded or "")
        padded = s + ("=" * (-len(s) % 4))
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except Exception:
        return ""


def _encode_resource_payload(url):
    try:
        raw = str(url or "").encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    except Exception:
        return ""


class AsyncTextBrowser(QTextBrowser):
    CARD_W = 616
    CARD_H = 316
    IMG_W = 616
    IMG_H = 308
    HR_W = 616
    HR_H = 10

    _CODE_TABLE_MARKER = QColor(1, 2, 3)
    _CODE_TABLE_PROP = QTextFormat.UserProperty + 10
    _DEFAULT_TRI = ((0, 240, 255), (0, 102, 255), (168, 85, 247))

    USER_AGENT = (
        b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        b"AppleWebKit/537.36 (KHTML, like Gecko) "
        b"Chrome/124.0.0.0 Safari/537.36"
    )

    def __init__(self, parent_popup):
        super().__init__(parent_popup.inner_island)
        self.parent_popup = parent_popup
        self.network_manager = QNetworkAccessManager(self)
        self.network_manager.finished.connect(self.on_network_reply)
        self.image_cache = OrderedDict()
        self.raw_image_cache = OrderedDict()
        self.failed_urls = {}
        self.pending_requests = set()
        self.active_placeholders = {}
        self.active_replies = {}
        self.code_snippets = []
        self._has_code_cards = False
        self._code_cards_cache = None
        self._word_highlight_span = None
        self._hr_divider_img = None
        self._hr_divider_dpr = 0.0
        self._hr_divider_w = 0
        self._meta_save_lock = threading.Lock()
        self.MAX_CACHE_SIZE = 100
        self.MAX_RAW_CACHE_SIZE = 35
        self.CACHE_TTL = 30

        self.shimmer_phase = 0.0
        self.shimmer_timer = QTimer(self)
        self.shimmer_timer.setInterval(33)
        self.shimmer_timer.timeout.connect(self._tick_shimmer)

        self.scroll_indicator_alpha = 0.0
        self.scroll_fade_timer = QTimer(self)
        self.scroll_fade_timer.setInterval(25)
        self.scroll_fade_timer.timeout.connect(self._tick_scroll_indicator)

        self._revealing_images = {}
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setInterval(16)
        self._reveal_timer.timeout.connect(self._tick_reveal)

        self.verticalScrollBar().valueChanged.connect(self._on_scroll_activity)

        self.cache_dir = "Data/cache"
        if not os.path.exists(self.cache_dir):
            os.makedirs(self.cache_dir, exist_ok=True)
        self.meta_cache_file = os.path.join(self.cache_dir, "meta_cache.json")
        self.meta_cache = {}
        if os.path.exists(self.meta_cache_file):
            try:
                with open(self.meta_cache_file, "r", encoding="utf-8") as f:
                    self.meta_cache = json.load(f)
            except Exception:
                pass

        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self.handle_link_click)

        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("background: transparent; border: none; outline: none;")
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(0.0)

        palette = self.palette()
        palette.setColor(QPalette.Text, QColor(148, 163, 184))
        palette.setColor(QPalette.WindowText, QColor(148, 163, 184))
        palette.setColor(QPalette.Highlight, QColor(56, 189, 248, 86))
        palette.setColor(QPalette.HighlightedText, QColor(255, 255, 255, 255))
        self.setPalette(palette)

    def _get_tri_colors(self):
        tri = getattr(self.parent_popup, "current_tri", None)
        if tri is not None and len(tri) == 3:
            return tuple(
                tuple(max(0, min(255, int(c))) for c in col)
                for col in tri
            )
        return self._DEFAULT_TRI

    def setExtraSelections(self, selections):
        if not selections:
            self._word_highlight_span = None
            super().setExtraSelections([])
            self.viewport().update()
            return

        cleaned = []
        found_span = None
        for sel in selections:
            cur = sel.cursor
            if found_span is None and cur.hasSelection():
                s_pos = cur.selectionStart()
                e_pos = cur.selectionEnd()
                if e_pos > s_pos:
                    found_span = (s_pos, e_pos)
                    new_sel = QTextEdit.ExtraSelection()
                    new_sel.cursor = cur
                    fmt = QTextCharFormat()
                    fmt.setForeground(QColor(255, 255, 255, 255))
                    new_sel.format = fmt
                    cleaned.append(new_sel)
                    continue
            cleaned.append(sel)

        self._word_highlight_span = found_span
        super().setExtraSelections(cleaned)
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._code_cards_cache = None

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.viewport().update()

    def _on_scroll_activity(self):
        self.scroll_indicator_alpha = 1.0
        if not self.scroll_fade_timer.isActive():
            self.scroll_fade_timer.start()
        self.viewport().update()

    def _tick_scroll_indicator(self):
        if self.underMouse():
            target = 0.72
        else:
            target = 0.0
        diff = target - self.scroll_indicator_alpha
        if abs(diff) < 0.03:
            self.scroll_indicator_alpha = target
            if target == 0.0:
                self.scroll_fade_timer.stop()
        else:
            self.scroll_indicator_alpha += diff * 0.14
        self.viewport().update()

    def enterEvent(self, event):
        if self.verticalScrollBar().maximum() > 0:
            self.scroll_indicator_alpha = max(self.scroll_indicator_alpha, 0.72)
            if not self.scroll_fade_timer.isActive():
                self.scroll_fade_timer.start()
            self.viewport().update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.scroll_fade_timer.isActive():
            self.scroll_fade_timer.start()
        super().leaveEvent(event)

    def _iter_tables(self, frame):
        if frame is None:
            return
        for child in frame.childFrames():
            if isinstance(child, QTextTable):
                yield child
            for sub in self._iter_tables(child):
                yield sub

    def normalize_document_layout(self):
        doc = self.document()
        if doc is None:
            return
        doc.setDocumentMargin(0.0)

        marker_rgb = self._CODE_TABLE_MARKER.rgb()
        found_code = False
        root = doc.rootFrame()
        if root is not None:
            for table in self._iter_tables(root):
                tfmt = table.frameFormat()
                bg = tfmt.background()
                if (
                    (bg.style() != Qt.NoBrush and bg.color().rgb() == marker_rgb)
                    or (tfmt.hasProperty(self._CODE_TABLE_PROP) and bool(tfmt.property(self._CODE_TABLE_PROP)))
                ):
                    tfmt.setBackground(QBrush(Qt.NoBrush))
                    tfmt.setBorder(0.0)
                    tfmt.setProperty(self._CODE_TABLE_PROP, True)
                    table.setFrameFormat(tfmt)
                    found_code = True

        self._has_code_cards = found_code
        self._code_cards_cache = None

        block = doc.begin()
        while block.isValid():
            if "\ufffc" in block.text():
                fmt = block.blockFormat()
                fmt.setLineHeight(100.0, QTextBlockFormat.ProportionalHeight)
                fmt.setTopMargin(4.0)
                fmt.setBottomMargin(4.0)
                cursor = QTextCursor(block)
                cursor.setBlockFormat(fmt)
            block = block.next()

        first_block = doc.firstBlock()
        if first_block.isValid():
            fmt = first_block.blockFormat()
            if fmt.topMargin() != 0.0:
                fmt.setTopMargin(0.0)
                cursor = QTextCursor(first_block)
                cursor.setBlockFormat(fmt)

        last_block = doc.lastBlock()
        if last_block.isValid():
            fmt = last_block.blockFormat()
            fmt.setBottomMargin(0.0)
            if last_block.blockNumber() > 0 and last_block.text().strip() == "":
                fmt.setTopMargin(0.0)
                fmt.setLineHeight(1.0, QTextBlockFormat.FixedHeight)
                cursor = QTextCursor(last_block)
                cursor.setBlockFormat(fmt)
                char_fmt = cursor.blockCharFormat()
                char_fmt.setFontPointSize(1.0)
                cursor.setBlockCharFormat(char_fmt)
            else:
                cursor = QTextCursor(last_block)
                cursor.setBlockFormat(fmt)

    def set_media_width(self, media_w: int, hr_w=None):
        mw = max(320, min(656, int(media_w or 616)))
        hw = max(240, min(656, int(hr_w if hr_w is not None else mw)))
        if mw != self.CARD_W:
            self.CARD_W = mw
            self.IMG_W = mw
            self.image_cache.clear()
        if hw != self.HR_W:
            self.HR_W = hw
            self._hr_divider_img = None
            self._hr_divider_w = 0

    def pause_animations(self):
        if self.shimmer_timer.isActive():
            self.shimmer_timer.stop()
        if self._reveal_timer.isActive():
            self._reveal_timer.stop()
        if self.scroll_fade_timer.isActive():
            self.scroll_fade_timer.stop()
        self.active_placeholders.clear()
        self._revealing_images.clear()
        self.scroll_indicator_alpha = 0.0

    def abort_pending_requests(self):
        self.pause_animations()
        self.pending_requests.clear()
        for reply, timer in list(self.active_replies.items()):
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass
            try:
                if reply is not None and reply.isRunning():
                    reply.abort()
            except Exception:
                pass
        self.active_replies.clear()

    def _get_hr_divider_image(self):
        dpr = self._get_dpr()
        if (
            self._hr_divider_img is not None
            and abs(self._hr_divider_dpr - dpr) < 0.01
            and self._hr_divider_w == self.HR_W
        ):
            return self._hr_divider_img

        w, h = self.HR_W, self.HR_H
        img, _ = self._new_canvas(w, h)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        grad = QLinearGradient(0.0, 0.0, float(w), 0.0)
        grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        grad.setColorAt(0.12, QColor(255, 255, 255, 24))
        grad.setColorAt(0.50, QColor(255, 255, 255, 36))
        grad.setColorAt(0.88, QColor(255, 255, 255, 24))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(grad)
        painter.drawRect(QRectF(0.0, h * 0.5 - 0.5, float(w), 1.0))
        painter.end()

        self._hr_divider_img = img
        self._hr_divider_dpr = dpr
        self._hr_divider_w = w
        return img

    def _get_code_card_rects(self):
        if not self._has_code_cards:
            return ()
        if self._code_cards_cache is not None:
            return self._code_cards_cache

        doc = self.document()
        if doc is None:
            self._code_cards_cache = ()
            return self._code_cards_cache
        layout = doc.documentLayout()
        root = doc.rootFrame()
        if layout is None or root is None:
            self._code_cards_cache = ()
            return self._code_cards_cache

        cards = []
        for table in self._iter_tables(root):
            tfmt = table.frameFormat()
            if not (tfmt.hasProperty(self._CODE_TABLE_PROP) and bool(tfmt.property(self._CODE_TABLE_PROP))):
                continue
            r = layout.frameBoundingRect(table)
            if r.width() <= 4.0 or r.height() <= 4.0:
                continue
            divider_y = -1.0
            if table.rows() >= 2:
                h_cell = table.cellAt(0, 0)
                b_cell = table.cellAt(1, 0)
                h_block = h_cell.lastCursorPosition().block()
                b_block = b_cell.firstCursorPosition().block()
                if h_block.isValid() and b_block.isValid():
                    h_bot = layout.blockBoundingRect(h_block).bottom()
                    b_top = layout.blockBoundingRect(b_block).top()
                    if b_top > h_bot:
                        divider_y = (h_bot + b_top) * 0.5
                    else:
                        divider_y = h_bot + 6.0
            cards.append((r.top(), r.bottom(), r.left(), r.right(), divider_y))

        self._code_cards_cache = tuple(cards)
        return self._code_cards_cache

    def _paint_code_cards(self, clip_rect):
        cards = self._get_code_card_rects()
        if not cards:
            return

        vbar = self.verticalScrollBar()
        hbar = self.horizontalScrollBar()
        offset_y = vbar.value() if vbar else 0
        offset_x = hbar.value() if hbar else 0
        clip_top = clip_rect.top() - 8
        clip_bottom = clip_rect.bottom() + 8
        vp_w = float(self.viewport().width())
        c0, c1, c2 = self._get_tri_colors()

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipRect(clip_rect)

        for top_d, bot_d, left_d, right_d, div_d in cards:
            top = top_d - offset_y
            bottom = bot_d - offset_y
            if bottom < clip_top or top > clip_bottom:
                continue
            left = max(0.75, left_d - offset_x)
            right = min(vp_w - 0.75, right_d - offset_x)
            w = max(24.0, right - left)
            h = max(24.0, bottom - top)
            rect = QRectF(left, top, w, h)
            radius = 12.0

            card_clip = QPainterPath()
            card_clip.addRoundedRect(rect, radius, radius)

            painter.save()
            painter.setClipPath(card_clip, Qt.IntersectClip)
            painter.setPen(Qt.NoPen)

            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(11, 13, 20, 238))
            bg_grad.setColorAt(0.45, QColor(8, 10, 16, 244))
            bg_grad.setColorAt(1.0, QColor(6, 8, 13, 248))
            painter.setBrush(bg_grad)
            painter.drawRect(rect)

            if div_d > 0.0:
                div_y = div_d - offset_y
                header_h = max(22.0, min(h * 0.45, div_y - top))

                head_grad = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + header_h))
                head_grad.setColorAt(0.0, QColor(255, 255, 255, 13))
                head_grad.setColorAt(1.0, QColor(255, 255, 255, 5))
                painter.setBrush(head_grad)
                painter.drawRect(QRectF(rect.left(), rect.top(), rect.width(), header_h))

                pill_h = max(8.0, header_h - 14.0)
                pill_rect = QRectF(rect.left() + 7.5, rect.top() + (header_h - pill_h) * 0.5, 2.2, pill_h)
                pill_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
                pill_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 215))
                pill_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 195))
                painter.setBrush(pill_grad)
                painter.drawRoundedRect(pill_rect, 1.1, 1.1)

                div_grad = QLinearGradient(rect.left(), rect.top() + header_h, rect.right(), rect.top() + header_h)
                div_grad.setColorAt(0.0, QColor(255, 255, 255, 24))
                div_grad.setColorAt(1.0, QColor(255, 255, 255, 10))
                painter.setBrush(div_grad)
                painter.drawRect(QRectF(rect.left(), rect.top() + header_h, rect.width(), 1.0))

            glint_grad = QLinearGradient(rect.topLeft(), rect.topRight())
            glint_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            glint_grad.setColorAt(0.20, QColor(c0[0], c0[1], c0[2], 68))
            glint_grad.setColorAt(0.55, QColor(255, 255, 255, 36))
            glint_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(glint_grad)
            painter.drawRect(QRectF(rect.left() + 10.0, rect.top() + 0.5, max(0.0, rect.width() - 20.0), 1.0))

            painter.restore()

            border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 58))
            border_grad.setColorAt(0.35, QColor(255, 255, 255, 28))
            border_grad.setColorAt(1.0, QColor(255, 255, 255, 18))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(border_grad, 1.0))
            painter.drawRoundedRect(rect, radius, radius)

        painter.end()

    def _paint_word_highlight(self, clip_rect):
        span = self._word_highlight_span
        if span is None:
            return
        doc = self.document()
        if doc is None:
            return
        start, end = span
        max_len = doc.characterCount()
        if start < 0 or end <= start or end >= max_len:
            return

        c_start = QTextCursor(doc)
        c_start.setPosition(start)
        c_end = QTextCursor(doc)
        c_end.setPosition(end)

        r1 = self.cursorRect(c_start)
        r2 = self.cursorRect(c_end)
        if abs(r1.top() - r2.top()) > 6 or r2.left() <= r1.left():
            return

        vp = self.viewport()
        vw = float(vp.width())
        vh = float(vp.height())
        px = max(1.0, float(r1.left()) - 4.0)
        py = float(r1.top()) + 0.5
        pw = min(vw - px - 1.0, float(r2.left() - r1.left()) + 8.0)
        ph = max(16.0, float(max(r1.height(), r2.height())) - 1.0)
        if pw <= 4.0 or py + ph < 0.0 or py > vh:
            return

        rect = QRectF(px, py, pw, ph)
        radius = min(6.5, ph * 0.34)
        c0, c1, _ = self._get_tri_colors()

        painter = QPainter(vp)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipRect(clip_rect)

        glow_rect = rect.adjusted(-2.0, -1.5, 2.0, 1.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c0[0], c0[1], c0[2], 24))
        painter.drawRoundedRect(glow_rect, radius + 1.5, radius + 1.5)

        fill_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 66))
        fill_grad.setColorAt(1.0, QColor(c1[0], c1[1], c1[2], 52))
        painter.setBrush(fill_grad)

        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 145))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 58))
        painter.setPen(QPen(border_grad, 0.85))
        painter.drawRoundedRect(rect, radius, radius)
        painter.end()

    def _get_dpr(self):
        screen = QApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen is not None else 1.0
        return max(1.0, float(dpr))

    def _new_canvas(self, w, h):
        dpr = self._get_dpr()
        img = QImage(
            int(round(w * dpr)),
            int(round(h * dpr)),
            QImage.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.transparent)
        return img, dpr

    def _smooth_downscale(self, img, target_w, target_h, mode=Qt.KeepAspectRatioByExpanding):
        tw = int(round(target_w))
        th = int(round(target_h))
        if tw <= 0 or th <= 0:
            return img
        cur = img
        safety = 0
        while (cur.width() > tw * 2 or cur.height() > th * 2) and safety < 8:
            cur = cur.scaled(
                max(tw, cur.width() // 2),
                max(th, cur.height() // 2),
                Qt.IgnoreAspectRatio,
                Qt.SmoothTransformation,
            )
            safety += 1
        return cur.scaled(tw, th, mode, Qt.SmoothTransformation)

    def _store_raw_image(self, key, raw_image):
        if raw_image is None or raw_image.isNull():
            return
        if key in self.raw_image_cache:
            self.raw_image_cache.move_to_end(key)
        self.raw_image_cache[key] = raw_image
        while len(self.raw_image_cache) > self.MAX_RAW_CACHE_SIZE:
            self.raw_image_cache.popitem(last=False)

    def handle_link_click(self, url):
        url_str = url.toString()
        if url_str.startswith("copycode://"):
            try:
                idx = int(url_str[len("copycode://"):])
                if 0 <= idx < len(self.code_snippets):
                    QApplication.clipboard().setText(self.code_snippets[idx])
                    if hasattr(self.parent_popup, "copy_btn"):
                        self.parent_popup.copy_btn.show_copied()
            except Exception:
                pass
            return

        if url_str.startswith("imgpreview:"):
            encoded = url_str[len("imgpreview:"):]
            target_url = _decode_resource_payload(encoded)
            raw_img = (
                self.raw_image_cache.get(target_url)
                or self.raw_image_cache.get("img:" + _encode_resource_payload(target_url))
            )
            if raw_img is not None and not raw_img.isNull() and hasattr(self.parent_popup, "open_image_preview"):
                self.parent_popup.open_image_preview(raw_img, target_url)
                return
            if target_url:
                QDesktopServices.openUrl(QUrl(target_url))
            return
        QDesktopServices.openUrl(url)

    def _register_placeholder(self, url, text, w, h, is_card, animated=True):
        if animated:
            self.active_placeholders[url] = (text, w, h, is_card)
            if not self.shimmer_timer.isActive():
                self.shimmer_timer.start()
        else:
            self.active_placeholders.pop(url, None)
        return self._create_placeholder(text, w=w, h=h, is_card=is_card, phase=self.shimmer_phase if animated else -1.0)

    def _tick_shimmer(self):
        if not self.active_placeholders or self.document() is None:
            self.shimmer_timer.stop()
            return
        self.shimmer_phase = (self.shimmer_phase + 0.042) % 1.0
        doc = self.document()
        for url, (text, w, h, is_card) in list(self.active_placeholders.items()):
            img = self._create_placeholder(text, w=w, h=h, is_card=is_card, phase=self.shimmer_phase)
            doc.addResource(QTextDocument.ImageResource, QUrl(url), img)
        self.viewport().update()

    def clear_Completed_Stream_Placeholders(self):
        for k in ("loading://image", "loading://preview"):
            self.active_placeholders.pop(k, None)
        if not self.active_placeholders and self.shimmer_timer.isActive():
            self.shimmer_timer.stop()

    def _create_placeholder(self, text, w=656, h=308, is_card=False, phase=-1.0):
        img, _ = self._new_canvas(w, h)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing, True)

        c0, _, c2 = self._get_tri_colors()
        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)

        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QColor(15, 18, 28, 240))
        grad.setColorAt(0.55, QColor(11, 13, 20, 246))
        grad.setColorAt(1.0, QColor(8, 10, 16, 250))
        painter.fillPath(path, grad)

        painter.save()
        painter.setClipPath(path)

        if is_card:
            hero_h = 222.0
            shimmer_rect = QRectF(1.0, 1.0, w - 2.0, hero_h)
            painter.fillRect(shimmer_rect, QColor(255, 255, 255, 6))
            painter.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
            painter.drawLine(QPointF(1.0, hero_h), QPointF(w - 1.0, hero_h))

            bar1 = QPainterPath()
            bar1.addRoundedRect(QRectF(18.0, hero_h + 18.0, w * 0.48, 12.0), 6.0, 6.0)
            painter.fillPath(bar1, QColor(255, 255, 255, 22))

            bar2 = QPainterPath()
            bar2.addRoundedRect(QRectF(18.0, hero_h + 40.0, w * 0.74, 9.5), 4.8, 4.8)
            painter.fillPath(bar2, QColor(255, 255, 255, 13))

            bar3 = QPainterPath()
            bar3.addRoundedRect(QRectF(18.0, hero_h + 62.0, w * 0.24, 8.5), 4.2, 4.2)
            painter.fillPath(bar3, QColor(c0[0], c0[1], c0[2], 46))

            text_rect = QRectF(0.0, 0.0, float(w), hero_h)
        else:
            text_rect = QRectF(0.0, 0.0, float(w), float(h))

        if phase >= 0.0:
            sweep_span = w * 0.62
            cx = -sweep_span + (w + sweep_span * 2.0) * phase
            shimmer_grad = QLinearGradient(
                QPointF(cx - sweep_span * 0.5, 0.0),
                QPointF(cx + sweep_span * 0.5, h * 0.35),
            )
            shimmer_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            shimmer_grad.setColorAt(0.40, QColor(c0[0], c0[1], c0[2], 18))
            shimmer_grad.setColorAt(0.50, QColor(255, 255, 255, 28))
            shimmer_grad.setColorAt(0.60, QColor(c2[0], c2[1], c2[2], 16))
            shimmer_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(rect, shimmer_grad)

        glint_grad = QLinearGradient(rect.topLeft(), rect.topRight())
        glint_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        glint_grad.setColorAt(0.22, QColor(c0[0], c0[1], c0[2], 62))
        glint_grad.setColorAt(0.50, QColor(255, 255, 255, 36))
        glint_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(rect.left() + 12.0, rect.top() + 0.5, rect.width() - 24.0, 1.0), glint_grad)

        painter.restore()

        painter.setPen(QColor(203, 213, 225, 205))
        font = QFont(getattr(self.parent_popup, "eng_font", "Segoe UI"), 9, QFont.DemiBold)
        painter.setFont(font)
        painter.drawText(text_rect, Qt.AlignCenter, text)

        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 54))
        border_grad.setColorAt(0.45, QColor(255, 255, 255, 26))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 18))
        painter.strokePath(path, QPen(border_grad, 1.0))
        painter.end()
        return img

    def save_meta_cache(self):
        snapshot = dict(self.meta_cache)
        path = self.meta_cache_file
        lock = self._meta_save_lock

        def _write():
            tmp = f"{path}.{os.getpid()}.tmp"
            with lock:
                try:
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(snapshot, f)
                    os.replace(tmp, path)
                except Exception:
                    try:
                        if os.path.exists(tmp):
                            os.remove(tmp)
                    except Exception:
                        pass

        threading.Thread(target=_write, daemon=True, name="MetaCacheSave").start()

    def _build_request(self, target_url, accept_images=False):
        req = QNetworkRequest(QUrl(target_url))
        req.setRawHeader(b"User-Agent", self.USER_AGENT)
        if accept_images:
            req.setRawHeader(
                b"Accept",
                b"image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            )
        else:
            req.setRawHeader(
                b"Accept",
                b"text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            )
        if hasattr(QNetworkRequest, "FollowRedirectsAttribute"):
            req.setAttribute(QNetworkRequest.FollowRedirectsAttribute, True)
        if hasattr(QNetworkRequest, "RedirectPolicyAttribute") and hasattr(
            QNetworkRequest, "NoLessSafeRedirectPolicy"
        ):
            req.setAttribute(
                QNetworkRequest.RedirectPolicyAttribute,
                QNetworkRequest.NoLessSafeRedirectPolicy,
            )
        return req

    def _send_get(self, req, timeout_ms=12000, **props):
        reply = self.network_manager.get(req)
        for k, v in props.items():
            reply.setProperty(k, v)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda r=reply: self._abort_stalled_reply(r))
        timer.start(timeout_ms)
        self.active_replies[reply] = timer
        return reply

    def _abort_stalled_reply(self, reply):
        self.active_replies.pop(reply, None)
        try:
            if reply is not None and reply.isRunning():
                reply.abort()
        except Exception:
            pass

    def _is_transient_error(self, reply):
        try:
            err = reply.error()
            candidates = []
            for name in ("TimeoutError", "TemporaryNetworkFailureError", "ConnectionRefusedError"):
                if hasattr(QNetworkReply, name):
                    candidates.append(getattr(QNetworkReply, name))
            return err in candidates
        except Exception:
            return False

    def _retry_image(self, url, original_url, meta_data, is_preview, retry_count):
        if not url:
            return
        req = self._build_request(url, accept_images=True)
        self._send_get(
            req,
            is_preview_img=is_preview,
            original_url=original_url,
            actual_url=url,
            meta_data=meta_data,
            retry_count=retry_count,
        )

    def _decode_image_bytes(self, raw_bytes):
        if not raw_bytes:
            return QImage()
        img = QImage.fromData(raw_bytes)
        if not img.isNull():
            return img
        try:
            renderer = QSvgRenderer(QByteArray(raw_bytes))
            if not renderer.isValid():
                return QImage()
            size = renderer.defaultSize()
            dw = max(1, size.width())
            dh = max(1, size.height())
            aspect = dw / float(dh)
            if self.IMG_W / float(self.IMG_H) > aspect:
                target_h = self.IMG_H
                target_w = max(self.IMG_W, int(target_h * aspect))
            else:
                target_w = self.IMG_W
                target_h = max(self.IMG_H, int(target_w / aspect))
            svg_img = QImage(target_w, target_h, QImage.Format_ARGB32_Premultiplied)
            svg_img.fill(Qt.transparent)
            p = QPainter(svg_img)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            renderer.render(p, QRectF(0, 0, target_w, target_h))
            p.end()
            return svg_img
        except Exception:
            return QImage()

    def _load_local_image(self, local_path):
        img = QImage(local_path)
        if not img.isNull():
            return img
        if os.path.exists(local_path):
            try:
                with open(local_path, "rb") as f:
                    return self._decode_image_bytes(f.read())
            except Exception:
                pass
        return QImage()

    def _create_reveal_frame(self, img, progress):
        dpr = img.devicePixelRatio()
        if dpr <= 0:
            dpr = 1.0
        logical_w = img.width() / dpr
        logical_h = img.height() / dpr

        p = max(0.0, min(1.0, progress))
        eased = p * p * (3.0 - 2.0 * p)

        canvas = QImage(img.width(), img.height(), QImage.Format_ARGB32_Premultiplied)
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.transparent)

        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        scale = 0.94 + 0.06 * eased
        slide_y = (1.0 - eased) * 6.0
        opacity = 0.55 + 0.45 * eased

        ccx = logical_w * 0.5
        ccy = logical_h * 0.5
        painter.translate(ccx, ccy + slide_y)
        painter.scale(scale, scale)
        painter.translate(-ccx, -ccy)

        painter.setOpacity(opacity)
        painter.drawImage(0, 0, img)

        painter.end()
        return canvas

    def _tick_reveal(self):
        if not self._revealing_images:
            self._reveal_timer.stop()
            return

        doc = self.document()
        if doc is None:
            self._revealing_images.clear()
            self._reveal_timer.stop()
            return

        for url in list(self._revealing_images.keys()):
            data = self._revealing_images[url]
            data["progress"] = min(1.0, data["progress"] + 0.06)
            p = data["progress"]
            final_img = data["final"]

            if p >= 1.0:
                if len(self.image_cache) >= self.MAX_CACHE_SIZE:
                    self.image_cache.popitem(last=False)
                self.image_cache[url] = final_img
                doc.addResource(QTextDocument.ImageResource, QUrl(url), final_img)
                del self._revealing_images[url]
            else:
                revealed = self._create_reveal_frame(final_img, p)
                doc.addResource(QTextDocument.ImageResource, QUrl(url), revealed)

        self.viewport().update()

        if not self._revealing_images:
            self._reveal_timer.stop()
            self._trigger_debounced_reflow()

    def loadResource(self, type, name):
        if type == QTextDocument.ImageResource:
            url = name.toString()
            current_time = time.time()

            if url == "divider://hr":
                return self._get_hr_divider_image()
            if url == "loading://image":
                return self._register_placeholder(url, "Loading Image...", self.IMG_W, self.IMG_H, False, True)
            if url == "loading://preview":
                return self._register_placeholder(url, "Loading Preview...", self.CARD_W, self.CARD_H, True, True)

            if url in self._revealing_images:
                data = self._revealing_images[url]
                return self._create_reveal_frame(data["final"], data["progress"])

            if url in self.image_cache:
                self.image_cache.move_to_end(url)
                return self.image_cache[url]

            is_preview_scheme = url.startswith("preview:")
            is_img_scheme = url.startswith("img:")

            if url in self.failed_urls:
                if current_time - self.failed_urls[url] < self.CACHE_TTL:
                    if is_preview_scheme:
                        actual_url = _decode_resource_payload(url[8:])
                        meta = {
                            "title": actual_url,
                            "description": "Click to open link in browser",
                            "domain": urllib.parse.urlparse(actual_url).netloc or "Web Link",
                        }
                        return self._draw_card(None, url, meta)
                    return self._register_placeholder(url, "Image Unavailable", self.IMG_W, self.IMG_H, False, False)
                else:
                    del self.failed_urls[url]

            if url in self.pending_requests:
                if is_preview_scheme:
                    return self._register_placeholder(url, "Loading Link Preview...", self.CARD_W, self.CARD_H, True, True)
                return self._register_placeholder(url, "Loading Media...", self.IMG_W, self.IMG_H, False, True)

            if is_preview_scheme:
                actual_url = _decode_resource_payload(url[8:])
                if not actual_url:
                    self.failed_urls[url] = current_time
                    return self._register_placeholder(url, "Invalid Preview", self.CARD_W, self.CARD_H, True, False)

                if actual_url in self.meta_cache:
                    meta = self.meta_cache[actual_url]
                    img_url = meta.get("img_url")
                    if img_url:
                        self.pending_requests.add(url)
                        self._request_image(img_url, url, meta)
                        return self._register_placeholder(url, "Loading Link Preview...", self.CARD_W, self.CARD_H, True, True)
                    else:
                        styled = self._draw_card(None, url, meta)
                        if len(self.image_cache) >= self.MAX_CACHE_SIZE:
                            self.image_cache.popitem(last=False)
                        self.image_cache[url] = styled
                        return styled

                self.pending_requests.add(url)
                api_url = (
                    f"https://api.microlink.io?url={urllib.parse.quote(actual_url, safe='')}"
                    f"&screenshot=true&meta=true&colorScheme=dark"
                )
                req = self._build_request(api_url, accept_images=False)
                self._send_get(
                    req,
                    is_microlink=True,
                    original_url=url,
                    actual_url=actual_url,
                )
                return self._register_placeholder(url, "Loading Link Preview...", self.CARD_W, self.CARD_H, True, True)

            if is_img_scheme:
                actual_media_url = _decode_resource_payload(url[4:])
                if not actual_media_url:
                    self.failed_urls[url] = current_time
                    return self._register_placeholder(url, "Invalid Image", self.IMG_W, self.IMG_H, False, False)

                if actual_media_url.startswith("file://"):
                    local_path = QUrl(actual_media_url).toLocalFile()
                    raw_image = self._load_local_image(local_path)
                    if not raw_image.isNull():
                        self._store_raw_image(actual_media_url, raw_image)
                        self._store_raw_image(url, raw_image)
                        styled_img = self._style_simple_image(raw_image, actual_media_url)
                        self.active_placeholders.pop(url, None)
                        self.pending_requests.discard(url)
                        self._revealing_images[url] = {"final": styled_img, "progress": 0.08}
                        if not self._reveal_timer.isActive():
                            QTimer.singleShot(0, self._reveal_timer.start)
                        return self._create_reveal_frame(styled_img, 0.08)
                    else:
                        self.failed_urls[url] = current_time
                        return self._register_placeholder(url, "Local Image Not Found", self.IMG_W, self.IMG_H, False, False)

                if actual_media_url.startswith(("http://", "https://")):
                    self.pending_requests.add(url)
                    req = self._build_request(actual_media_url, accept_images=True)
                    self._send_get(
                        req,
                        is_direct_image=True,
                        original_url=url,
                        actual_url=actual_media_url,
                    )
                    return self._register_placeholder(url, "Loading Media...", self.IMG_W, self.IMG_H, False, True)

                self.failed_urls[url] = current_time
                return self._register_placeholder(url, "Image Unavailable", self.IMG_W, self.IMG_H, False, False)

        return super().loadResource(type, name)

    def _request_image(self, img_url, original_url, meta_data=None):
        req = self._build_request(img_url, accept_images=True)
        self._send_get(
            req,
            is_preview_img=True,
            original_url=original_url,
            actual_url=img_url,
            meta_data=meta_data,
        )

    def _cache_and_update(self, url, img, animate=True):
        self.active_placeholders.pop(url, None)
        self.pending_requests.discard(url)
        if not self.active_placeholders and self.shimmer_timer.isActive():
            self.shimmer_timer.stop()

        if url in self.image_cache:
            self.image_cache.move_to_end(url)
            doc = self.document()
            if doc is not None:
                doc.addResource(QTextDocument.ImageResource, QUrl(url), img)
            self.viewport().update()
            self._trigger_debounced_reflow()
            return img

        if not animate:
            if len(self.image_cache) >= self.MAX_CACHE_SIZE:
                self.image_cache.popitem(last=False)
            self.image_cache[url] = img
            doc = self.document()
            if doc is not None:
                doc.addResource(QTextDocument.ImageResource, QUrl(url), img)
            self.viewport().update()
            self._trigger_debounced_reflow()
            return img

        self._revealing_images[url] = {"final": img, "progress": 0.08}
        if not self._reveal_timer.isActive():
            self._reveal_timer.start()

        initial = self._create_reveal_frame(img, 0.08)
        doc = self.document()
        if doc is not None:
            doc.addResource(QTextDocument.ImageResource, QUrl(url), initial)
        self.viewport().update()
        self._trigger_debounced_reflow()
        return initial

    def _create_smooth_blurred_backdrop(self, raw_image, target_w, target_h):
        s1 = raw_image.scaled(128, 72, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        s2 = s1.scaled(36, 20, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        s3 = s2.scaled(96, 54, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        s4 = s3.scaled(28, 16, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return s4.scaled(target_w, target_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def _style_simple_image(self, raw_image, url):
        w, h = self.IMG_W, self.IMG_H
        styled_img, dpr = self._new_canvas(w, h)
        c0, c1, _ = self._get_tri_colors()

        painter = QPainter(styled_img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        painter.fillPath(path, QColor(10, 12, 18))
        painter.setClipPath(path)

        orig_w = max(1, raw_image.width())
        orig_h = max(1, raw_image.height())
        img_ratio = orig_w / float(orig_h)
        is_yt = "img.youtube.com" in url

        if is_yt or (1.52 <= img_ratio <= 2.35 and orig_w >= 320):
            scaled_fill = self._smooth_downscale(
                raw_image,
                w * dpr,
                h * dpr,
                Qt.KeepAspectRatioByExpanding,
            )
            sw = scaled_fill.width() / dpr
            sh = scaled_fill.height() / dpr
            dx = (w - sw) * 0.5
            dy = (h - sh) * 0.5
            painter.drawImage(QRectF(dx, dy, sw, sh), scaled_fill)
        else:
            blurred_bg = self._create_smooth_blurred_backdrop(
                raw_image,
                int(round(w * dpr)),
                int(round(h * dpr)),
            )
            painter.drawImage(QRectF(0.0, 0.0, float(w), float(h)), blurred_bg)
            painter.fillRect(QRectF(0.0, 0.0, float(w), float(h)), QColor(9, 11, 17, 182))

            avail_w = w - 28.0
            avail_h = h - 24.0
            scaled_fit = self._smooth_downscale(
                raw_image,
                avail_w * dpr,
                avail_h * dpr,
                Qt.KeepAspectRatio,
            )
            fw = scaled_fit.width() / dpr
            fh = scaled_fit.height() / dpr
            fx = (w - fw) * 0.5
            fy = (h - fh) * 0.5

            shadow_rect = QRectF(fx - 2.0, fy + 2.0, fw + 4.0, fh + 4.0)
            shadow_path = QPainterPath()
            shadow_path.addRoundedRect(shadow_rect, 10.0, 10.0)
            painter.fillPath(shadow_path, QColor(0, 0, 0, 105))

            inner_rect = QRectF(fx, fy, fw, fh)
            inner_path = QPainterPath()
            inner_path.addRoundedRect(inner_rect, 9.0, 9.0)
            painter.save()
            painter.setClipPath(inner_path, Qt.IntersectClip)
            painter.drawImage(inner_rect, scaled_fit)
            painter.restore()
            painter.setPen(QPen(QColor(255, 255, 255, 38), 1.0))
            painter.drawRoundedRect(inner_rect, 9.0, 9.0)

        if is_yt:
            footer_grad = QLinearGradient(0.0, h - 56.0, 0.0, float(h))
            footer_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
            footer_grad.setColorAt(1.0, QColor(8, 10, 15, 200))
            painter.fillRect(QRectF(0.0, h - 56.0, float(w), 56.0), footer_grad)

            pill_w, pill_h = 64.0, 44.0
            pill_x, pill_y = (w - pill_w) * 0.5, (h - pill_h) * 0.5
            path_pill = QPainterPath()
            path_pill.addRoundedRect(pill_x, pill_y, pill_w, pill_h, 13.0, 13.0)
            yt_grad = QLinearGradient(pill_x, pill_y, pill_x, pill_y + pill_h)
            yt_grad.setColorAt(0.0, QColor(255, 38, 56, 242))
            yt_grad.setColorAt(1.0, QColor(215, 14, 34, 242))
            painter.fillPath(path_pill, yt_grad)
            painter.setPen(QPen(QColor(255, 255, 255, 68), 1.0))
            painter.drawPath(path_pill)

            triangle = QPainterPath()
            tx, ty = pill_x + 26.0, pill_y + 13.5
            triangle.moveTo(tx, ty)
            triangle.lineTo(tx + 15.5, ty + 8.5)
            triangle.lineTo(tx, ty + 17.0)
            triangle.closeSubpath()
            painter.fillPath(triangle, QColor(255, 255, 255))
        else:
            footer_grad = QLinearGradient(0.0, h - 54.0, 0.0, float(h))
            footer_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
            footer_grad.setColorAt(1.0, QColor(8, 10, 15, 205))
            painter.fillRect(QRectF(0.0, h - 54.0, float(w), 54.0), footer_grad)

            eng_font = getattr(self.parent_popup, "eng_font", "Segoe UI")
            domain = urllib.parse.urlparse(url).netloc if url.startswith("http") else "Local Media"
            info_label = f"{domain}  •  {orig_w}×{orig_h}" if domain else f"{orig_w}×{orig_h}"

            badge_font = QFont(eng_font, 8, QFont.DemiBold)
            painter.setFont(badge_font)
            fm_info = QFontMetrics(badge_font)
            info_w = min(w - 134.0, float(fm_info.horizontalAdvance(info_label) + 18))

            info_rect = QRectF(12.0, h - 33.0, info_w, 23.0)
            info_path = QPainterPath()
            info_path.addRoundedRect(info_rect, 8.0, 8.0)
            painter.fillPath(info_path, QColor(12, 14, 21, 198))
            painter.setPen(QPen(QColor(255, 255, 255, 34), 0.9))
            painter.drawPath(info_path)

            painter.setPen(QColor(232, 238, 248, 236))
            painter.drawText(info_rect.adjusted(9.0, 0.0, -6.0, 0.0), Qt.AlignLeft | Qt.AlignVCenter, info_label)

            zoom_rect = QRectF(w - 88.0, h - 33.0, 76.0, 23.0)
            zoom_path = QPainterPath()
            zoom_path.addRoundedRect(zoom_rect, 8.0, 8.0)
            zoom_grad = QLinearGradient(zoom_rect.topLeft(), zoom_rect.bottomRight())
            zoom_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 64))
            zoom_grad.setColorAt(1.0, QColor(c1[0], c1[1], c1[2], 54))
            painter.fillPath(zoom_path, zoom_grad)
            painter.setPen(QPen(QColor(255, 255, 255, 62), 0.9))
            painter.drawPath(zoom_path)

            painter.setPen(QColor(248, 250, 252, 248))
            painter.drawText(zoom_rect, Qt.AlignCenter, "Expand ⤢")

        glint_grad = QLinearGradient(rect.topLeft(), rect.topRight())
        glint_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        glint_grad.setColorAt(0.24, QColor(c0[0], c0[1], c0[2], 68))
        glint_grad.setColorAt(0.55, QColor(255, 255, 255, 48))
        glint_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(rect.left() + 14.0, rect.top() + 0.5, rect.width() - 28.0, 1.0), glint_grad)

        painter.setClipping(False)
        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 56))
        border_grad.setColorAt(0.45, QColor(255, 255, 255, 32))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 20))
        painter.strokePath(path, QPen(border_grad, 1.05))
        painter.end()
        return styled_img

    def _draw_card(self, raw_image, url, meta):
        w, h = self.CARD_W, self.CARD_H
        img_h = 222
        meta = meta or {}
        styled_img, dpr = self._new_canvas(w, h)
        c0, _, c2 = self._get_tri_colors()

        painter = QPainter(styled_img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        card_bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        card_bg.setColorAt(0.0, QColor(15, 17, 25, 246))
        card_bg.setColorAt(1.0, QColor(10, 12, 18, 252))
        painter.fillPath(path, card_bg)
        painter.setClipPath(path)

        if raw_image is None or raw_image.isNull():
            hero_grad = QLinearGradient(0.0, 0.0, float(w), float(img_h))
            hero_grad.setColorAt(0.0, QColor(17, 21, 33))
            hero_grad.setColorAt(0.55, QColor(13, 16, 26))
            hero_grad.setColorAt(1.0, QColor(16, 15, 28))
            painter.fillRect(QRectF(0.0, 0.0, float(w), float(img_h)), hero_grad)

            hero_glow = QRadialGradient(QPointF(w * 0.25, img_h * 0.35), w * 0.42)
            hero_glow.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 24))
            hero_glow.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.fillRect(QRectF(0.0, 0.0, float(w), float(img_h)), hero_glow)

            domain_label = str(meta.get("domain") or "WEB").upper()
            eng_font = getattr(self.parent_popup, "eng_font", "Segoe UI")
            watermark_font = QFont(eng_font, 15, QFont.Bold)
            painter.setFont(watermark_font)
            painter.setPen(QColor(148, 197, 255, 96))
            painter.drawText(QRectF(0.0, 0.0, float(w), float(img_h)), Qt.AlignCenter, domain_label)
        else:
            scaled_hero = self._smooth_downscale(
                raw_image,
                w * dpr,
                img_h * dpr,
                Qt.KeepAspectRatioByExpanding,
            )
            sw = scaled_hero.width() / dpr
            sh = scaled_hero.height() / dpr
            img_x = (w - sw) * 0.5
            img_y = (img_h - sh) * 0.5
            painter.save()
            painter.setClipRect(QRectF(0.0, 0.0, float(w), float(img_h)), Qt.IntersectClip)
            painter.drawImage(QRectF(img_x, img_y, sw, sh), scaled_hero)
            hero_fade = QLinearGradient(0.0, img_h - 52.0, 0.0, float(img_h))
            hero_fade.setColorAt(0.0, QColor(12, 14, 21, 0))
            hero_fade.setColorAt(1.0, QColor(12, 14, 21, 195))
            painter.fillRect(QRectF(0.0, img_h - 52.0, float(w), 52.0), hero_fade)
            painter.restore()

        glint_grad = QLinearGradient(rect.topLeft(), rect.topRight())
        glint_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        glint_grad.setColorAt(0.24, QColor(c0[0], c0[1], c0[2], 68))
        glint_grad.setColorAt(0.55, QColor(255, 255, 255, 45))
        glint_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(rect.left() + 14.0, rect.top() + 0.5, rect.width() - 28.0, 1.0), glint_grad)

        painter.setClipping(False)

        title = html_lib.unescape(str(meta.get("title") or "Web Link")).strip()
        desc = html_lib.unescape(str(meta.get("description") or "")).strip()
        domain = html_lib.unescape(str(meta.get("domain") or "")).strip()

        eng_font = getattr(self.parent_popup, "eng_font", "Segoe UI")

        painter.setPen(QColor(248, 250, 252, 248))
        title_font = QFont(eng_font, 10, QFont.Bold)
        painter.setFont(title_font)
        fm_title = QFontMetrics(title_font)
        elided_title = fm_title.elidedText(title, Qt.ElideRight, w - 36)
        painter.drawText(18, img_h + 26, elided_title)

        painter.setPen(QColor(172, 182, 204, 224))
        desc_font = QFont(eng_font, 9, QFont.Normal)
        painter.setFont(desc_font)
        fm_desc = QFontMetrics(desc_font)
        elided_desc = fm_desc.elidedText(desc, Qt.ElideRight, w - 36)
        painter.drawText(18, img_h + 50, elided_desc)

        if domain:
            painter.setPen(QColor(125, 211, 252, 240))
            dom_font = QFont(eng_font, 8, QFont.DemiBold)
            painter.setFont(dom_font)
            painter.drawText(18, img_h + 74, f"{domain} ↗")

        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 58))
        border_grad.setColorAt(0.42, QColor(255, 255, 255, 30))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 18))
        painter.strokePath(path, QPen(border_grad, 1.05))

        div_grad = QLinearGradient(1.5, float(img_h), float(w - 1.5), float(img_h))
        div_grad.setColorAt(0.0, QColor(255, 255, 255, 26))
        div_grad.setColorAt(1.0, QColor(255, 255, 255, 10))
        painter.setPen(QPen(div_grad, 1.0))
        painter.drawLine(QPointF(1.5, float(img_h)), QPointF(float(w - 1.5), float(img_h)))

        painter.end()
        return styled_img

    def _draw_thinking_indicator(self, painter):
        phase = getattr(self.parent_popup, "glow_phase", 0.0)
        tri = self._get_tri_colors()
        vp = self.viewport()
        cx = vp.width() * 0.5
        cy = vp.height() * 0.5

        for i in range(3):
            col = tri[i]
            offset = phase * 1.65 + i * 0.78
            alpha_f = (math.sin(offset) + 1.0) * 0.5
            dot_x = cx - 24.0 + i * 24.0
            center = QPointF(dot_x, cy)

            glow_r = 8.5 + alpha_f * 4.0
            halo = QRadialGradient(center, glow_r)
            halo.setColorAt(0.0, QColor(col[0], col[1], col[2], int(42 + 78 * alpha_f)))
            halo.setColorAt(1.0, QColor(col[0], col[1], col[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(center, glow_r, glow_r)

            radius = 3.4 + alpha_f * 1.4
            painter.setBrush(QColor(col[0], col[1], col[2], int(105 + 135 * alpha_f)))
            painter.drawEllipse(center, radius, radius)

    def paintEvent(self, event):
        clip_rect = event.rect()
        if self._has_code_cards:
            self._paint_code_cards(clip_rect)
        if self._word_highlight_span is not None:
            self._paint_word_highlight(clip_rect)

        super().paintEvent(event)

        if self.parent_popup is not None:
            status = getattr(self.parent_popup, "status", "")
            if status == "typing" and not self.toPlainText().strip():
                painter = QPainter(self.viewport())
                painter.setRenderHint(QPainter.Antialiasing, True)
                self._draw_thinking_indicator(painter)
                painter.end()

        scrollbar = self.verticalScrollBar()
        max_v = scrollbar.maximum()
        if max_v <= 0:
            return

        cur_v = scrollbar.value()
        vp = self.viewport()
        vw = float(vp.width())
        vh = float(vp.height())
        c0, _, c2 = self._get_tri_colors()

        painter = QPainter(vp)
        painter.setRenderHint(QPainter.Antialiasing, True)

        if cur_v > 4:
            top_h = min(16.0, vh * 0.14)
            top_grad = QLinearGradient(0.0, 0.0, 0.0, top_h)
            top_grad.setColorAt(0.0, QColor(12, 14, 21, 200))
            top_grad.setColorAt(0.45, QColor(12, 14, 21, 105))
            top_grad.setColorAt(0.80, QColor(12, 14, 21, 28))
            top_grad.setColorAt(1.0, QColor(12, 14, 21, 0))
            painter.fillRect(QRectF(0.0, 0.0, vw, top_h), top_grad)

        if cur_v < max_v - 4:
            bot_h = min(16.0, vh * 0.14)
            bot_grad = QLinearGradient(0.0, vh - bot_h, 0.0, vh)
            bot_grad.setColorAt(0.0, QColor(10, 12, 18, 0))
            bot_grad.setColorAt(0.25, QColor(10, 12, 18, 30))
            bot_grad.setColorAt(0.65, QColor(10, 12, 18, 115))
            bot_grad.setColorAt(1.0, QColor(10, 12, 18, 205))
            painter.fillRect(QRectF(0.0, vh - bot_h, vw, bot_h), bot_grad)

        if self.scroll_indicator_alpha > 0.01:
            page_step = max(1.0, float(scrollbar.pageStep()))
            total_doc_h = max(1.0, float(max_v + page_step))
            track_margin = 4.0
            track_h = max(24.0, vh - track_margin * 2.0)
            thumb_h = max(28.0, min(track_h, (page_step / total_doc_h) * track_h))
            scroll_ratio = float(cur_v) / float(max_v)
            thumb_y = track_margin + scroll_ratio * (track_h - thumb_h)

            thumb_rect = QRectF(vw - 4.0, thumb_y, 2.8, thumb_h)
            a_scale = self.scroll_indicator_alpha

            thumb_path = QPainterPath()
            thumb_path.addRoundedRect(thumb_rect, 1.4, 1.4)
            thumb_grad = QLinearGradient(thumb_rect.topLeft(), thumb_rect.bottomLeft())
            thumb_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(155 * a_scale)))
            thumb_grad.setColorAt(0.5, QColor(203, 213, 225, int(135 * a_scale)))
            thumb_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(145 * a_scale)))
            painter.fillPath(thumb_path, thumb_grad)

        painter.end()

    def _trigger_debounced_reflow(self):
        def _safe_reflow():
            if self.parent_popup is not None and self.parent_popup.isVisible():
                self.parent_popup.update_layout_height()
        QTimer.singleShot(10, _safe_reflow)

    def on_network_reply(self, reply):
        timer = self.active_replies.pop(reply, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

        url = reply.request().url().toString()
        is_microlink = bool(reply.property("is_microlink"))
        is_fallback = bool(reply.property("is_fallback"))
        is_preview_img = bool(reply.property("is_preview_img"))
        original_url = str(reply.property("original_url") or "")
        actual_url = str(reply.property("actual_url") or "")
        meta_data = reply.property("meta_data")
        current_time = time.time()

        target_cleanup_url = original_url if original_url else url

        if self.document() is None:
            self.pending_requests.discard(target_cleanup_url)
            self.active_placeholders.pop(target_cleanup_url, None)
            reply.deleteLater()
            return

        content_length = reply.header(QNetworkRequest.ContentLengthHeader)
        if content_length and int(content_length) > 12 * 1024 * 1024:
            self.pending_requests.discard(target_cleanup_url)
            self.failed_urls[target_cleanup_url] = current_time
            is_card = target_cleanup_url.startswith("preview:")
            ph = self._create_placeholder(
                "Media File Too Large",
                w=self.CARD_W if is_card else self.IMG_W,
                h=self.CARD_H if is_card else self.IMG_H,
                is_card=is_card,
                phase=-1.0,
            )
            self._cache_and_update(target_cleanup_url, ph, animate=False)
            reply.deleteLater()
            return

        if reply.error() != QNetworkReply.NoError:
            retry_count = int(reply.property("retry_count") or 0)
            if (
                not is_microlink
                and not is_fallback
                and retry_count < 2
                and self._is_transient_error(reply)
                and (actual_url or url)
            ):
                delay = 500 if retry_count == 0 else 1500
                retry_url = actual_url or url
                QTimer.singleShot(
                    delay,
                    lambda u=retry_url, o=original_url, m=meta_data, p=is_preview_img, r=retry_count + 1:
                        self._retry_image(u, o, m, p, r),
                )
                reply.deleteLater()
                return

            if is_microlink and actual_url:
                req = self._build_request(actual_url, accept_images=False)
                self._send_get(
                    req,
                    is_fallback=True,
                    original_url=original_url,
                    actual_url=actual_url,
                )
                reply.deleteLater()
                return
            elif is_fallback:
                self.pending_requests.discard(target_cleanup_url)
                self.failed_urls[target_cleanup_url] = current_time
                meta = {
                    "title": actual_url,
                    "description": "Click to open link in browser",
                    "domain": urllib.parse.urlparse(actual_url).netloc or "Web Link",
                }
                styled = self._draw_card(None, original_url, meta)
                self._cache_and_update(original_url, styled, animate=False)
                reply.deleteLater()
                return
            elif "maxresdefault.jpg" in url:
                fallback_url = original_url if original_url else url
                req = self._build_request(url.replace("maxresdefault.jpg", "hqdefault.jpg"), accept_images=True)
                self._send_get(
                    req,
                    is_direct_image=True,
                    original_url=fallback_url,
                    actual_url=actual_url or fallback_url,
                )
                reply.deleteLater()
                return
            elif is_preview_img and meta_data:
                self.pending_requests.discard(target_cleanup_url)
                styled = self._draw_card(None, target_cleanup_url, meta_data)
                self._cache_and_update(target_cleanup_url, styled, animate=False)
                reply.deleteLater()
                return
            else:
                self.pending_requests.discard(target_cleanup_url)
                self.failed_urls[target_cleanup_url] = current_time
                is_card = target_cleanup_url.startswith("preview:")
                ph = self._create_placeholder(
                    "Preview Unavailable",
                    w=self.CARD_W if is_card else self.IMG_W,
                    h=self.CARD_H if is_card else self.IMG_H,
                    is_card=is_card,
                    phase=-1.0,
                )
                self._cache_and_update(target_cleanup_url, ph, animate=False)
                reply.deleteLater()
                return

        if is_microlink:
            try:
                raw_json = reply.readAll().data().decode("utf-8", errors="ignore")
                data = json.loads(raw_json)
                if data.get("status") != "success":
                    raise ValueError("Microlink non-success")
                payload = data.get("data") or {}

                screenshot_obj = payload.get("screenshot")
                screenshot_url = screenshot_obj.get("url") if isinstance(screenshot_obj, dict) else None

                img_obj = payload.get("image")
                og_img_url = img_obj.get("url") if isinstance(img_obj, dict) else None

                logo_obj = payload.get("logo")
                logo_url = logo_obj.get("url") if isinstance(logo_obj, dict) else None

                best_img_url = screenshot_url or og_img_url or logo_url

                title = payload.get("title")
                desc = payload.get("description")
                domain = payload.get("publisher") or urllib.parse.urlparse(actual_url).netloc

                meta = {
                    "title": title or actual_url,
                    "description": desc or "",
                    "domain": domain,
                    "img_url": best_img_url,
                }
                self.meta_cache[actual_url] = meta
                self.save_meta_cache()

                if best_img_url:
                    self._request_image(best_img_url, original_url, meta)
                else:
                    self.pending_requests.discard(original_url)
                    styled = self._draw_card(None, original_url, meta)
                    self._cache_and_update(original_url, styled, animate=False)
            except Exception:
                self.pending_requests.discard(original_url)
                self.failed_urls[original_url] = current_time
                req = self._build_request(actual_url, accept_images=False)
                self._send_get(
                    req,
                    is_fallback=True,
                    original_url=original_url,
                    actual_url=actual_url,
                )
            reply.deleteLater()
            return

        if is_fallback:
            raw_bytes = reply.readAll().data()
            content_type = str(reply.header(QNetworkRequest.ContentTypeHeader) or "").lower()
            domain = urllib.parse.urlparse(actual_url).netloc

            if content_type.startswith("image/"):
                raw_img = self._decode_image_bytes(raw_bytes)
                self.pending_requests.discard(original_url)
                if not raw_img.isNull():
                    self._store_raw_image(actual_url, raw_img)
                    meta = {
                        "title": os.path.basename(urllib.parse.urlparse(actual_url).path) or domain or "Image",
                        "description": f"{raw_img.width()}×{raw_img.height()} Image",
                        "domain": domain,
                        "img_url": actual_url,
                    }
                    styled = self._draw_card(raw_img, original_url, meta)
                    self._cache_and_update(original_url, styled, animate=False)
                    reply.deleteLater()
                    return

            html = raw_bytes.decode("utf-8", errors="ignore")
            title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
            desc_match = re.search(
                r'<meta\s+(?:property|name)=["\'](?:og:description|description)["\']\s+content=["\'](.*?)["\']',
                html,
                re.IGNORECASE,
            )
            img_match = re.search(
                r'<meta\s+(?:property|name)=["\'](?:og:image|twitter:image)["\']\s+content=["\'](.*?)["\']',
                html,
                re.IGNORECASE,
            )

            title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else actual_url
            desc = desc_match.group(1).strip() if desc_match else ""
            img_url = img_match.group(1).strip() if img_match else None

            meta = {"title": title, "description": desc, "domain": domain, "img_url": img_url}
            self.meta_cache[actual_url] = meta
            self.save_meta_cache()

            if img_url:
                img_url = urllib.parse.urljoin(actual_url, img_url)
                self._request_image(img_url, original_url, meta)
            else:
                self.pending_requests.discard(original_url)
                styled = self._draw_card(None, original_url, meta)
                self._cache_and_update(original_url, styled, animate=False)
            reply.deleteLater()
            return

        raw_bytes = reply.readAll().data()
        raw_image = self._decode_image_bytes(raw_bytes)
        target_url = original_url or url

        self.pending_requests.discard(target_cleanup_url)

        if raw_image.isNull():
            if is_preview_img and meta_data:
                styled = self._draw_card(None, target_url, meta_data)
                self._cache_and_update(target_url, styled, animate=False)
            else:
                self.failed_urls[target_url] = current_time
                ph = self._create_placeholder(
                    "Invalid Image Data",
                    w=self.IMG_W,
                    h=self.IMG_H,
                    is_card=False,
                    phase=-1.0,
                )
                self._cache_and_update(target_url, ph, animate=False)
            reply.deleteLater()
            return

        if is_preview_img and meta_data:
            styled_img = self._draw_card(raw_image, target_url, meta_data)
            self._cache_and_update(target_url, styled_img, animate=False)
        else:
            media_key = actual_url or ""
            self._store_raw_image(media_key, raw_image)
            self._store_raw_image(target_url, raw_image)
            styled_img = self._style_simple_image(raw_image, media_key)
            self._cache_and_update(target_url, styled_img, animate=True)

        reply.deleteLater()