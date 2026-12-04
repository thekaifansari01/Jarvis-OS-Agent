import math
import re
import time

from PyQt5.QtCore import Qt, QPointF, QRectF, QTimer
from PyQt5.QtWidgets import QWidget
from PyQt5.QtGui import (
    QPainter, QRadialGradient, QLinearGradient, QColor,
    QPen, QPainterPath, QPixmap, QPolygonF
)

from ..core.Theme import MORPH_STATES, MOTION


_OUTER_N = 64
_INNER_N = 32
_SUBPATH_RE = re.compile(r"[Mm][^Mm]*")
_TOKEN_RE = re.compile(r"[MLQCZmlqcz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")

_MORPH_PATHS = {
    "idle": (
        "M168 24 L348 14 Q298 44 252 60 L204 92 L168 24 Z",
        "M348 14 C338 72 338 176 340 272 L298 232 L298 136 L260 186 L260 92 L302 58 C314 38 330 24 348 14 Z",
        "M172 110 C84 94 12 152 12 232 C12 310 70 350 132 346 C76 330 38 286 38 230 C38 164 98 118 172 110 Z",
        "M128 326 C74 322 46 280 46 230 C46 156 98 112 156 114 C194 115 224 138 258 172 L352 266 C392 306 434 300 456 266 C446 314 402 344 352 328 C316 316 288 288 216 214 C188 186 168 164 146 160 C104 154 78 188 78 230 C78 274 100 308 128 326 Z",
        "M346 114 C420 94 500 150 500 228 C500 302 448 354 386 348 C442 336 476 292 476 228 C476 164 412 122 346 138 L346 168 C402 152 450 184 450 236 C450 290 416 326 370 332 C410 318 432 284 432 236 C432 192 396 170 346 184 Z",
        "M228 234 L256 262 L176 346 C176 392 204 414 234 408 C256 404 260 378 260 342 L260 276 L300 314 L336 342 C332 422 282 478 216 478 C154 478 110 426 108 352 Z",
    ),
    "thinking": (
        "M256 36 C284 36 306 134 306 256 C306 378 284 476 256 476 C228 476 206 378 206 256 C206 134 228 36 256 36 Z M256 76 C240 76 228 156 228 256 C228 356 240 436 256 436 C272 436 284 356 284 256 C284 156 272 76 256 76 Z",
        "M70 148 C84 124 180 154 284 214 C388 274 456 342 442 366 C428 390 332 360 228 300 C124 240 56 172 70 148 Z M104 168 C96 182 158 234 242 282 C326 330 402 356 410 342 C418 328 356 276 272 228 C188 180 112 154 104 168 Z",
        "M442 148 C456 172 388 240 284 300 C180 360 84 390 70 366 C56 342 124 274 228 214 C332 154 428 124 442 148 Z M408 168 C400 154 324 180 240 228 C156 276 94 328 102 342 C110 356 186 330 270 282 C354 234 416 182 408 168 Z",
        "M166 174 L196 204 L166 234 L136 204 Z",
        "M346 278 L376 308 L346 338 L316 308 Z",
        "M256 196 L316 256 L256 316 L196 256 Z",
    ),
    "hitl": (
        "M170 210 L170 144 C170 84 208 46 256 46 C304 46 342 84 342 144 L342 210 L306 210 L306 144 C306 106 284 82 256 82 C228 82 206 106 206 144 L206 210 Z",
        "M138 214 L374 214 L398 238 L398 430 L368 460 L144 460 L114 430 L114 238 Z",
        "M114 238 L150 238 L150 430 L114 430 Z",
        "M362 238 L398 238 L398 430 L362 430 Z",
        "M176 244 L336 244 L336 268 L176 268 Z",
        "M256 296 C276 296 290 310 290 330 C290 344 282 356 272 362 L280 416 L232 416 L240 362 C230 356 222 344 222 330 C222 310 236 296 256 296 Z",
    ),
    "verified": (
        "M86 176 L86 96 L166 96 L166 130 L120 130 L120 176 Z",
        "M346 96 L426 96 L426 176 L392 176 L392 130 L346 130 Z",
        "M86 336 L120 336 L120 382 L166 382 L166 416 L86 416 Z",
        "M392 336 L426 336 L426 416 L346 416 L346 382 L392 382 Z",
        "M142 264 L182 224 L238 280 L238 352 Z",
        "M238 280 L368 150 L408 190 L238 360 Z",
    ),
}

_MODE_TO_MORPH = {
    "": "idle",
    "idle": "idle",
    "thinking": "thinking",
    "hitl": "hitl",
    "done": "verified",
    "verified": "verified",
}

_STATE_CACHE = {}


