import math
import re
import time

from PyQt5.QtCore import Qt, QPointF, QRectF, QTimer
from PyQt5.QtWidgets import QWidget
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QColor,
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
    "search": (
        "M224 80 C300 80 362 142 362 218 C362 294 300 356 224 356 C148 356 86 294 86 218 C86 142 148 80 224 80 Z M224 126 C173 126 132 167 132 218 C132 269 173 310 224 310 C275 310 316 269 316 218 C316 167 275 126 224 126 Z",
        "M316 294 L354 314 L452 412 L422 452 L386 446 L296 356 L300 318 Z",
        "M156 194 C166 158 196 140 232 142 L236 164 C208 164 186 178 178 204 Z",
        "M224 180 L262 218 L224 256 L186 218 Z",
        "M262 46 C332 54 390 108 402 178 L378 184 C368 124 320 78 260 70 Z",
        "M366 346 L426 406 L410 422 L350 362 Z",
    ),
    "deep_task": (
        "M172 52 L340 52 L460 172 L460 340 L340 460 L172 460 L52 340 L52 172 Z M192 94 L94 192 L94 320 L192 418 L320 418 L418 320 L418 192 L320 94 Z",
        "M176 118 L256 178 L336 118 L354 148 L256 220 L158 148 Z",
        "M176 394 L256 334 L336 394 L354 364 L256 292 L158 364 Z",
        "M114 214 L190 256 L114 298 L138 256 Z",
        "M398 214 L322 256 L398 298 L374 256 Z",
        "M256 212 L300 256 L256 300 L212 256 Z",
    ),
    "terminal": (
        "M72 82 L440 82 L466 108 L466 404 L440 430 L72 430 L46 404 L46 108 Z M86 154 L86 390 L426 390 L426 154 Z",
        "M86 108 L296 108 L280 132 L86 132 Z",
        "M320 108 L426 108 L426 132 L304 132 Z",
        "M130 190 L166 190 L246 268 L210 268 Z",
        "M210 268 L246 268 L166 346 L130 346 Z",
        "M268 318 L384 318 L384 348 L268 348 Z",
    ),
    "python": (
        "M194 142 L222 168 L126 256 L222 344 L194 370 L68 256 Z",
        "M318 142 L444 256 L318 370 L290 344 L386 256 L290 168 Z",
        "M278 106 L318 106 L234 406 L194 406 Z",
        "M164 66 L348 66 L330 92 L182 92 Z",
        "M182 420 L330 420 L348 446 L164 446 Z",
        "M256 220 L292 256 L256 292 L220 256 Z",
    ),
    "gui": (
        "M68 92 L444 92 L468 116 L468 358 L444 382 L68 382 L44 358 L44 116 Z M84 132 L84 342 L428 342 L428 132 Z",
        "M172 402 L340 402 L364 434 L148 434 Z",
        "M112 206 L112 154 L164 154 L164 176 L134 176 L134 206 Z",
        "M348 296 L378 296 L378 266 L400 266 L400 318 L348 318 Z",
        "M252 224 L344 268 L298 282 L284 328 Z",
        "M228 180 L260 212 L228 244 L196 212 Z",
    ),
    "memory": (
        "M222 148 L250 164 L156 338 L128 322 Z",
        "M262 164 L290 148 L384 322 L356 338 Z",
        "M166 352 L346 352 L346 384 L166 384 Z",
        "M256 52 L313 85 L313 151 L256 184 L199 151 L199 85 Z M256 90 L232 104 L232 132 L256 146 L280 132 L280 104 Z",
        "M122 302 L179 335 L179 401 L122 434 L65 401 L65 335 Z M122 340 L98 354 L98 382 L122 396 L146 382 L146 354 Z",
        "M390 302 L447 335 L447 401 L390 434 L333 401 L333 335 Z M390 340 L366 354 L366 382 L390 396 L414 382 L414 354 Z",
    ),
    "file_ops": (
        "M64 102 L212 102 L254 150 L446 150 L446 186 L64 186 Z",
        "M276 118 L416 118 L432 134 L432 186 L262 186 Z",
        "M54 196 L458 196 L444 412 L418 438 L94 438 L68 412 Z M104 238 L104 394 L408 394 L408 238 Z",
        "M130 264 L318 264 L302 292 L130 292 Z",
        "M130 314 L382 314 L366 342 L130 342 Z",
        "M358 250 L386 278 L358 306 L330 278 Z",
    ),
    "mobile": (
        "M162 56 L350 56 L374 80 L374 432 L350 456 L162 456 L138 432 L138 80 Z M172 104 L172 396 L340 396 L340 104 Z",
        "M218 74 L294 74 L294 90 L218 90 Z",
        "M212 414 L300 414 L300 432 L212 432 Z",
        "M106 168 C70 218 70 294 106 344 L80 362 C36 300 36 212 80 150 Z",
        "M406 168 C442 218 442 294 406 344 L432 362 C476 300 476 212 432 150 Z",
        "M256 196 L306 246 L256 296 L206 246 Z",
    ),
    "file_transfer": (
        "M72 162 L322 162 L322 204 L94 204 Z",
        "M306 106 L444 183 L306 260 L334 183 Z",
        "M190 308 L440 308 L418 350 L190 350 Z",
        "M206 252 L68 329 L206 406 L178 329 Z",
        "M72 114 L188 114 L170 140 L72 140 Z",
        "M342 372 L440 372 L440 398 L324 398 Z",
    ),
    "image_gen": (
        "M56 76 L456 76 L472 92 L472 420 L456 436 L56 436 L40 420 L40 92 Z M78 114 L78 398 L434 398 L434 114 Z",
        "M226 376 L332 232 L416 376 Z",
        "M96 376 L210 198 L326 376 Z",
        "M364 140 C392 140 414 162 414 190 C414 218 392 240 364 240 C336 240 314 218 314 190 C314 162 336 140 364 140 Z",
        "M152 132 L166 166 L200 180 L166 194 L152 228 L138 194 L104 180 L138 166 Z",
        "M136 452 L376 452 L362 474 L150 474 Z",
    ),
    "clipboard": (
        "M98 100 L414 100 L434 120 L434 442 L414 464 L98 464 L78 442 L78 120 Z M118 156 L118 424 L394 424 L394 156 Z",
        "M186 46 L326 46 L348 68 L348 134 L164 134 L164 68 Z",
        "M218 76 L294 76 L294 98 L218 98 Z",
        "M148 202 L364 202 L352 232 L148 232 Z",
        "M148 272 L364 272 L352 302 L148 302 Z",
        "M148 342 L288 342 L276 372 L148 372 Z",
    ),
    "calendar": (
        "M64 102 L448 102 L466 120 L466 434 L448 456 L64 456 L46 434 L46 120 Z M84 194 L84 418 L428 418 L428 194 Z",
        "M144 52 L188 52 L188 142 L144 142 Z",
        "M112 220 L246 220 L246 294 L112 294 Z",
        "M324 52 L368 52 L368 142 L324 142 Z",
        "M112 318 L246 318 L234 388 L112 388 Z",
        "M296 220 L378 220 L400 242 L400 366 L378 388 L296 388 L274 366 L274 242 Z",
    ),
    "workspace": (
        "M54 74 L458 74 L476 92 L476 336 L458 354 L54 354 L36 336 L36 92 Z M72 110 L72 318 L440 318 L440 110 Z",
        "M218 354 L294 354 L306 414 L206 414 Z",
        "M136 414 L376 414 L394 446 L118 446 Z",
        "M96 134 L184 134 L184 294 L96 294 Z",
        "M206 134 L416 134 L416 230 L206 230 Z",
        "M206 250 L416 250 L416 294 L206 294 Z",
    ),
    "communication": (
        "M48 136 L216 260 L48 384 Z",
        "M464 136 L464 384 L296 260 Z",
        "M66 402 L226 282 L286 282 L446 402 Z",
        "M58 112 L454 112 L256 266 Z",
        "M256 218 L302 264 L256 310 L210 264 Z",
        "M184 78 L256 40 L328 78 L308 98 L256 70 L204 98 Z",
    ),
}

