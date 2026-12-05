from PyQt5.QtCore import (
    Qt, QPropertyAnimation, QEasingCurve, QRectF, QPointF
)
from PyQt5.QtWidgets import QTextBrowser, QFrame
from PyQt5.QtGui import (
    QColor, QPainter, QPen, QTextFormat, QTextCursor, QBrush,
    QLinearGradient, QPainterPath
)

from ..styles import PREMIUM_SINGLE_LINE_SCROLLBAR_CSS
from ..render.MarkdownRenderer import MarkdownRenderer
from ..core.Theme import ACCENT_PALETTE, get_tri_colors


class ThoughtViewer(QTextBrowser):
    _CODE_BG_COLOR = QColor(10, 11, 16)
    _CODE_MARKER_PROP = QTextFormat.UserProperty + 1
    _CODE_HEADER_BG = QColor(255, 255, 255, 10)
    _CODE_DIVIDER = QColor(255, 255, 255, 18)
    _CODE_BORDER = QColor(255, 255, 255, 24)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setOpenExternalLinks(True)
        self.setOpenLinks(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
        self.viewport().setAutoFillBackground(False)
        self.viewport().setCursor(Qt.ArrowCursor)
        self.document().setDocumentMargin(0)

        self.setStyleSheet("""
            QTextBrowser {
                background: transparent;
                border: none;
                padding: 0px 4px 0px 0px;
            }
        """)
        self.verticalScrollBar().setStyleSheet(PREMIUM_SINGLE_LINE_SCROLLBAR_CSS)

        self.user_scrolled_up = False
        self._updating_dom = False
        self._last_raw_text = ""
        self._last_render_key = None
        self._target_scroll_val = 0
        self._code_groups_cache = None
        self._has_code_blocks = False

        self._accent_rgb = [0, 224, 255]
        self._tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))

        vbar = self.verticalScrollBar()
        self.smooth_scroll_anim = QPropertyAnimation(vbar, b"value", self)
        self.smooth_scroll_anim.setEasingCurve(QEasingCurve.OutQuad)
        self.smooth_scroll_anim.setDuration(110)

        vbar.sliderPressed.connect(self._on_user_slider_interaction)
        vbar.valueChanged.connect(self._on_vbar_value_changed)
        self.smooth_scroll_anim.finished.connect(self._on_scroll_anim_finished)

    @classmethod
    def _resolve_tri_from_rgb(cls, rgb):
        target = tuple(max(0, min(255, int(c))) for c in rgb)
        for key, pal_rgb in ACCENT_PALETTE.items():
            if tuple(pal_rgb) == target:
                return get_tri_colors(key)
        r, g, b = target
        c1 = (
            max(0, min(255, int(r * 0.72 + 24))),
            max(0, min(255, int(g * 0.78 + 30))),
            max(0, min(255, int(b * 0.92 + 20))),
        )
        c2 = (
            max(0, min(255, int(r * 0.55 + 58))),
            max(0, min(255, int(g * 0.45 + 32))),
            max(0, min(255, int(b * 0.88 + 35))),
        )
        return (target, c1, c2)

    def stop_animation(self):
        pass

    def set_accent(self, rgb, tri_colors=None):
        new_rgb = [max(0, min(255, int(c))) for c in rgb]
        if tri_colors is not None and len(tri_colors) == 3:
            new_tri = tuple(
                tuple(max(0, min(255, int(c))) for c in col)
                for col in tri_colors
            )
        else:
            new_tri = self._resolve_tri_from_rgb(new_rgb)
        if new_rgb != self._accent_rgb or new_tri != self._tri_colors:
            self._accent_rgb = new_rgb
            self._tri_colors = new_tri
            self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._code_groups_cache = None

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.viewport().update()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if self.anchorAt(event.pos()):
            self.viewport().setCursor(Qt.PointingHandCursor)
        else:
            self.viewport().setCursor(Qt.ArrowCursor)

    def _on_user_slider_interaction(self):
        vbar = self.verticalScrollBar()
        self.user_scrolled_up = vbar.value() < max(0, vbar.maximum() - 14)

    def _on_scroll_anim_finished(self):
        self._target_scroll_val = self.verticalScrollBar().value()

    def _on_vbar_value_changed(self, value):
        if self._updating_dom:
            return
        vbar = self.verticalScrollBar()
        if vbar.isSliderDown():
            self.user_scrolled_up = value < max(0, vbar.maximum() - 14)
        elif self.smooth_scroll_anim.state() != QPropertyAnimation.Running:
            self.user_scrolled_up = value < max(0, vbar.maximum() - 14)

    def reset_scroll_lock(self):
        self.user_scrolled_up = False
        self._target_scroll_val = self.verticalScrollBar().value()

    def wheelEvent(self, event):
        vbar = self.verticalScrollBar()
        if vbar.maximum() <= 0:
            event.ignore()
            return

        delta_y = event.angleDelta().y()
        if delta_y == 0:
            event.accept()
            return

        step = int(-delta_y * 0.65)
        anim_running = self.smooth_scroll_anim.state() == QPropertyAnimation.Running
        base_val = self._target_scroll_val if anim_running else vbar.value()
        new_target = max(vbar.minimum(), min(vbar.maximum(), base_val + step))
        self._target_scroll_val = new_target
        self.user_scrolled_up = new_target < max(0, vbar.maximum() - 14)

        if abs(new_target - vbar.value()) <= 2:
            if anim_running:
                self.smooth_scroll_anim.stop()
            vbar.setValue(new_target)
            event.accept()
            return

        if anim_running:
            self.smooth_scroll_anim.pause()
            self.smooth_scroll_anim.setStartValue(vbar.value())
            self.smooth_scroll_anim.setEndValue(new_target)
            self.smooth_scroll_anim.setCurrentTime(0)
            self.smooth_scroll_anim.resume()
        else:
            self.smooth_scroll_anim.setDuration(110)
            self.smooth_scroll_anim.setStartValue(vbar.value())
            self.smooth_scroll_anim.setEndValue(new_target)
            self.smooth_scroll_anim.start()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (
            Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown,
            Qt.Key_Home, Qt.Key_End,
        ):
            if self.smooth_scroll_anim.state() == QPropertyAnimation.Running:
                self.smooth_scroll_anim.stop()
            self._target_scroll_val = self.verticalScrollBar().value()
        super().keyPressEvent(event)

    def _apply_root_margins(self):
        doc = self.document()
        if doc is None:
            return
        root = doc.rootFrame()
        if root is None:
            return
        fmt = root.frameFormat()
        fmt.setLeftMargin(2.0)
        fmt.setRightMargin(6.0)
        fmt.setTopMargin(2.0)
        fmt.setBottomMargin(2.0)
        root.setFrameFormat(fmt)

    def _post_process_code_blocks(self):
        doc = self.document()
        if doc is None:
            return
        marker_rgb = self._CODE_BG_COLOR.rgb()
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        block = doc.begin()
        prev_was_code = False
        while block.isValid():
            bf = block.blockFormat()
            bg = bf.background()
            if bg.style() != Qt.NoBrush and bg.color().rgb() == marker_rgb:
                bf.setBackground(QBrush(Qt.NoBrush))
                bf.setProperty(self._CODE_MARKER_PROP, True)
                bf.setLeftMargin(10.0)
                bf.setRightMargin(8.0)
                if not prev_was_code:
                    bf.setTopMargin(5.0)
                    bf.setBottomMargin(4.0)
                else:
                    bf.setTopMargin(2.0)
                    bf.setBottomMargin(4.0)
                cursor.setPosition(block.position())
                cursor.setBlockFormat(bf)
                prev_was_code = True
            else:
                prev_was_code = False
            block = block.next()
        cursor.endEditBlock()

    def set_markdown_content(self, raw_text: str, font_family: str, base_pt: int, accent_rgb: list):
        new_rgb = [max(0, min(255, int(c))) for c in accent_rgb]
        new_tri = self._resolve_tri_from_rgb(new_rgb)
        self._accent_rgb = new_rgb
        self._tri_colors = new_tri

        key = (raw_text, font_family, base_pt, tuple(self._accent_rgb))
        if key == self._last_render_key:
            return
        self._last_render_key = key
        self._last_raw_text = raw_text
        self._code_groups_cache = None

        if not raw_text.strip():
            self._updating_dom = True
            self._has_code_blocks = False
            self.clear()
            self._apply_root_margins()
            self._updating_dom = False
            return

        rendered_html = MarkdownRenderer.to_html(raw_text, font_family, base_pt, self._accent_rgb)
        self._has_code_blocks = "<pre " in rendered_html

        vbar = self.verticalScrollBar()
        prev_val = vbar.value()
        follow_bottom = not self.user_scrolled_up
        anim_was_running = self.smooth_scroll_anim.state() == QPropertyAnimation.Running

        self._updating_dom = True
        self.setUpdatesEnabled(False)
        self.document().setHtml(rendered_html)
        self._apply_root_margins()
        if self._has_code_blocks:
            self._post_process_code_blocks()
        self._code_groups_cache = None

        new_max = vbar.maximum()
        if follow_bottom:
            if anim_was_running:
                vbar.setValue(prev_val)
                self.smooth_scroll_anim.setEndValue(new_max)
            else:
                vbar.setValue(new_max)
            self._target_scroll_val = new_max
        else:
            vbar.setValue(min(prev_val, new_max))
            self._target_scroll_val = vbar.value()

        self.setUpdatesEnabled(True)
        self._updating_dom = False

    def _get_code_groups(self):
        if not self._has_code_blocks:
            return ()
        if self._code_groups_cache is not None:
            return self._code_groups_cache

        doc = self.document()
        if doc is None:
            self._code_groups_cache = ()
            return self._code_groups_cache
        layout = doc.documentLayout()
        if layout is None:
            self._code_groups_cache = ()
            return self._code_groups_cache

        groups = []
        current = None

        block = doc.begin()
        while block.isValid():
            bf = block.blockFormat()
            is_code = (
                bf.hasProperty(self._CODE_MARKER_PROP)
                and bool(bf.property(self._CODE_MARKER_PROP))
            )
            if is_code:
                r = layout.blockBoundingRect(block)
                if current is None:
                    current = [r.top(), r.bottom(), r.left(), r.right(), r.bottom()]
                else:
                    current[1] = r.bottom()
                    current[2] = min(current[2], r.left())
                    current[3] = max(current[3], r.right())
            else:
                if current is not None:
                    groups.append(tuple(current))
                    current = None
            block = block.next()

        if current is not None:
            groups.append(tuple(current))

        self._code_groups_cache = tuple(groups)
        return self._code_groups_cache

    def paintEvent(self, event):
        if self._has_code_blocks and not self._updating_dom:
            self._paint_code_block_backgrounds(event.rect())
        super().paintEvent(event)
        if not self._updating_dom:
            self._paint_scroll_fades()

    def _paint_scroll_fades(self):
        vbar = self.verticalScrollBar()
        if vbar is None or vbar.maximum() <= 0:
            return
        show_top = vbar.value() > 4
        show_bottom = vbar.value() < vbar.maximum() - 4
        if not show_top and not show_bottom:
            return

        vp = self.viewport()
        w = float(vp.width())
        h = float(vp.height())
        if w <= 0.0 or h <= 24.0:
            return

        c0, _, c2 = self._tri_colors
        painter = QPainter(vp)
        painter.setPen(Qt.NoPen)

        if show_top:
            top_h = min(16.0, h * 0.22)
            top_grad = QLinearGradient(0.0, 0.0, 0.0, top_h)
            top_grad.setColorAt(0.0, QColor(12, 14, 21, 200))
            top_grad.setColorAt(0.45, QColor(12, 14, 21, 105))
            top_grad.setColorAt(0.80, QColor(12, 14, 21, 28))
            top_grad.setColorAt(1.0, QColor(12, 14, 21, 0))
            painter.setBrush(top_grad)
            painter.drawRect(QRectF(0.0, 0.0, w, top_h))

        if show_bottom:
            bot_h = min(16.0, h * 0.22)
            bot_grad = QLinearGradient(0.0, h - bot_h, 0.0, h)
            bot_grad.setColorAt(0.0, QColor(10, 12, 18, 0))
            bot_grad.setColorAt(0.25, QColor(10, 12, 18, 30))
            bot_grad.setColorAt(0.65, QColor(10, 12, 18, 115))
            bot_grad.setColorAt(1.0, QColor(10, 12, 18, 205))
            painter.setBrush(bot_grad)
            painter.drawRect(QRectF(0.0, h - bot_h, w, bot_h))

            if self.user_scrolled_up:
                cue_w = min(96.0, w * 0.30)
                cue_x = (w - cue_w) * 0.5
                cue_grad = QLinearGradient(cue_x, 0.0, cue_x + cue_w, 0.0)
                cue_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
                cue_grad.setColorAt(0.5, QColor(c0[0], c0[1], c0[2], 125))
                cue_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
                painter.setBrush(cue_grad)
                painter.drawRect(QRectF(cue_x, h - 1.5, cue_w, 1.3))

        painter.end()

    def _paint_code_block_backgrounds(self, clip_rect):
        groups = self._get_code_groups()
        if not groups:
            return

        vbar = self.verticalScrollBar()
        hbar = self.horizontalScrollBar()
        offset_y = vbar.value() if vbar else 0
        offset_x = hbar.value() if hbar else 0
        clip_top = clip_rect.top() - 6
        clip_bottom = clip_rect.bottom() + 6
        vp_w = float(self.viewport().width())

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipRect(clip_rect)

        for top_doc, bottom_doc, left_doc, right_doc, header_bottom_doc in groups:
            top = top_doc - offset_y
            bottom = bottom_doc - offset_y
            if bottom < clip_top or top > clip_bottom:
                continue
            left = left_doc - offset_x
            right = right_doc - offset_x
            header_bottom = header_bottom_doc - offset_y
            self._draw_code_bg(painter, top, bottom, left, right, header_bottom, vp_w)

        painter.end()

    def _draw_code_bg(self, painter, top, bottom, left, right, header_bottom, vp_w):
        box_left = max(1.0, left - 7.0)
        box_right = min(vp_w - 2.0, right + 7.0)
        box_top = top - 2.0
        box_bottom = bottom + 3.0
        rect = QRectF(
            box_left,
            box_top,
            max(12.0, box_right - box_left),
            max(12.0, box_bottom - box_top),
        )
        radius = 10.0
        c0, _, c2 = self._tri_colors

        code_clip = QPainterPath()
        code_clip.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(code_clip, Qt.IntersectClip)
        painter.setPen(Qt.NoPen)

        bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(11, 13, 20, 238))
        bg_grad.setColorAt(0.45, QColor(8, 10, 16, 244))
        bg_grad.setColorAt(1.0, QColor(6, 8, 13, 248))
        painter.setBrush(bg_grad)
        painter.drawRect(rect)

        if bottom - header_bottom > 4.0:
            header_h = max(16.0, (header_bottom + 2.5) - box_top)
            head_grad = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + header_h))
            head_grad.setColorAt(0.0, QColor(255, 255, 255, 13))
            head_grad.setColorAt(1.0, QColor(255, 255, 255, 5))
            painter.setBrush(head_grad)
            painter.drawRect(QRectF(rect.left(), rect.top(), rect.width(), header_h))

            pill_rect = QRectF(rect.left() + 4.5, rect.top() + 4.0, 2.0, max(6.0, header_h - 8.0))
            pill_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
            pill_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 215))
            pill_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 195))
            painter.setBrush(pill_grad)
            painter.drawRoundedRect(pill_rect, 1.0, 1.0)

            painter.setBrush(self._CODE_DIVIDER)
            painter.drawRect(QRectF(rect.left(), rect.top() + header_h, rect.width(), 1.0))

        top_glint = QLinearGradient(rect.topLeft(), rect.topRight())
        top_glint.setColorAt(0.0, QColor(255, 255, 255, 0))
        top_glint.setColorAt(0.20, QColor(c0[0], c0[1], c0[2], 66))
        top_glint.setColorAt(0.55, QColor(255, 255, 255, 34))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(rect.left() + 8.0, rect.top() + 0.5, max(0.0, rect.width() - 16.0), 1.0))

        painter.restore()

        code_border = QLinearGradient(rect.topLeft(), rect.bottomRight())
        code_border.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 54))
        code_border.setColorAt(0.38, self._CODE_BORDER)
        code_border.setColorAt(1.0, QColor(255, 255, 255, 16))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(code_border, 1.0))
        painter.drawRoundedRect(rect, radius, radius)