def _parse_subpath(d: str) -> QPainterPath:
    tokens = _TOKEN_RE.findall(d)
    path = QPainterPath()
    cmd = ""
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                path.closeSubpath()
            continue
        if cmd == "M":
            x, y = float(tokens[i]), float(tokens[i + 1])
            path.moveTo(x, y)
            cmd = "L"
            i += 2
        elif cmd == "L":
            x, y = float(tokens[i]), float(tokens[i + 1])
            path.lineTo(x, y)
            i += 2
        elif cmd == "Q":
            cx, cy = float(tokens[i]), float(tokens[i + 1])
            x, y = float(tokens[i + 2]), float(tokens[i + 3])
            path.quadTo(cx, cy, x, y)
            i += 4
        elif cmd == "C":
            c1x, c1y = float(tokens[i]), float(tokens[i + 1])
            c2x, c2y = float(tokens[i + 2]), float(tokens[i + 3])
            x, y = float(tokens[i + 4]), float(tokens[i + 5])
            path.cubicTo(c1x, c1y, c2x, c2y, x, y)
            i += 6
        else:
            i += 1
    return path


def _signed_area(pts) -> float:
    a = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a * 0.5


def _compute_centroid(pts):
    n = len(pts)
    if n == 0:
        return (256.0, 256.0)
    sx = 0.0
    sy = 0.0
    for x, y in pts:
        sx += x
        sy += y
    return (sx / n, sy / n)


def _sample_contour(d: str, count: int):
    path = _parse_subpath(d)
    total_len = path.length()
    if total_len <= 1e-6:
        return [(256.0, 256.0)] * count
    pts = []
    inv = 1.0 / count
    for i in range(count):
        dist = i * inv * total_len
        pct = max(0.0, min(1.0, path.percentAtLength(dist)))
        pt = path.pointAtPercent(pct)
        pts.append((pt.x(), pt.y()))
    if _signed_area(pts) < 0.0:
        pts.reverse()
    return pts


def _collapse_to_centroid(cx: float, cy: float, count: int):
    return [(cx, cy)] * count


def _get_state_data(key: str):
    cached = _STATE_CACHE.get(key)
    if cached is not None:
        return cached
    layers = []
    for d in _MORPH_PATHS[key]:
        subpaths = _SUBPATH_RE.findall(d.strip()) or [d]
        outer = _sample_contour(subpaths[0], _OUTER_N)
        centroid = _compute_centroid(outer)
        has_hole = len(subpaths) > 1
        inner = _sample_contour(subpaths[1], _INNER_N) if has_hole else None
        layers.append({
            "outer": outer,
            "inner": inner,
            "has_hole": has_hole,
            "centroid": centroid,
        })
    _STATE_CACHE[key] = layers
    return layers


def _align_ring(from_pts, to_pts):
    n = len(from_pts)
    step = 4 if n >= 64 else 2
    best_offset = 0
    best_dist = float("inf")
    for offset in range(0, n, 2):
        dist = 0.0
        for i in range(0, n, step):
            ax, ay = from_pts[i]
            bx, by = to_pts[(i + offset) % n]
            dx = ax - bx
            dy = ay - by
            dist += dx * dx + dy * dy
        if dist < best_dist:
            best_dist = dist
            best_offset = offset
    if best_offset == 0:
        return list(to_pts)
    return [to_pts[(i + best_offset) % n] for i in range(n)]


def _ease_in_out_quint(t: float) -> float:
    if t < 0.5:
        return 16.0 * t * t * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 5) * 0.5


def _lerp_rgb(c1, c2, t: float):
    return (
        c1[0] + (c2[0] - c1[0]) * t,
        c1[1] + (c2[1] - c1[1]) * t,
        c1[2] + (c2[2] - c1[2]) * t,
    )


def _transform_ring(pts, cx, cy, angle, sx, sy, tx, ty):
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    out = []
    for px, py in pts:
        dx = (px - cx) * sx
        dy = (py - cy) * sy
        out.append((
            cx + dx * cos_a - dy * sin_a + tx,
            cy + dx * sin_a + dy * cos_a + ty,
        ))
    return out


def _transform_layer(layer, cx, cy, angle, sx, sy, tx, ty):
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    outer = _transform_ring(layer["outer"], cx, cy, angle, sx, sy, tx, ty)
    inner = (
        _transform_ring(layer["inner"], cx, cy, angle, sx, sy, tx, ty)
        if layer["has_hole"] and layer["inner"] is not None
        else None
    )
    cdx = (layer["centroid"][0] - cx) * sx
    cdy = (layer["centroid"][1] - cy) * sy
    centroid = (
        cx + cdx * cos_a - cdy * sin_a + tx,
        cy + cdx * sin_a + cdy * cos_a + ty,
    )
    return {
        "outer": outer,
        "inner": inner,
        "has_hole": layer["has_hole"],
        "centroid": centroid,
    }