_MODE_TO_MORPH = {
    "": "idle",
    "idle": "idle",
    "thinking": "thinking",
    "hitl": "hitl",
    "done": "verified",
    "verified": "verified",
    "search": "search",
    "deep_task": "deep_task",
    "terminal": "terminal",
    "python": "python",
    "gui": "gui",
    "memory": "memory",
    "file_ops": "file_ops",
    "mobile": "mobile",
    "file_transfer": "file_transfer",
    "image_gen": "image_gen",
    "clipboard": "clipboard",
    "calendar": "calendar",
    "workspace": "workspace",
    "communication": "communication",
    "confirm_whatsapp": "communication",
    "confirm_telegram": "communication",
    "confirm_email": "communication",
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

    if state_key == "verified":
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

    if state_key == "search":
        pan_x = math.sin(phase * 1.9) * 5.2 * smooth_settle
        pan_y = math.cos(phase * 1.45) * 4.2 * smooth_settle
        tilt = math.sin(phase * 1.9) * 0.045 * smooth_settle
        focus_sc = 1.0 + 0.14 * math.sin(phase * 3.4) * smooth_settle
        arc_rot = math.sin(phase * 2.2) * 0.36 * smooth_settle
        arc_sc = 1.0 + 0.03 * math.sin(phase * 2.2) * smooth_settle
        out = [
            _transform_layer(base[0], 224.0, 218.0, tilt, 1.0, 1.0, pan_x, pan_y),
            _transform_layer(base[1], 224.0, 218.0, tilt, 1.0, 1.0, pan_x, pan_y),
            _transform_layer(base[2], 224.0, 218.0, tilt + math.sin(phase * 2.6) * 0.12 * smooth_settle, 1.0, 1.0, pan_x, pan_y),
            _transform_layer(base[3], 224.0, 218.0, phase * 1.2 * smooth_settle, focus_sc, focus_sc, pan_x, pan_y),
            _transform_layer(base[4], 224.0, 218.0, arc_rot, arc_sc, arc_sc, pan_x, pan_y),
            _transform_layer(base[5], 224.0, 218.0, tilt, 1.0, 1.0, pan_x, pan_y),
        ]
        scan_wave = 0.5 - 0.5 * math.cos(phase * 2.4)
        return out, 118.0 + scan_wave * 196.0, 0.48 * smooth_settle

    if state_key == "deep_task":
        oct_rot = phase * 0.34
        pulse = (0.5 - 0.5 * math.cos(phase * 3.2)) * smooth_settle
        pull = pulse * 10.5
        core_sc = 1.0 + 0.16 * math.sin(phase * 3.2) * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 256.0, oct_rot, 1.0 + pulse * 0.025, 1.0 + pulse * 0.025, 0.0, 0.0),
            _transform_layer(base[1], 256.0, 168.0, 0.0, 1.0, 1.0, 0.0, pull),
            _transform_layer(base[2], 256.0, 344.0, 0.0, 1.0, 1.0, 0.0, -pull),
            _transform_layer(base[3], 152.0, 256.0, 0.0, 1.0, 1.0, pull * 0.9, 0.0),
            _transform_layer(base[4], 360.0, 256.0, 0.0, 1.0, 1.0, -pull * 0.9, 0.0),
            _transform_layer(base[5], 256.0, 256.0, -phase * 1.15 * smooth_settle, core_sc, core_sc, 0.0, 0.0),
        ]
        scan_wave = 0.5 - 0.5 * math.cos(phase * 3.4)
        return out, 88.0 + scan_wave * 336.0, 0.68 * smooth_settle

    if state_key == "terminal":
        beat = ((0.5 + 0.5 * math.sin(phase * 4.4)) ** 2) * smooth_settle
        blink = 0.5 + 0.5 * math.sin(phase * 5.6)
        cursor_sx = 1.0 - (1.0 - (0.28 + 0.72 * (blink ** 3))) * smooth_settle
        dy = math.sin(phase * 1.5) * 3.2 * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 256.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[1], 190.0, 120.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[2], 365.0, 120.0, 0.0, 1.0 + 0.06 * beat, 1.0, 0.0, dy),
            _transform_layer(base[3], 188.0, 268.0, 0.0, 1.0, 1.0, beat * 6.5, dy),
            _transform_layer(base[4], 188.0, 268.0, 0.0, 1.0, 1.0, beat * 6.5, dy),
            _transform_layer(base[5], 268.0, 333.0, 0.0, cursor_sx, 1.0, 0.0, dy),
        ]
        return out, -120.0, 0.0

    if state_key == "python":
        spread = math.sin(phase * 2.7) * 8.5 * smooth_settle
        slash_tilt = math.sin(phase * 2.7) * 0.065 * smooth_settle
        rail_slide = math.sin(phase * 2.1) * 10.0 * smooth_settle
        core_sc = 1.0 + 0.14 * math.sin(phase * 3.6) * smooth_settle
        out = [
            _transform_layer(base[0], 148.0, 256.0, 0.0, 1.0, 1.0, -spread, 0.0),
            _transform_layer(base[1], 364.0, 256.0, 0.0, 1.0, 1.0, spread, 0.0),
            _transform_layer(base[2], 256.0, 256.0, slash_tilt, 1.0, 1.0, 0.0, 0.0),
            _transform_layer(base[3], 256.0, 79.0, 0.0, 1.0, 1.0, rail_slide, 0.0),
            _transform_layer(base[4], 256.0, 433.0, 0.0, 1.0, 1.0, -rail_slide, 0.0),
            _transform_layer(base[5], 256.0, 256.0, phase * 0.9 * smooth_settle, core_sc, core_sc, 0.0, 0.0),
        ]
        return out, -120.0, 0.0

    if state_key == "gui":
        tap = ((0.5 + 0.5 * math.sin(phase * 3.1 - math.pi * 0.5)) ** 4) * smooth_settle
        glide_x = math.sin(phase * 1.55) * 12.0 * smooth_settle - tap * 8.0
        glide_y = math.cos(phase * 1.55) * 8.0 * smooth_settle - tap * 8.0
        brk_inset = tap * 7.5
        tgt_sc = 1.0 + tap * 0.22
        out = [
            _transform_layer(base[0], 256.0, 237.0, 0.0, 1.0, 1.0, 0.0, 0.0),
            _transform_layer(base[1], 256.0, 418.0, 0.0, 1.0 + tap * 0.03, 1.0, 0.0, 0.0),
            _transform_layer(base[2], 138.0, 180.0, 0.0, 1.0, 1.0, brk_inset, brk_inset),
            _transform_layer(base[3], 374.0, 292.0, 0.0, 1.0, 1.0, -brk_inset, -brk_inset),
            _transform_layer(base[4], 290.0, 272.0, -tap * 0.08, 1.0 - tap * 0.07, 1.0 - tap * 0.07, glide_x, glide_y),
            _transform_layer(base[5], 228.0, 212.0, tap * 0.35, tgt_sc, tgt_sc, 0.0, 0.0),
        ]
        scan_wave = 0.5 - 0.5 * math.cos(phase * 2.5)
        return out, 132.0 + scan_wave * 204.0, 0.66 * smooth_settle

    if state_key == "memory":
        p0 = 0.5 + 0.5 * math.sin(phase * 2.8)
        p1 = 0.5 + 0.5 * math.sin(phase * 2.8 - 2.094)
        p2 = 0.5 + 0.5 * math.sin(phase * 2.8 - 4.188)
        drift = math.sin(phase * 1.4) * 4.0 * smooth_settle
        out = [
            _transform_layer(base[0], 189.0, 243.0, 0.0, 1.0 + 0.05 * p0 * smooth_settle, 1.0, 0.0, drift * 0.5),
            _transform_layer(base[1], 323.0, 243.0, 0.0, 1.0 + 0.05 * p2 * smooth_settle, 1.0, 0.0, drift * 0.5),
            _transform_layer(base[2], 256.0, 368.0, 0.0, 1.0, 1.0 + 0.08 * p1 * smooth_settle, 0.0, drift * 0.5),
            _transform_layer(base[3], 256.0, 118.0, math.sin(phase * 1.4) * 0.08 * smooth_settle, 1.0 + 0.09 * p0 * smooth_settle, 1.0 + 0.09 * p0 * smooth_settle, 0.0, -p0 * 5.5 * smooth_settle),
            _transform_layer(base[4], 122.0, 368.0, math.sin(phase * 1.4 + 2.1) * 0.08 * smooth_settle, 1.0 + 0.09 * p1 * smooth_settle, 1.0 + 0.09 * p1 * smooth_settle, -p1 * 4.5 * smooth_settle, p1 * 3.5 * smooth_settle),
            _transform_layer(base[5], 390.0, 368.0, math.sin(phase * 1.4 + 4.2) * 0.08 * smooth_settle, 1.0 + 0.09 * p2 * smooth_settle, 1.0 + 0.09 * p2 * smooth_settle, p2 * 4.5 * smooth_settle, p2 * 3.5 * smooth_settle),
        ]
        return out, -120.0, 0.0

    if state_key == "file_ops":
        peek = -math.sin(phase * 2.5) * 9.5 * smooth_settle
        dy = math.sin(phase * 1.5) * 3.2 * smooth_settle
        b1 = math.sin(phase * 3.2) * 6.5 * smooth_settle
        b2 = math.sin(phase * 3.2 - 0.9) * 6.5 * smooth_settle
        badge_sc = 1.0 + 0.12 * math.sin(phase * 3.2) * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 144.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[1], 346.0, 152.0, 0.0, 1.0, 1.0, 0.0, dy + peek),
            _transform_layer(base[2], 256.0, 317.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[3], 224.0, 278.0, 0.0, 1.0 + 0.03 * math.sin(phase * 3.2) * smooth_settle, 1.0, b1, dy),
            _transform_layer(base[4], 256.0, 328.0, 0.0, 1.0 + 0.03 * math.sin(phase * 3.2 - 0.9) * smooth_settle, 1.0, b2, dy),
            _transform_layer(base[5], 358.0, 278.0, phase * 1.1 * smooth_settle, badge_sc, badge_sc, 0.0, dy),
        ]
        return out, -120.0, 0.0

    if state_key == "mobile":
        ping = (0.5 - 0.5 * math.cos(phase * 3.0)) * smooth_settle
        dy = math.sin(phase * 1.7) * 4.2 * smooth_settle
        core_sc = 1.0 + 0.14 * math.sin(phase * 3.0) * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 256.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[1], 256.0, 82.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[2], 256.0, 423.0, 0.0, 1.0 + 0.08 * ping, 1.0, 0.0, dy),
            _transform_layer(base[3], 80.0, 256.0, 0.0, 1.0 + 0.06 * ping, 1.0 + 0.06 * ping, -ping * 11.0, dy),
            _transform_layer(base[4], 432.0, 256.0, 0.0, 1.0 + 0.06 * ping, 1.0 + 0.06 * ping, ping * 11.0, dy),
            _transform_layer(base[5], 256.0, 246.0, math.sin(phase * 1.5) * 0.22 * smooth_settle, core_sc, core_sc, 0.0, dy),
        ]
        scan_wave = 0.5 - 0.5 * math.cos(phase * 2.2)
        return out, 112.0 + scan_wave * 276.0, 0.48 * smooth_settle

    if state_key == "file_transfer":
        surge = math.sin(phase * 4.2) * 14.0 * smooth_settle
        pkt = (math.sin(phase * 4.2 - 0.65) + 0.3 * math.sin(phase * 8.4)) * 18.0 * smooth_settle
        stretch = 1.0 + abs(math.sin(phase * 4.2)) * 0.04 * smooth_settle
        out = [
            _transform_layer(base[0], 197.0, 183.0, 0.0, stretch, 1.0, surge, 0.0),
            _transform_layer(base[1], 375.0, 183.0, 0.0, 1.0, 1.0, surge * 1.25, 0.0),
            _transform_layer(base[2], 315.0, 329.0, 0.0, stretch, 1.0, -surge, 0.0),
            _transform_layer(base[3], 137.0, 329.0, 0.0, 1.0, 1.0, -surge * 1.25, 0.0),
            _transform_layer(base[4], 130.0, 127.0, 0.0, 1.0, 1.0, pkt, 0.0),
            _transform_layer(base[5], 382.0, 385.0, 0.0, 1.0, 1.0, -pkt, 0.0),
        ]
        return out, -120.0, 0.0

    if state_key == "image_gen":
        dy = math.sin(phase * 1.6) * 3.6 * smooth_settle
        star_sc = 1.0 + 0.22 * math.sin(phase * 3.8) * smooth_settle
        star_rot = phase * 0.85 * smooth_settle
        sun_sc = 1.0 + 0.08 * math.sin(phase * 2.2) * smooth_settle
        ridge1 = math.sin(phase * 1.9) * 5.0 * smooth_settle
        ridge2 = -math.sin(phase * 1.9) * 4.0 * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 256.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[1], 321.0, 304.0, 0.0, 1.0, 1.0, ridge1, dy),
            _transform_layer(base[2], 211.0, 287.0, 0.0, 1.0, 1.0, ridge2, dy),
            _transform_layer(base[3], 364.0, 190.0, 0.0, sun_sc, sun_sc, 0.0, dy - math.sin(phase * 2.2) * 3.5 * smooth_settle),
            _transform_layer(base[4], 152.0, 180.0, star_rot, star_sc, star_sc, 0.0, dy),
            _transform_layer(base[5], 256.0, 463.0, 0.0, 1.0 + 0.05 * math.sin(phase * 2.2) * smooth_settle, 1.0, 0.0, dy),
        ]
        return out, -120.0, 0.0

    if state_key == "clipboard":
        latch = ((0.5 + 0.5 * math.sin(phase * 2.4 - math.pi * 0.5)) ** 3) * smooth_settle
        dy = math.sin(phase * 1.5) * 3.0 * smooth_settle
        l1 = math.sin(phase * 3.1) * 7.0 * smooth_settle
        l2 = math.sin(phase * 3.1 - 0.85) * 7.0 * smooth_settle
        l3 = math.sin(phase * 3.1 - 1.7) * 7.0 * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 282.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[1], 256.0, 90.0, 0.0, 1.0, 1.0, 0.0, dy + latch * 6.0),
            _transform_layer(base[2], 256.0, 87.0, 0.0, 1.0 + 0.06 * latch, 1.0, 0.0, dy + latch * 6.0),
            _transform_layer(base[3], 256.0, 217.0, 0.0, 1.0, 1.0, l1, dy),
            _transform_layer(base[4], 256.0, 287.0, 0.0, 1.0, 1.0, l2, dy),
            _transform_layer(base[5], 218.0, 357.0, 0.0, 1.0, 1.0, l3, dy),
        ]
        scan_wave = 0.5 - 0.5 * math.cos(phase * 2.2)
        return out, 162.0 + scan_wave * 252.0, 0.56 * smooth_settle

    if state_key == "calendar":
        dy = math.sin(phase * 1.6) * 3.4 * smooth_settle
        peg_bob = math.sin(phase * 3.0) * 4.5 * smooth_settle
        ev_pulse = 1.0 + 0.08 * math.sin(phase * 3.2) * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 279.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[1], 166.0, 97.0, 0.0, 1.0, 1.0, 0.0, dy - peg_bob),
            _transform_layer(base[2], 179.0, 257.0, 0.0, 1.0 + 0.03 * math.sin(phase * 2.6) * smooth_settle, 1.0 + 0.03 * math.sin(phase * 2.6) * smooth_settle, 0.0, dy),
            _transform_layer(base[3], 346.0, 97.0, 0.0, 1.0, 1.0, 0.0, dy + peg_bob),
            _transform_layer(base[4], 179.0, 353.0, 0.0, 1.0 + 0.03 * math.sin(phase * 2.6 + 1.2) * smooth_settle, 1.0, 0.0, dy),
            _transform_layer(base[5], 337.0, 304.0, math.sin(phase * 1.6) * 0.03 * smooth_settle, ev_pulse, ev_pulse, 0.0, dy),
        ]
        return out, -120.0, 0.0

    if state_key == "workspace":
        dy = math.sin(phase * 1.5) * 3.4 * smooth_settle
        side_shift = math.sin(phase * 2.4) * 4.5 * smooth_settle
        win_sc = 1.0 + 0.045 * math.sin(phase * 2.8) * smooth_settle
        dock_sx = 1.0 + 0.05 * math.sin(phase * 2.8 + math.pi) * smooth_settle
        out = [
            _transform_layer(base[0], 256.0, 214.0, 0.0, 1.0, 1.0, 0.0, dy),
            _transform_layer(base[1], 256.0, 384.0, 0.0, 1.0, 1.0, 0.0, dy * 0.5),
            _transform_layer(base[2], 256.0, 430.0, 0.0, 1.0, 1.0, 0.0, 0.0),
            _transform_layer(base[3], 140.0, 214.0, 0.0, 1.0, 1.0, side_shift, dy),
            _transform_layer(base[4], 311.0, 182.0, 0.0, win_sc, win_sc, 0.0, dy),
            _transform_layer(base[5], 311.0, 272.0, 0.0, dock_sx, 1.0, 0.0, dy),
        ]
        return out, -120.0, 0.0

    send_wave = (0.5 - 0.5 * math.cos(phase * 3.0)) * smooth_settle
    dy = math.sin(phase * 1.7) * 3.8 * smooth_settle
    seal_sc = 1.0 + 0.14 * math.sin(phase * 3.0) * smooth_settle
    out = [
        _transform_layer(base[0], 132.0, 260.0, 0.0, 1.0, 1.0, -send_wave * 4.5, dy),
        _transform_layer(base[1], 380.0, 260.0, 0.0, 1.0, 1.0, send_wave * 4.5, dy),
        _transform_layer(base[2], 256.0, 342.0, 0.0, 1.0, 1.0, 0.0, dy + send_wave * 3.5),
        _transform_layer(base[3], 256.0, 189.0, 0.0, 1.0, 1.0 - send_wave * 0.07, 0.0, dy - send_wave * 5.0),
        _transform_layer(base[4], 256.0, 264.0, math.sin(phase * 1.5) * 0.12 * smooth_settle, seal_sc, seal_sc, 0.0, dy),
        _transform_layer(base[5], 256.0, 69.0, 0.0, 1.0 + send_wave * 0.08, 1.0 + send_wave * 0.08, 0.0, dy - send_wave * 14.0),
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
        self._morph_buf = None
        self._morph_buf_key = None

        for key in _MORPH_PATHS:
            _get_state_data(key)

        now = time.perf_counter()
        self._morph_state = "idle"
        self._morphing = False
        self._morph_start = now
        self._morph_duration = MOTION.get("morph_duration_ms", 620) * 0.001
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

        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.PreciseTimer)
        self._anim_timer.setInterval(MOTION.get("morph_tick_ms", 16))
        self._anim_timer.timeout.connect(self._on_anim_tick)

    def stop_animation(self):
        if self._anim_timer.isActive():
            self._anim_timer.stop()

    def _ensure_timer_running(self):
        if self.isVisible() and not self._anim_timer.isActive():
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
        self.rgb = [max(0, min(255, int(c))) for c in rgb]
        self.phase = phase
        self.mode = mode

        morph_key = _MODE_TO_MORPH.get(mode, "thinking")
        if morph_key != self._morph_state:
            self._start_morph(morph_key)
        self._ensure_timer_running()

    def _on_anim_tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_frame_time))
        self._last_frame_time = now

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

        self.update()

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

    def paintEvent(self, event):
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
            bp.drawRect(QRectF(40.0, self._scan_y, 432.0, 14.0))

        bp.end()

        painter = QPainter(self)
        painter.drawPixmap(0, 0, buf)
        painter.end()