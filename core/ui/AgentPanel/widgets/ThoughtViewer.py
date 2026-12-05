import math
import time

from PyQt5.QtCore import (
    Qt, QEvent, QPropertyAnimation, QEasingCurve, QRect, QRectF, QPointF, QTimer
)
from PyQt5.QtWidgets import QTextBrowser, QFrame
from PyQt5.QtGui import (
    QColor, QPainter, QPen, QTextFormat, QTextCursor, QBrush,
    QLinearGradient, QRadialGradient, QPainterPath, QPixmap
)

from ..styles import PREMIUM_SINGLE_LINE_SCROLLBAR_CSS
from ..render.MarkdownRenderer import MarkdownRenderer
from ..core.Theme import ACCENT_PALETTE, get_tri_colors


class ThoughtViewer(QTextBrowser):
    _CODE_BG_COLOR = QColor(10, 11, 16)
    _CODE_MARKER_PROP = QTextFormat.UserProperty + 1
    _CODE_VISUAL_BG = QColor(5, 6, 11, 242)
    _CODE_HEADER_BG = QColor(255, 255, 255, 10)
    _CODE_DIVIDER = QColor(255, 255, 255, 18)
    _CODE_BORDER = QColor(255, 255, 255, 26)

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
                padding: 5px 6px 5px 14px;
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

        self._accent_rgb = [0, 240, 255]
        self._tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self._bg_pixmap = None
        self._bg_key = None

        self._phase = 0.0
        self._sheen_cycle = 0.0
        self._was_sheening = False
        self._last_tick = time.perf_counter()

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        vbar = self.verticalScrollBar()
        self.smooth_scroll_anim = QPropertyAnimation(vbar, b"value", self)
        self.smooth_scroll_anim.setEasingCurve(QEasingCurve.OutQuad)
        self.smooth_scroll_anim.setDuration(110)

        vbar.sliderPressed.connect(self._on_user_slider_interaction)
        vbar.valueChanged.connect(self._on_vbar_value_changed)
        vbar.rangeChanged.connect(self._on_vbar_range_changed)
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
        if self._anim_timer.isActive():
            self._anim_timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._last_tick = time.perf_counter()
        self._sheen_cycle = 0.0
        self._was_sheening = False
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stop_animation()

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
            self._bg_pixmap = None
            self.update()
            self.viewport().update()

    def _on_vbar_range_changed(self, min_v, max_v):
        self.update()

    def _on_anim_tick(self):
        if self._updating_dom or not self.isVisible():
            return
        now = time.perf_counter()
        dt = min(0.06, max(0.001, now - self._last_tick))
        self._last_tick = now
        self._phase = (self._phase + dt * 1.75) % (math.pi * 20.0)
        self._sheen_cycle = (self._sheen_cycle + dt * 0.19) % 1.0

        if self.width() <= 4 or self.height() <= 4:
            return

        sheening = self._sheen_cycle < 0.22
        if sheening or self._was_sheening:
            self._was_sheening = sheening
            self.update()
        else:
            self.update(QRect(0, 0, 14, self.height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._code_groups_cache = None
        self._bg_pixmap = None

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
        fmt.setLeftMargin(3.0)
        fmt.setRightMargin(6.0)
        fmt.setTopMargin(3.0)
        fmt.setBottomMargin(3.0)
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
        if new_rgb != self._accent_rgb or new_tri != self._tri_colors:
            self._accent_rgb = new_rgb
            self._tri_colors = new_tri
            self._bg_pixmap = None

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
            self.update()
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
        self.update()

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

    def _tri_bucket(self):
        return tuple(
            tuple((int(c) // 16) * 16 for c in col)
            for col in self._tri_colors
        )

    def _ensure_bg_pixmap(self, w: int, h: int, dpr: float):
        bucket = self._tri_bucket()
        key = (w, h, dpr, bucket)
        if self._bg_pixmap is not None and self._bg_key == key:
            return self._bg_pixmap

        px_w = max(1, int(round(w * dpr)))
        px_h = max(1, int(round(h * dpr)))
        pix = QPixmap(px_w, px_h)
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)

        fw = float(w)
        fh = float(h)
        rect = QRectF(0.75, 0.75, fw - 1.5, fh - 1.5)
        radius = min(14.0, fh * 0.30)
        c0, c1, c2 = bucket

        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)
        painter.setPen(Qt.NoPen)

        base_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        base_grad.setColorAt(0.0, QColor(12, 14, 22, 206))
        base_grad.setColorAt(0.42, QColor(8, 9, 15, 220))
        base_grad.setColorAt(1.0, QColor(5, 6, 10, 232))
        painter.setBrush(base_grad)
        painter.drawRect(rect)

        cap_h = min(22.0, fh * 0.38)
        glass_cap = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + cap_h))
        glass_cap.setColorAt(0.0, QColor(255, 255, 255, 13))
        glass_cap.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(glass_cap)
        painter.drawRect(QRectF(rect.left(), rect.top(), rect.width(), cap_h))

        left_aura = QRadialGradient(
            QPointF(rect.left() + 10.0, rect.top() + min(42.0, fh * 0.35)),
            min(220.0, max(110.0, fw * 0.42)),
        )
        left_aura.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 28))
        left_aura.setColorAt(0.42, QColor(c1[0], c1[1], c1[2], 12))
        left_aura.setColorAt(0.78, QColor(c2[0], c2[1], c2[2], 4))
        left_aura.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(left_aura)
        painter.drawRect(rect)

        right_aura = QRadialGradient(
            QPointF(rect.right() - 18.0, rect.bottom() - 10.0),
            min(170.0, max(85.0, fw * 0.30)),
        )
        right_aura.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 16))
        right_aura.setColorAt(0.58, QColor(c1[0], c1[1], c1[2], 5))
        right_aura.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(right_aura)
        painter.drawRect(rect)

        top_glint = QLinearGradient(rect.topLeft(), rect.topRight())
        top_glint.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        top_glint.setColorAt(0.14, QColor(c0[0], c0[1], c0[2], 105))
        top_glint.setColorAt(0.46, QColor(255, 255, 255, 52))
        top_glint.setColorAt(0.84, QColor(c2[0], c2[1], c2[2], 26))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(rect.left() + 12.0, rect.top() + 0.5, max(0.0, rect.width() - 24.0), 1.0))

        painter.restore()
        painter.end()

        self._bg_pixmap = pix
        self._bg_key = key
        return pix

    def event(self, e):
        if e.type() == QEvent.Paint:
            self._paint_frame_glass(e)
            return True
        return super().event(e)

    def _paint_frame_glass(self, event):
        w = self.width()
        h = self.height()
        if w <= 4 or h <= 4:
            return

        clip_rect = event.rect()
        fw = float(w)
        fh = float(h)
        rect = QRectF(0.75, 0.75, fw - 1.5, fh - 1.5)
        radius = min(14.0, fh * 0.30)
        c0, c1, c2 = self._tri_colors
        breathe = 0.5 + 0.5 * math.sin(self._phase)
        pulse_t = 0.5 - 0.5 * math.cos(self._phase * 1.1)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipRect(clip_rect)

        pix = self._ensure_bg_pixmap(w, h, self.devicePixelRatioF())
        painter.drawPixmap(0, 0, pix)

        painter.save()
        painter.setClipPath(clip_path, Qt.IntersectClip)
        painter.setPen(Qt.NoPen)

        if self._sheen_cycle < 0.22:
            sheen_p = self._sheen_cycle / 0.22
            sheen_ease = sheen_p * sheen_p * (3.0 - 2.0 * sheen_p)
            sheen_w = max(96.0, rect.width() * 0.24)
            sheen_x = rect.left() - sheen_w + sheen_ease * (rect.width() + sheen_w * 2.0)
            sheen_env = math.sin(sheen_p * math.pi)
            peak_a = max(0, min(255, int(18.0 * sheen_env)))

            painter.save()
            painter.translate(sheen_x, rect.center().y())
            painter.rotate(22.0)
            s_rect = QRectF(-sheen_w * 0.5, -rect.height() * 1.5, sheen_w, rect.height() * 3.0)
            s_grad = QLinearGradient(s_rect.topLeft(), s_rect.topRight())
            s_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            s_grad.setColorAt(0.35, QColor(c0[0], c0[1], c0[2], int(peak_a * 0.55)))
            s_grad.setColorAt(0.5, QColor(255, 255, 255, peak_a))
            s_grad.setColorAt(0.65, QColor(c2[0], c2[1], c2[2], int(peak_a * 0.45)))
            s_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(s_grad)
            painter.drawRect(s_rect)
            painter.restore()

        if clip_rect.left() <= 14:
            rail_pad = min(10.0, rect.height() * 0.22)
            rail_h = max(8.0, rect.height() - rail_pad * 2.0)
            rail_rect = QRectF(rect.left() + 5.5, rect.top() + rail_pad, 2.5, rail_h)

            halo_rect = rail_rect.adjusted(-2.2, -1.5, 2.2, 1.5)
            halo_grad = QLinearGradient(halo_rect.topLeft(), halo_rect.bottomLeft())
            halo_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(32 + 18 * breathe)))
            halo_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], int(28 + 14 * breathe)))
            halo_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(26 + 14 * breathe)))
            painter.setBrush(halo_grad)
            painter.drawRoundedRect(halo_rect, 3.0, 3.0)

            spine_grad = QLinearGradient(rail_rect.topLeft(), rail_rect.bottomLeft())
            spine_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 235))
            spine_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 225))
            spine_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 220))
            painter.setBrush(spine_grad)
            painter.drawRoundedRect(rail_rect, 1.25, 1.25)

            bead_y = rail_rect.top() + 3.0 + pulse_t * max(1.0, rail_h - 6.0)
            bead_h = min(18.0, max(7.0, rail_h * 0.30))
            bead_rect = QRectF(rail_rect.left() - 0.3, bead_y - bead_h * 0.5, rail_rect.width() + 0.6, bead_h)
            bead_grad = QLinearGradient(bead_rect.topLeft(), bead_rect.bottomLeft())
            bead_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            bead_grad.setColorAt(0.5, QColor(255, 255, 255, 230))
            bead_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(bead_grad)
            painter.drawRoundedRect(bead_rect, 1.5, 1.5)

        vbar = self.verticalScrollBar()
        if vbar is None or vbar.maximum() <= 0:
            tick_h = min(18.0, max(8.0, fh * 0.24))
            tick_rect = QRectF(rect.right() - 4.8, rect.center().y() - tick_h * 0.5, 1.6, tick_h)
            tick_grad = QLinearGradient(tick_rect.topLeft(), tick_rect.bottomLeft())
            tick_grad.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 0))
            tick_grad.setColorAt(0.5, QColor(c2[0], c2[1], c2[2], 78))
            tick_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(tick_grad)
            painter.drawRoundedRect(tick_rect, 0.8, 0.8)

        painter.restore()

        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 112))
        border_grad.setColorAt(0.28, QColor(255, 255, 255, 40))
        border_grad.setColorAt(0.68, QColor(c1[0], c1[1], c1[2], 44))
        border_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 76))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_grad, 1.0))
        painter.drawRoundedRect(rect, radius, radius)

        inner_rect = rect.adjusted(1.05, 1.05, -1.05, -1.05)
        inner_bevel = QLinearGradient(inner_rect.topLeft(), inner_rect.bottomLeft())
        inner_bevel.setColorAt(0.0, QColor(255, 255, 255, 22))
        inner_bevel.setColorAt(0.45, QColor(255, 255, 255, 5))
        inner_bevel.setColorAt(1.0, QColor(0, 0, 0, 38))
        painter.setPen(QPen(inner_bevel, 0.8))
        painter.drawRoundedRect(inner_rect, max(2.0, radius - 1.05), max(2.0, radius - 1.05))

        painter.end()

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
        show_top = vbar.value() > 2
        show_bottom = vbar.value() < vbar.maximum() - 2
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
            top_h = min(16.0, h * 0.24)
            top_grad = QLinearGradient(0.0, 0.0, 0.0, top_h)
            top_grad.setColorAt(0.0, QColor(11, 13, 21, 228))
            top_grad.setColorAt(1.0, QColor(11, 13, 21, 0))
            painter.setBrush(top_grad)
            painter.drawRect(QRectF(0.0, 0.0, w, top_h))

        if show_bottom:
            bot_h = min(18.0, h * 0.26)
            bot_grad = QLinearGradient(0.0, h - bot_h, 0.0, h)
            bot_grad.setColorAt(0.0, QColor(6, 7, 12, 0))
            bot_grad.setColorAt(1.0, QColor(6, 7, 12, 234))
            painter.setBrush(bot_grad)
            painter.drawRect(QRectF(0.0, h - bot_h, w, bot_h))

            if self.user_scrolled_up:
                cue_w = min(110.0, w * 0.34)
                cue_x = (w - cue_w) * 0.5
                cue_grad = QLinearGradient(cue_x, 0.0, cue_x + cue_w, 0.0)
                cue_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
                cue_grad.setColorAt(0.5, QColor(c0[0], c0[1], c0[2], 145))
                cue_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
                painter.setBrush(cue_grad)
                painter.drawRect(QRectF(cue_x, h - 1.6, cue_w, 1.4))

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
        box_left = max(1.5, left - 7.0)
        box_right = min(vp_w - 3.0, right + 7.0)
        box_top = top - 2.0
        box_bottom = bottom + 3.0
        rect = QRectF(
            box_left,
            box_top,
            max(12.0, box_right - box_left),
            max(12.0, box_bottom - box_top),
        )
        radius = 10.0
        c0, c1, c2 = self._tri_colors

        code_clip = QPainterPath()
        code_clip.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(code_clip, Qt.IntersectClip)

        painter.setPen(Qt.NoPen)
        painter.setBrush(self._CODE_VISUAL_BG)
        painter.drawRect(rect)

        if bottom - header_bottom > 4.0:
            header_h = max(16.0, (header_bottom + 2.5) - box_top)
            painter.setBrush(self._CODE_HEADER_BG)
            painter.drawRect(QRectF(rect.left(), rect.top(), rect.width(), header_h))

            pill_rect = QRectF(rect.left() + 4.5, rect.top() + 4.0, 2.2, max(6.0, header_h - 8.0))
            pill_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
            pill_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 235))
            pill_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 215))
            painter.setBrush(pill_grad)
            painter.drawRoundedRect(pill_rect, 1.1, 1.1)

            painter.setBrush(self._CODE_DIVIDER)
            painter.drawRect(QRectF(rect.left(), rect.top() + header_h, rect.width(), 1.0))

        top_glint = QLinearGradient(rect.topLeft(), rect.topRight())
        top_glint.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 95))
        top_glint.setColorAt(0.38, QColor(255, 255, 255, 34))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(rect.left() + 8.0, rect.top() + 0.5, max(0.0, rect.width() - 16.0), 1.0))

        painter.restore()

        code_border = QLinearGradient(rect.topLeft(), rect.bottomRight())
        code_border.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 70))
        code_border.setColorAt(0.45, self._CODE_BORDER)
        code_border.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 46))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(code_border, 1.0))
        painter.drawRoundedRect(rect, radius, radius)