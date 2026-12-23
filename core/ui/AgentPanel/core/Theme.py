ACCENT_PALETTE = {
    "search": [0, 229, 255],
    "deep_task": [255, 45, 85],
    "python": [56, 189, 248],
    "thinking": [191, 90, 242],
    "workspace": [56, 189, 248],
    "communication": [16, 185, 129],
    "confirm_whatsapp": [37, 211, 102],
    "confirm_telegram": [0, 152, 234],
    "confirm_email": [255, 159, 10],
    "gui": [245, 166, 35],
    "agentic_gui": [226, 232, 240],
    "mobile": [20, 184, 166],
    "file_transfer": [6, 182, 212],
    "file_ops": [245, 158, 11],
    "terminal": [34, 197, 94],
    "memory": [168, 85, 247],
    "calendar": [129, 140, 248],
    "clipboard": [96, 165, 250],
    "image_gen": [236, 72, 153],
    "done": [48, 209, 88],
    "idle": [0, 240, 255],
    "hitl": [16, 185, 129],
    "error": [255, 69, 58],
    "warning": [255, 90, 54],
}

SYNTAX_TOKENS = {
    "comment": "color: #7E88A6; font-style: italic;",
    "string": "color: #F1FA8C;",
    "decorator": "color: #50FA7B;",
    "keyword": "color: #FF79C6; font-weight: bold;",
    "builtin": "color: #8BE9FD; font-style: italic;",
    "func": "color: #50FA7B;",
    "number": "color: #BD93F9;",
    "default": "color: #F8F8F2;",
    "shebang": "color: #7E88A6; font-style: italic;",
    "preproc": "color: #50FA7B; font-weight: bold;",
    "attribute": "color: #50FA7B;",
    "private": "color: #FF79C6; font-weight: bold;",
}

TEXT_PRIMARY = "#F8FAFC"
TEXT_SECONDARY = "rgba(226, 232, 240, 0.90)"
TEXT_BODY = "rgba(241, 245, 255, 0.94)"
TEXT_MUTED = "rgba(203, 213, 225, 0.42)"

SURFACE_CODE_MARKER = "#010203"
SURFACE_CODE_BG = "#0a0b10"

MOTION = {
    "phase_increment": 0.011,
    "resize_anim_ms": 220,
    "fade_in_ms": 210,
    "fade_out_ms": 190,
    "thought_throttle_ms": 90,
    "rgb_tick_ms": 16,
    "resize_relayout_ms": 60,
    "morph_tick_ms": 16,
    "morph_duration_ms": 620,
}

MORPH_STATES = {
    "idle": {
        "colors": ((0, 240, 255), (0, 102, 255), (168, 85, 247)),
        "sheen_speed": 0.24,
        "sheen_opacity": 0.36,
    },
    "thinking": {
        "colors": ((191, 90, 242), (99, 102, 241), (0, 212, 255)),
        "sheen_speed": 0.44,
        "sheen_opacity": 0.50,
    },
    "hitl": {
        "colors": ((16, 185, 129), (52, 211, 153), (4, 120, 87)),
        "sheen_speed": 0.28,
        "sheen_opacity": 0.26,
    },
    "verified": {
        "colors": ((48, 209, 88), (16, 185, 129), (0, 212, 255)),
        "sheen_speed": 0.42,
        "sheen_opacity": 0.65,
    },
    "search": {
        "colors": ((0, 229, 255), (2, 132, 199), (99, 102, 241)),
        "sheen_speed": 0.48,
        "sheen_opacity": 0.56,
    },
    "deep_task": {
        "colors": ((255, 45, 85), (236, 72, 153), (168, 85, 247)),
        "sheen_speed": 0.62,
        "sheen_opacity": 0.68,
    },
    "terminal": {
        "colors": ((34, 197, 94), (16, 185, 129), (6, 182, 212)),
        "sheen_speed": 0.40,
        "sheen_opacity": 0.44,
    },
    "python": {
        "colors": ((250, 204, 21), (56, 189, 248), (37, 99, 235)),
        "sheen_speed": 0.54,
        "sheen_opacity": 0.58,
    },
    "gui": {
        "colors": ((245, 166, 35), (251, 191, 36), (217, 119, 6)),
        "sheen_speed": 0.36,
        "sheen_opacity": 0.40,
    },
    "agentic_gui": {
        "colors": ((226, 232, 240), (148, 163, 184), (56, 189, 248)),
        "sheen_speed": 0.34,
        "sheen_opacity": 0.38,
    },
    "memory": {
        "colors": ((168, 85, 247), (192, 132, 252), (56, 189, 248)),
        "sheen_speed": 0.36,
        "sheen_opacity": 0.48,
    },
    "file_ops": {
        "colors": ((245, 158, 11), (251, 146, 60), (56, 189, 248)),
        "sheen_speed": 0.38,
        "sheen_opacity": 0.46,
    },
    "mobile": {
        "colors": ((20, 184, 166), (6, 182, 212), (59, 130, 246)),
        "sheen_speed": 0.44,
        "sheen_opacity": 0.45,
    },
    "file_transfer": {
        "colors": ((6, 182, 212), (56, 189, 248), (34, 211, 238)),
        "sheen_speed": 0.72,
        "sheen_opacity": 0.72,
    },
    "image_gen": {
        "colors": ((236, 72, 153), (168, 85, 247), (0, 240, 255)),
        "sheen_speed": 0.50,
        "sheen_opacity": 0.62,
    },
    "clipboard": {
        "colors": ((96, 165, 250), (129, 140, 248), (0, 240, 255)),
        "sheen_speed": 0.36,
        "sheen_opacity": 0.44,
    },
    "calendar": {
        "colors": ((129, 140, 248), (168, 85, 247), (236, 72, 153)),
        "sheen_speed": 0.34,
        "sheen_opacity": 0.44,
    },
    "workspace": {
        "colors": ((56, 189, 248), (14, 165, 233), (99, 102, 241)),
        "sheen_speed": 0.38,
        "sheen_opacity": 0.46,
    },
    "communication": {
        "colors": ((16, 185, 129), (6, 182, 212), (59, 130, 246)),
        "sheen_speed": 0.46,
        "sheen_opacity": 0.54,
    },
}

_EXTRA_TRI_COLORS = {
    "done": MORPH_STATES["verified"]["colors"],
    "confirm_whatsapp": ((37, 211, 102), (16, 185, 129), (6, 182, 212)),
    "confirm_telegram": ((0, 152, 234), (56, 189, 248), (99, 102, 241)),
    "confirm_email": ((255, 159, 10), (245, 158, 11), (236, 72, 153)),
    "error": ((255, 69, 58), (244, 63, 94), (168, 85, 247)),
    "warning": ((255, 90, 54), (249, 115, 22), (239, 68, 68)),
    "reply": ((125, 211, 252), (56, 189, 248), (129, 140, 248)),
    "escalate": ((129, 140, 248), (99, 102, 241), (0, 229, 255)),
    "typing": ((168, 120, 255), (99, 102, 241), (56, 189, 248)),
    "speaking": ((56, 218, 255), (59, 130, 246), (168, 85, 247)),
    "completed": ((0, 224, 255), (26, 128, 255), (152, 92, 246)),
}


def get_tri_colors(action_type: str):
    key = action_type or "idle"
    if key in _EXTRA_TRI_COLORS:
        return _EXTRA_TRI_COLORS[key]
    state = MORPH_STATES.get(key)
    if state is not None:
        return state["colors"]
    return MORPH_STATES["thinking"]["colors"]


SPACING = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
}

ACCENT_SCROLLBAR = (191, 90, 242)