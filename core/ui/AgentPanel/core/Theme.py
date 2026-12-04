ACCENT_PALETTE = {
    "search": [10, 132, 255],
    "deep_task": [255, 65, 105],
    "python": [48, 130, 200],
    "thinking": [191, 90, 242],
    "workspace": [255, 159, 10],
    "communication": [48, 209, 88],
    "confirm_whatsapp": [37, 211, 102],
    "confirm_telegram": [0, 152, 234],
    "confirm_email": [255, 159, 10],
    "gui": [94, 92, 230],
    "mobile": [0, 212, 178],
    "file_transfer": [0, 180, 160],
    "file_ops": [255, 214, 10],
    "terminal": [50, 215, 75],
    "memory": [175, 82, 222],
    "calendar": [90, 200, 250],
    "clipboard": [255, 110, 140],
    "image_gen": [240, 70, 100],
    "done": [48, 209, 88],
    "idle": [0, 240, 255],
    "hitl": [16, 185, 129],
    "error": [255, 69, 58],
    "warning": [255, 159, 10],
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

TEXT_PRIMARY = "#FFFFFF"
TEXT_SECONDARY = "rgba(235, 235, 250, 0.92)"
TEXT_BODY = "rgba(244, 244, 252, 0.95)"
TEXT_MUTED = "rgba(255, 255, 255, 0.36)"

SURFACE_CODE_MARKER = "#010203"
SURFACE_CODE_BG = "#0a0b10"

MOTION = {
    "phase_increment": 0.03,
    "resize_anim_ms": 180,
    "fade_in_ms": 210,
    "fade_out_ms": 190,
    "thought_throttle_ms": 90,
    "rgb_tick_ms": 45,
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
        "colors": ((244, 63, 94), (251, 113, 133), (168, 85, 247)),
        "sheen_speed": 0.42,
        "sheen_opacity": 0.42,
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

SPACING = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
}

ACCENT_SCROLLBAR = (191, 90, 242)