def _animate_state_layers(state_key: str, phase: float, smooth_settle: float):
    base = _get_state_data(state_key)
    if smooth_settle < 0.0005:
        return base, -120.0, 0.0

    if state_key == "idle":
        dy = math.sin(phase * 1.4) * 5.2 * smooth_settle
        w = math.sin(phase * 1.65) * smooth_settle
        c = (1.0 - math.cos(phase * 1.65)) * 0.5 * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 52.0, 0.0, 1.0, 1.0, w * 1.8, dy - c * 2.4),
            _transform_layer(base[1], 304.0, 144.0, 0.0, 1.0, 1.0, c * 1.5, dy),
            _transform_layer(base[2], 92.0, 228.0, 0.0, 1.0 + 0.018 * w, 1.0 + 0.018 * w, -w * 2.8, dy),
            _transform_layer(base[3], 256.0, 228.0, 0.0, 1.0 + 0.014 * c, 1.0 + 0.014 * c, 0.0, dy),
            _transform_layer(base[4], 420.0, 228.0, 0.0, 1.0 - 0.018 * w, 1.0 - 0.018 * w, w * 2.8, dy),
            _transform_layer(base[5], 222.0, 356.0, 0.0, 1.0, 1.0, 0.0, dy + math.sin(phase * 1.4 + 0.55) * 2.4 * smooth_settle),
        ]
        return out, -120.0, 0.0

    if state_key == "thinking":
        orbit = phase * 0.56
        out = [None] * 6
        for i in range(3):
            b = 1.0 + 0.022 * math.sin(phase * 2.5 + i * 2.094) * smooth_settle
            out[i] = _transform_layer(base[i], 256.0, 256.0, orbit, b, b, 0.0, 0.0)
        node_orbit = -phase * 0.84
        for i in range(3, 5):
            pulse = 1.0 + 0.09 * math.sin(phase * 3.4 + i * math.pi) * smooth_settle
            p1 = _transform_layer(base[i], base[i]["centroid"][0], base[i]["centroid"][1], 0.0, pulse, pulse, 0.0, 0.0)
            out[i] = _transform_layer(p1, 256.0, 256.0, node_orbit, 1.0, 1.0, 0.0, 0.0)
        core_scale = 1.0 + 0.095 * math.sin(phase * 3.3) * smooth_settle
        core_rot = math.sin(phase * 1.65) * 0.16 * smooth_settle
        out[5] = _transform_layer(base[5], 256.0, 256.0, core_rot, core_scale, core_scale, 0.0, 0.0)
        return out, -120.0, 0.0

    if state_key == "hitl":
        clamp = ((0.5 + 0.5 * math.sin(phase * 2.0 - math.pi * 0.5)) ** 4) * smooth_settle
        key_pulse = 1.0 + 0.065 * math.sin(phase * 2.7) * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 128.0, 0.0, 1.0, 1.0, 0.0, clamp * 6.5),
            _transform_layer(base[1], 256.0, 337.0, 0.0, 1.0 - clamp * 0.012, 1.0 - clamp * 0.012, 0.0, 0.0),
            _transform_layer(base[2], 132.0, 334.0, 0.0, 1.0, 1.0, clamp * 5.2, 0.0),
            _transform_layer(base[3], 380.0, 334.0, 0.0, 1.0, 1.0, -clamp * 5.2, 0.0),
            _transform_layer(base[4], 256.0, 256.0, 0.0, 1.0 + clamp * 0.04, 1.0, 0.0, 0.0),
            _transform_layer(base[5], 256.0, 354.0, 0.0, key_pulse, key_pulse, 0.0, 0.0),
        ]
        scan_wave = 0.5 - 0.5 * math.cos(phase * 2.1)
        return out, 222.0 + scan_wave * 218.0, 0.72 * smooth_settle

    lock = (0.5 - 0.5 * math.cos(phase * 2.0)) * smooth_settle
    inset = lock * 7.2
    check_lift = -math.sin(phase * 2.0) * 3.8 * smooth_settle
    check_scale = 1.0 + 0.025 * lock
    out = [
        _transform_layer(base[0], 126.0, 136.0, 0.0, 1.0, 1.0, inset, inset),
        _transform_layer(base[1], 386.0, 136.0, 0.0, 1.0, 1.0, -inset, inset),
        _transform_layer(base[2], 126.0, 376.0, 0.0, 1.0, 1.0, inset, -inset),
        _transform_layer(base[3], 386.0, 376.0, 0.0, 1.0, 1.0, -inset, -inset),
        _transform_layer(base[4], 256.0, 260.0, 0.0, check_scale, check_scale, 0.0, check_lift),
        _transform_layer(base[5], 256.0, 260.0, 0.0, check_scale, check_scale, 0.0, check_lift),
    ]
    return out, -120.0, 0.0


def _layer_to_qpath(layer) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in layer["outer"]]))
    path.closeSubpath()
    if layer["has_hole"] and layer["inner"] is not None:
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in layer["inner"]]))
        path.closeSubpath()
    return path


class StatusOrb(QWidget):
    _ORB_SIZE = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self._ORB_SIZE, self._ORB_SIZE)
        self.rgb = [0, 240, 255]
        self.phase = 0.0
        self.mode = "idle"
        self._tool_mode = "search"
        self._cached_icon = None
        self._cached_icon_key = None
        self._morph_buf = None
        self._morph_buf_key = None

        for key in _MORPH_PATHS:
            _get_state_data(key)

        now = time.perf_counter()
        self._morph_state = "idle"
        self._morphing = False
        self._morph_start = now
        self._morph_duration = MOTION.get("morph_duration_ms", 620) * 0.001
        self._crossfade_speed = 1.0 / max(0.05, MOTION.get("tool_crossfade_ms", 180) * 0.001)
        self._morph_from = None
        self._morph_to = None
        self._morph_has_hole = [False] * 6
        init_cols = MORPH_STATES["idle"]["colors"]
        self._morph_from_cols = [tuple(c) for c in init_cols]
        self._morph_to_cols = [tuple(c) for c in init_cols]
        self._current_colors = [tuple(c) for c in init_cols]
        self._rendered_layers = _get_state_data("idle")
        self._state_entered_at = now
        self._state_phase = 0.0
        self._last_frame_time = now
        self._sheen_phase = 0.0
        self._sheen_x = -560.0
        self._sheen_op = 0.36
        self._scan_y = -120.0
        self._scan_op = 0.0

        self._target_is_morph = True
        self._morph_weight = 1.0

        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.PreciseTimer)
        self._anim_timer.setInterval(MOTION.get("morph_tick_ms", 16))
        self._anim_timer.timeout.connect(self._on_anim_tick)

    def stop_animation(self):
        if self._anim_timer.isActive():
            self._anim_timer.stop()

    def _needs_anim_loop(self) -> bool:
        return self._target_is_morph or self._morph_weight > 0.001 or self._morphing

    def _ensure_timer_running(self):
        if self.isVisible() and self._needs_anim_loop():
            if not self._anim_timer.isActive():
                self._last_frame_time = time.perf_counter()
                self._anim_timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._last_frame_time = time.perf_counter()
        self._ensure_timer_running()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stop_animation()

    def _start_morph(self, target_key: str):
        if target_key not in _MORPH_PATHS:
            return
        if target_key == self._morph_state and not self._morphing:
            return
        now = time.perf_counter()
        if self._morph_weight <= 0.01:
            self._morph_state = target_key
            self._morphing = False
            self._rendered_layers = _get_state_data(target_key)
            self._current_colors = [tuple(c) for c in MORPH_STATES[target_key]["colors"]]
            self._state_entered_at = now
            self._state_phase = 0.0
            self._scan_y = -120.0
            self._scan_op = 0.0
            return

        current_src = self._rendered_layers or _get_state_data(self._morph_state)
        target_data = _get_state_data(target_key)
        from_arr = []
        to_arr = []
        hole_flags = []

        for i in range(6):
            f_layer = current_src[i]
            t_layer = target_data[i]
            f_outer = list(f_layer["outer"])
            t_outer = _align_ring(f_outer, t_layer["outer"])
            needs_hole = bool(f_layer["has_hole"] or t_layer["has_hole"])
            hole_flags.append(needs_hole)

            f_inner = None
            t_inner = None
            if needs_hole:
                f_inner = (
                    list(f_layer["inner"])
                    if f_layer["has_hole"] and f_layer["inner"] is not None
                    else _collapse_to_centroid(f_layer["centroid"][0], f_layer["centroid"][1], _INNER_N)
                )
                if t_layer["has_hole"] and t_layer["inner"] is not None:
                    t_inner = (
                        _align_ring(f_inner, t_layer["inner"])
                        if f_layer["has_hole"] and f_layer["inner"] is not None
                        else list(t_layer["inner"])
                    )
                else:
                    t_inner = _collapse_to_centroid(t_layer["centroid"][0], t_layer["centroid"][1], _INNER_N)

            from_arr.append({
                "outer": f_outer,
                "inner": f_inner,
                "has_hole": needs_hole,
                "centroid": f_layer["centroid"],
            })
            to_arr.append({
                "outer": t_outer,
                "inner": t_inner,
                "has_hole": needs_hole,
                "centroid": t_layer["centroid"],
            })

        self._morph_state = target_key
        self._morph_from = from_arr
        self._morph_to = to_arr
        self._morph_has_hole = hole_flags
        self._morph_from_cols = [tuple(c) for c in self._current_colors]
        self._morph_to_cols = [tuple(c) for c in MORPH_STATES[target_key]["colors"]]
        self._morph_start = now
        self._morphing = True

    def set_state(self, rgb, phase, mode):
        new_rgb = [max(0, min(255, int(c))) for c in rgb]
        self.rgb = new_rgb
        self.phase = phase
        mode_changed = (mode != self.mode)
        self.mode = mode

        morph_key = _MODE_TO_MORPH.get(mode)
        if morph_key is not None:
            self._target_is_morph = True
            if morph_key != self._morph_state:
                self._start_morph(morph_key)
            self._ensure_timer_running()
            if not self._anim_timer.isActive():
                self.update()
        else:
            self._tool_mode = mode
            self._target_is_morph = False
            if self._morph_weight > 0.001:
                self._ensure_timer_running()
            elif mode_changed or not self._anim_timer.isActive():
                self.update()

    def _on_anim_tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_frame_time))
        self._last_frame_time = now

        if self._target_is_morph:
            self._morph_weight = min(1.0, self._morph_weight + dt * self._crossfade_speed)
        else:
            self._morph_weight = max(0.0, self._morph_weight - dt * self._crossfade_speed)

        if self._morph_weight > 0.001 or self._morphing:
            st = MORPH_STATES[self._morph_state]
            self._sheen_phase = (self._sheen_phase + st["sheen_speed"] * dt) % 1.45
            sheen_progress = min(1.0, self._sheen_phase / 0.85)
            self._sheen_x = -560.0 + sheen_progress * 1240.0
            self._sheen_op = st["sheen_opacity"] if self._sheen_phase < 0.85 else 0.0

            if self._morphing:
                elapsed = now - self._morph_start
                global_raw = min(1.0, elapsed / self._morph_duration)
                swirl = math.sin(global_raw * math.pi) * 0.072
                pull = 1.0 - math.sin(global_raw * math.pi) * 0.03
                span = 1.0 - 5.0 * 0.032

                frame_layers = []
                for i in range(6):
                    layer_delay = i * 0.032
                    local_raw = max(0.0, min(1.0, (global_raw - layer_delay) / span))
                    t = _ease_in_out_quint(local_raw)
                    f_l = self._morph_from[i]
                    t_l = self._morph_to[i]
                    sw = swirl * (1.0 if i % 2 == 0 else -0.7)
                    cos_sw = math.cos(sw)
                    sin_sw = math.sin(sw)

                    outer = []
                    fo = f_l["outer"]
                    to = t_l["outer"]
                    for j in range(_OUTER_N):
                        lx = fo[j][0] + (to[j][0] - fo[j][0]) * t
                        ly = fo[j][1] + (to[j][1] - fo[j][1]) * t
                        dx = (lx - 256.0) * pull
                        dy = (ly - 256.0) * pull
                        outer.append((
                            256.0 + dx * cos_sw - dy * sin_sw,
                            256.0 + dx * sin_sw + dy * cos_sw,
                        ))

                    inner = None
                    if self._morph_has_hole[i]:
                        inner = []
                        fi = f_l["inner"]
                        ti = t_l["inner"]
                        for j in range(_INNER_N):
                            lx = fi[j][0] + (ti[j][0] - fi[j][0]) * t
                            ly = fi[j][1] + (ti[j][1] - fi[j][1]) * t
                            dx = (lx - 256.0) * pull
                            dy = (ly - 256.0) * pull
                            inner.append((
                                256.0 + dx * cos_sw - dy * sin_sw,
                                256.0 + dx * sin_sw + dy * cos_sw,
                            ))

                    cx = f_l["centroid"][0] + (t_l["centroid"][0] - f_l["centroid"][0]) * t
                    cy = f_l["centroid"][1] + (t_l["centroid"][1] - f_l["centroid"][1]) * t
                    frame_layers.append({
                        "outer": outer,
                        "inner": inner,
                        "has_hole": self._morph_has_hole[i],
                        "centroid": (cx, cy),
                    })

                color_t = _ease_in_out_quint(global_raw)
                self._current_colors = [
                    _lerp_rgb(self._morph_from_cols[0], self._morph_to_cols[0], color_t),
                    _lerp_rgb(self._morph_from_cols[1], self._morph_to_cols[1], color_t),
                    _lerp_rgb(self._morph_from_cols[2], self._morph_to_cols[2], color_t),
                ]
                self._scan_y = -120.0
                self._scan_op = 0.0

                if global_raw >= 1.0:
                    self._morphing = False
                    self._state_entered_at = now
                    self._state_phase = 0.0
                    self._rendered_layers = _get_state_data(self._morph_state)
                    self._current_colors = [tuple(c) for c in self._morph_to_cols]
                else:
                    self._rendered_layers = frame_layers
            else:
                settle_raw = min(1.0, (now - self._state_entered_at) / 0.360)
                smooth_settle = settle_raw * settle_raw * (3.0 - 2.0 * settle_raw)
                self._state_phase += dt * smooth_settle
                layers, scan_y, scan_op = _animate_state_layers(
                    self._morph_state, self._state_phase, smooth_settle
                )
                self._rendered_layers = layers
                self._current_colors = [tuple(c) for c in st["colors"]]
                self._scan_y = scan_y
                self._scan_op = scan_op

        if not self._target_is_morph and self._morph_weight <= 0.001:
            self._morph_weight = 0.0
            self._morphing = False
            self.stop_animation()

        self.update()

    def _icon_cache_key(self):
        bucket = tuple(int(c / 16) * 16 for c in self.rgb)
        return (self._tool_mode, bucket)

    def _render_tool_icon(self, painter, r, g, b):
        center = QPointF(12.0, 12.0)
        core_pen = QPen(QColor(255, 255, 255, 240), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        accent_pen = QPen(QColor(r, g, b, 255), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        mode = self._tool_mode

        if mode in ("search", "deep_task"):
            painter.setPen(core_pen)
            painter.setBrush(QColor(r, g, b, 85))
            painter.drawEllipse(QPointF(10.8, 10.8), 4.2, 4.2)
            painter.drawLine(QPointF(13.8, 13.8), QPointF(17.2, 17.2))

        elif mode == "terminal":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            path = QPainterPath()
            path.moveTo(7.2, 8.8)
            path.lineTo(11.0, 12.0)
            path.lineTo(7.2, 15.2)
            painter.drawPath(path)
            painter.drawLine(QPointF(12.6, 15.2), QPointF(16.5, 15.2))

        elif mode == "python":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            path = QPainterPath()
            path.moveTo(9.5, 8.5)
            path.lineTo(6.5, 12.0)
            path.lineTo(9.5, 15.5)
            painter.drawPath(path)
            path = QPainterPath()
            path.moveTo(14.5, 8.5)
            path.lineTo(17.5, 12.0)
            path.lineTo(14.5, 15.5)
            painter.drawPath(path)
            painter.drawLine(QPointF(13.0, 9.0), QPointF(11.0, 15.0))

        elif mode == "gui":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(6.2, 6.2, 11.6, 11.6), 3.2, 3.2)
            painter.setBrush(QColor(r, g, b, 255))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(center, 2.3, 2.3)

        elif mode == "memory":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(QPointF(9.0, 9.0), QPointF(15.0, 9.0))
            painter.drawLine(QPointF(9.0, 9.0), QPointF(12.0, 15.5))
            painter.drawLine(QPointF(15.0, 9.0), QPointF(12.0, 15.5))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(r, g, b, 245))
            painter.drawEllipse(QPointF(9.0, 9.0), 2.0, 2.0)
            painter.drawEllipse(QPointF(15.0, 9.0), 2.0, 2.0)
            painter.drawEllipse(QPointF(12.0, 15.5), 2.0, 2.0)

        elif mode == "file_ops":
            painter.setPen(core_pen)
            painter.setBrush(QColor(r, g, b, 85))
            path = QPainterPath()
            path.moveTo(6.5, 9.0)
            path.lineTo(10.5, 9.0)
            path.lineTo(11.5, 10.5)
            path.lineTo(17.5, 10.5)
            path.lineTo(17.5, 16.5)
            path.lineTo(6.5, 16.5)
            path.closeSubpath()
            painter.drawPath(path)

        elif mode == "mobile":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(8.0, 6.0, 8.0, 12.5), 1.8, 1.8)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(r, g, b, 245))
            painter.drawEllipse(QPointF(12.0, 16.0), 0.9, 0.9)

        elif mode == "file_transfer":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(QPointF(7.0, 10.0), QPointF(17.0, 10.0))
            path = QPainterPath()
            path.moveTo(15.0, 8.5)
            path.lineTo(17.0, 10.0)
            path.lineTo(15.0, 11.5)
            painter.drawPath(path)
            painter.drawLine(QPointF(17.0, 14.0), QPointF(7.0, 14.0))
            path = QPainterPath()
            path.moveTo(9.0, 12.5)
            path.lineTo(7.0, 14.0)
            path.lineTo(9.0, 15.5)
            painter.drawPath(path)

        elif mode == "image_gen":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(6.5, 7.5, 11.0, 9.5), 1.5, 1.5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(r, g, b, 245))
            painter.drawEllipse(QPointF(9.5, 10.5), 1.1, 1.1)
            path = QPainterPath()
            path.moveTo(7.0, 16.0)
            path.lineTo(11.0, 12.5)
            path.lineTo(13.5, 14.5)
            path.lineTo(15.0, 13.0)
            path.lineTo(17.0, 16.0)
            path.closeSubpath()
            painter.drawPath(path)

        elif mode == "clipboard":
            painter.setPen(core_pen)
            painter.setBrush(QColor(r, g, b, 85))
            painter.drawRoundedRect(QRectF(7.0, 8.0, 10.0, 10.0), 1.8, 1.8)
            painter.setBrush(QColor(r, g, b, 245))
            painter.drawRoundedRect(QRectF(9.5, 6.5, 5.0, 2.5), 1.0, 1.0)
            painter.setPen(QPen(QColor(255, 255, 255, 200), 1.0))
            painter.drawLine(QPointF(9.0, 11.5), QPointF(15.0, 11.5))
            painter.drawLine(QPointF(9.0, 14.0), QPointF(15.0, 14.0))

        elif mode == "calendar":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(6.5, 8.0, 11.0, 9.5), 1.5, 1.5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(r, g, b, 245))
            painter.drawRect(QRectF(6.5, 8.0, 11.0, 2.5))
            painter.drawEllipse(QPointF(9.5, 13.0), 0.8, 0.8)
            painter.drawEllipse(QPointF(12.0, 13.0), 0.8, 0.8)
            painter.drawEllipse(QPointF(14.5, 13.0), 0.8, 0.8)
            painter.drawEllipse(QPointF(9.5, 15.5), 0.8, 0.8)
            painter.drawEllipse(QPointF(12.0, 15.5), 0.8, 0.8)
            painter.drawEllipse(QPointF(14.5, 15.5), 0.8, 0.8)
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(QPointF(9.0, 6.5), QPointF(9.0, 8.0))
            painter.drawLine(QPointF(15.0, 6.5), QPointF(15.0, 8.0))

        elif mode == "workspace":
            painter.setPen(core_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(6.0, 7.0, 12.0, 9.0), 1.5, 1.5)
            painter.drawLine(QPointF(12.0, 16.0), QPointF(12.0, 17.5))
            painter.drawLine(QPointF(9.0, 17.5), QPointF(15.0, 17.5))

        elif mode in ("communication", "confirm_whatsapp", "confirm_telegram", "confirm_email"):
            painter.setPen(core_pen)
            painter.setBrush(QColor(r, g, b, 95))
            painter.drawRoundedRect(QRectF(6.0, 7.3, 12.0, 9.4), 2.5, 2.5)
            path = QPainterPath()
            path.moveTo(6.8, 8.3)
            path.lineTo(12.0, 12.1)
            path.lineTo(17.2, 8.3)
            painter.drawPath(path)

        else:
            painter.setPen(accent_pen)
            painter.setBrush(QColor(r, g, b, 235))
            painter.drawEllipse(center, 4.2, 4.2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 195))
            painter.drawEllipse(QPointF(10.7, 10.7), 1.4, 1.4)

    def _ensure_morph_buffer(self, dpr: float):
        w = self.width()
        h = self.height()
        key = (w, h, dpr)
        if self._morph_buf is None or self._morph_buf_key != key:
            px_w = max(1, int(round(w * dpr)))
            px_h = max(1, int(round(h * dpr)))
            buf = QPixmap(px_w, px_h)
            buf.setDevicePixelRatio(dpr)
            self._morph_buf = buf
            self._morph_buf_key = key
        self._morph_buf.fill(Qt.transparent)
        return self._morph_buf

    def _paint_morph_logo(self, target_painter: QPainter, opacity: float):
        dpr = self.devicePixelRatioF()
        buf = self._ensure_morph_buffer(dpr)
        bp = QPainter(buf)
        bp.setRenderHint(QPainter.Antialiasing, True)

        scale_f = min(self.width(), self.height()) / 512.0
        bp.scale(scale_f, scale_f)

        c0, c1, c2 = self._current_colors
        q0 = QColor(max(0, min(255, int(round(c0[0])))), max(0, min(255, int(round(c0[1])))), max(0, min(255, int(round(c0[2])))))
        q1 = QColor(max(0, min(255, int(round(c1[0])))), max(0, min(255, int(round(c1[1])))), max(0, min(255, int(round(c1[2])))))
        q2 = QColor(max(0, min(255, int(round(c2[0])))), max(0, min(255, int(round(c2[1])))), max(0, min(255, int(round(c2[2])))))

        g1 = QLinearGradient(16.0, 16.0, 496.0, 496.0)
        g1.setColorAt(0.0, q0)
        g1.setColorAt(0.52, q1)
        g1.setColorAt(1.0, q2)

        g2 = QLinearGradient(496.0, 16.0, 16.0, 496.0)
        g2.setColorAt(0.0, q2)
        g2.setColorAt(0.52, q1)
        g2.setColorAt(1.0, q0)

        stroke_pen = QPen(QColor(6, 8, 18, 150), 3.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        bp.setPen(stroke_pen)

        for idx, layer in enumerate(self._rendered_layers):
            bp.setBrush(g1 if idx % 2 == 0 else g2)
            bp.drawPath(_layer_to_qpath(layer))

        bp.setCompositionMode(QPainter.CompositionMode_SourceAtop)
        bp.setPen(Qt.NoPen)

        if self._sheen_op > 0.001:
            bp.save()
            bp.translate(self._sheen_x, 0.0)
            bp.translate(256.0, 256.0)
            bp.rotate(28.0)
            bp.translate(-256.0, -256.0)
            sheen_grad = QLinearGradient(-160.0, 0.0, 10.0, 0.0)
            peak_a = max(0, min(255, int(round(255.0 * 0.78 * self._sheen_op))))
            sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            sheen_grad.setColorAt(0.5, QColor(255, 255, 255, peak_a))
            sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            bp.setBrush(sheen_grad)
            bp.drawRect(QRectF(-160.0, -90.0, 170.0, 700.0))
            bp.restore()

        if self._scan_op > 0.001:
            scan_grad = QLinearGradient(0.0, self._scan_y, 0.0, self._scan_y + 14.0)
            scan_a = max(0, min(255, int(round(255.0 * 0.90 * self._scan_op))))
            scan_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            scan_grad.setColorAt(0.5, QColor(255, 255, 255, scan_a))
            scan_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            bp.setBrush(scan_grad)
            bp.drawRect(QRectF(90.0, self._scan_y, 332.0, 14.0))

        bp.end()

        target_painter.save()
        target_painter.setOpacity(opacity)
        if opacity < 0.999:
            s = 0.88 + 0.12 * opacity
            cx = self.width() * 0.5
            cy = self.height() * 0.5
            target_painter.translate(cx, cy)
            target_painter.scale(s, s)
            target_painter.translate(-cx, -cy)
        target_painter.drawPixmap(0, 0, buf)
        target_painter.restore()

    def _paint_tool_badge(self, painter: QPainter, opacity: float):
        r, g, b = [max(0, min(255, int(c))) for c in self.rgb]
        pulse = (math.sin(self.phase * 2.2) + 1.0) * 0.5
        w = self.width()
        h = self.height()
        cx = w * 0.5
        cy = h * 0.5
        scale_f = min(w, h) / 24.0

        painter.save()
        painter.setOpacity(opacity)
        if opacity < 0.999:
            s = 0.86 + 0.14 * opacity
            painter.translate(cx, cy)
            painter.scale(s, s)
            painter.translate(-cx, -cy)

        center = QPointF(cx, cy)
        halo_radius = (8.0 + pulse * 3.4) * scale_f
        halo = QRadialGradient(center, halo_radius)
        halo.setColorAt(0.0, QColor(r, g, b, int(120 + pulse * 70)))
        halo.setColorAt(0.65, QColor(r, g, b, int(38 + pulse * 25)))
        halo.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, halo_radius, halo_radius)

        dpr = self.devicePixelRatioF()
        key = (self._icon_cache_key(), w, h, dpr)
        if key != self._cached_icon_key or self._cached_icon is None:
            px_w = max(1, int(round(w * dpr)))
            px_h = max(1, int(round(h * dpr)))
            pixmap = QPixmap(px_w, px_h)
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.transparent)
            p = QPainter(pixmap)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.scale(scale_f, scale_f)
            self._render_tool_icon(p, r, g, b)
            p.end()
            self._cached_icon = pixmap
            self._cached_icon_key = key

        painter.drawPixmap(0, 0, self._cached_icon)
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        tool_alpha = 1.0 - self._morph_weight
        if tool_alpha > 0.005:
            self._paint_tool_badge(painter, tool_alpha)
        if self._morph_weight > 0.005:
            self._paint_morph_logo(painter, self._morph_weight)

        painter.end()