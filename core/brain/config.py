import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "Data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR = DATA_DIR / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)
ICONS_DIR = DATA_DIR / "icons"
JARVIS_ICON_PNG = ICONS_DIR / "jarvis.png"
JARVIS_ICON_ICO = ICONS_DIR / "jarvis.ico"

load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)


def _env(key: str, default: str = "") -> str:
    value = os.getenv(key)
    if value is None:
        return default
    return value.strip() or default


def _env_bool(key: str, default: bool = False) -> bool:
    raw = _env(key, "").lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on", "enabled")


def _env_int(key: str, default: int) -> int:
    try:
        return int(_env(key, str(default)))
    except (ValueError, TypeError):
        return default


def _env_float(key: str, default: float) -> float:
    try:
        return float(_env(key, str(default)))
    except (ValueError, TypeError):
        return default


GEMINI_API_KEY     = _env("GEMINI_API_KEY")
TOGETHER_API_KEY   = _env("TOGETHER_AI")
TAVILY_API_KEY     = _env("TAVILY_API_KEY")


PRIMARY_API_KEY          = _env("PRIMARY_API_KEY")
PRIMARY_BASE_URL         = _env("PRIMARY_BASE_URL", "https://api.openai.com/v1")
PRIMARY_MODEL            = _env("PRIMARY_MODEL", "gpt-4o-mini")
PRIMARY_THINKING_ENABLED = _env_bool("PRIMARY_THINKING_ENABLED", True)

FALLBACK_API_KEY          = _env("FALLBACK_API_KEY")
FALLBACK_BASE_URL         = _env("FALLBACK_BASE_URL", "https://api.openai.com/v1")
FALLBACK_MODEL            = _env("FALLBACK_MODEL", "gpt-4o-mini")
FALLBACK_THINKING_ENABLED = _env_bool("FALLBACK_THINKING_ENABLED", True)

GEMINI_EMBEDDING_MODEL = _env("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")


FAST_BRAIN_API_KEY          = _env("FAST_BRAIN_API_KEY")
FAST_BRAIN_MODEL            = _env("FAST_BRAIN_MODEL", "gpt-4o-mini")
FAST_BRAIN_ENDPOINT         = _env("FAST_BRAIN_ENDPOINT", "https://api.openai.com/v1")
FAST_BRAIN_THINKING_ENABLED = _env_bool("FAST_BRAIN_THINKING_ENABLED", False)
FAST_BRAIN_MAX_TOKENS       = max(512, min(8192, _env_int("FAST_BRAIN_MAX_TOKENS", 3072)))
FAST_GUI_ENABLED            = _env_bool("FAST_GUI_ENABLED", True)
FAST_GUI_MAX_STEPS          = max(1, min(10, _env_int("FAST_GUI_MAX_STEPS", 6)))
_raw_fast_gui_vision_mode   = _env("FAST_GUI_VISION_MODE", "auto").lower()
FAST_GUI_VISION_MODE        = _raw_fast_gui_vision_mode if _raw_fast_gui_vision_mode in ("auto", "on", "off") else "auto"
FAST_LOCAL_REFLEX_ENABLED   = _env_bool("FAST_LOCAL_REFLEX_ENABLED", True)
FAST_PREWARM_ENABLED        = _env_bool("FAST_PREWARM_ENABLED", True)
JARVIS_UI_SFX               = _env_bool("JARVIS_UI_SFX", True)

LIVE_VISION_ENABLED         = _env_bool("LIVE_VISION_ENABLED", True)
LIVE_VISION_TTL_SECONDS     = max(20, min(600, _env_int("LIVE_VISION_TTL_SECONDS", 90)))
VISION_API_KEY              = _env("VISION_API_KEY")
VISION_ENDPOINT             = _env("VISION_ENDPOINT")
VISION_MODEL                = _env("VISION_MODEL")
GROQ_VISION_MODEL           = _env("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct")
GEMINI_VISION_MODEL         = _env("GEMINI_VISION_MODEL", "gemini-2.5-flash")


ROUTER_API_KEY  = _env("ROUTER_API_KEY")
ROUTER_MODEL    = _env("ROUTER_MODEL", "gpt-4o-mini")
ROUTER_ENDPOINT = _env("ROUTER_ENDPOINT", "https://api.openai.com/v1")


IMAGE_GEN_API_KEY  = _env("IMAGE_GEN_API_KEY")
IMAGE_GEN_MODEL    = _env("IMAGE_GEN_MODEL", "dall-e-3")
IMAGE_GEN_ENDPOINT = _env("IMAGE_GEN_ENDPOINT", "https://api.openai.com/v1")

FLUX_IMAGE_MODEL     = _env("FLUX_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell")
AI_HORDE_IMAGE_MODEL = _env("AI_HORDE_IMAGE_MODEL", "AlbedoBase XL (SDXL)")


LTM_EXTRACTION_API_KEY  = _env("LTM_EXTRACTION_API_KEY")
LTM_EXTRACTION_MODEL    = _env("LTM_EXTRACTION_MODEL", "gpt-4o-mini")
LTM_EXTRACTION_ENDPOINT = _env("LTM_EXTRACTION_ENDPOINT", "https://api.openai.com/v1")


PROACTIVE_API_KEY  = _env("PROACTIVE_API_KEY")
PROACTIVE_MODEL    = _env("PROACTIVE_MODEL", "gpt-4o-mini")
PROACTIVE_ENDPOINT = _env("PROACTIVE_ENDPOINT", "https://api.openai.com/v1")

AGENT_PROACTIVE = _env("AGENT_PROACTIVE", "openai/gpt-oss-120b")


MEMORY_SUMMARY_API_KEY  = _env("MEMORY_SUMMARY_API_KEY")  or LTM_EXTRACTION_API_KEY
MEMORY_SUMMARY_MODEL    = _env("MEMORY_SUMMARY_MODEL")    or LTM_EXTRACTION_MODEL
MEMORY_SUMMARY_ENDPOINT = _env("MEMORY_SUMMARY_ENDPOINT") or LTM_EXTRACTION_ENDPOINT

MEMORY_RAW_RETENTION_DAYS         = _env_int("MEMORY_RAW_RETENTION_DAYS", 2)
MEMORY_SUMMARY_RETENTION_DAYS     = _env_int("MEMORY_SUMMARY_RETENTION_DAYS", 15)
MEMORY_SUMMARY_MIN_MESSAGES       = _env_int("MEMORY_SUMMARY_MIN_MESSAGES", 5)
MEMORY_SUMMARY_CATCHUP_ON_STARTUP = _env_bool("MEMORY_SUMMARY_CATCHUP_ON_STARTUP", True)
MEMORY_SUMMARY_MAX_CATCHUP_DAYS   = _env_int("MEMORY_SUMMARY_MAX_CATCHUP_DAYS", 15)


EMBEDDING_DIM     = 384
RAG_CHUNK_SIZE    = _env_int("RAG_CHUNK_SIZE", 1500)
RAG_CHUNK_OVERLAP = _env_int("RAG_CHUNK_OVERLAP", 200)
RAG_TOP_K         = _env_int("RAG_TOP_K", 15)
RAG_RECENCY_BOOST = _env_float("RAG_RECENCY_BOOST", 0.2)


EDGE_TTS_VOICE    = _env("EDGE_TTS_VOICE", "hi-IN-MadhurNeural")
GROQ_API_KEY      = _env("GROQ_API_KEY")


DEEPGRAM_API_KEY                 = _env("DEEPGRAM_API_KEY")
DEEPGRAM_MODEL                   = _env("DEEPGRAM_MODEL", "nova-3")
DEEPGRAM_LANGUAGE                = _env("DEEPGRAM_LANGUAGE", "multi")
DEEPGRAM_LANGUAGE_HINTS          = tuple(p.strip().lower() for p in _env("DEEPGRAM_LANGUAGE_HINTS", "en,hi").split(",") if p.strip())
DEEPGRAM_ENDPOINTING_MS          = max(100, min(1500, _env_int("DEEPGRAM_ENDPOINTING_MS", 300)))
DEEPGRAM_KEYTERMS_ENABLED        = _env_bool("DEEPGRAM_KEYTERMS_ENABLED", True)
DEEPGRAM_CONNECT_TIMEOUT         = max(1.0, min(10.0, _env_float("DEEPGRAM_CONNECT_TIMEOUT", 4.0)))
DEEPGRAM_FINALIZE_TIMEOUT        = max(0.3, min(3.0, _env_float("DEEPGRAM_FINALIZE_TIMEOUT", 1.1)))

DEEPGRAM_TTS_MODEL               = _env("DEEPGRAM_TTS_MODEL", "flux-vikram-hi")
_raw_dg_tts_sr                   = _env_int("DEEPGRAM_TTS_SAMPLE_RATE", 48000)
DEEPGRAM_TTS_SAMPLE_RATE         = _raw_dg_tts_sr if _raw_dg_tts_sr in (8000, 16000, 24000, 32000, 48000) else 48000
DEEPGRAM_TTS_SPEED               = max(0.70, min(1.30, round(_env_float("DEEPGRAM_TTS_SPEED", 1.0) * 20.0) / 20.0))
DEEPGRAM_TTS_EXPRESSIVITY        = max(-2, min(2, _env_int("DEEPGRAM_TTS_EXPRESSIVITY", 0)))
DEEPGRAM_TTS_NORMALIZE_VOLUME    = _env_bool("DEEPGRAM_TTS_NORMALIZE_VOLUME", True)
DEEPGRAM_TTS_CONTEXT_ENABLED     = _env_bool("DEEPGRAM_TTS_CONTEXT_ENABLED", True)
DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED = _env_bool("DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED", False)
DEEPGRAM_TTS_STREAMING_ENABLED   = _env_bool("DEEPGRAM_TTS_STREAMING_ENABLED", True)
DEEPGRAM_TTS_PREWARM_ENABLED     = _env_bool("DEEPGRAM_TTS_PREWARM_ENABLED", True)
DEEPGRAM_TTS_KEEPALIVE_S         = max(10.0, min(45.0, _env_float("DEEPGRAM_TTS_KEEPALIVE_S", 25.0)))
DEEPGRAM_TTS_CONNECT_TIMEOUT     = max(1.0, min(10.0, _env_float("DEEPGRAM_TTS_CONNECT_TIMEOUT", 4.0)))
DEEPGRAM_TTS_FIRST_AUDIO_TIMEOUT = max(0.8, min(8.0, _env_float("DEEPGRAM_TTS_FIRST_AUDIO_TIMEOUT", 2.8)))
DEEPGRAM_TTS_SESSION_MAX_AGE_S   = max(600.0, min(3300.0, _env_float("DEEPGRAM_TTS_SESSION_MAX_AGE_S", 3120.0)))

STT_SAMPLE_RATE            = 16000
STT_FRAME_SAMPLES          = 512
STT_VAD_START_THRESHOLD    = max(0.25, min(0.90, _env_float("STT_VAD_START_THRESHOLD", 0.55)))
STT_VAD_END_THRESHOLD      = max(0.10, min(STT_VAD_START_THRESHOLD - 0.05, _env_float("STT_VAD_END_THRESHOLD", 0.28)))
STT_VAD_FOLLOWUP_THRESHOLD = max(0.35, min(0.92, _env_float("STT_VAD_FOLLOWUP_THRESHOLD", 0.64)))
STT_VAD_WAKE_THRESHOLD     = max(0.25, min(0.85, _env_float("STT_VAD_WAKE_THRESHOLD", 0.42)))
STT_VAD_HANGOVER_MS        = max(96, min(640, _env_int("STT_VAD_HANGOVER_MS", 256)))
STT_SILENCE_SHORT_S        = max(0.35, min(1.50, _env_float("STT_SILENCE_SHORT_S", 0.58)))
STT_SILENCE_MEDIUM_S       = max(0.45, min(2.00, _env_float("STT_SILENCE_MEDIUM_S", 0.80)))
STT_SILENCE_LONG_S         = max(0.60, min(2.50, _env_float("STT_SILENCE_LONG_S", 1.05)))
STT_SILENCE_DG_ACCEL_S     = max(0.20, min(0.80, _env_float("STT_SILENCE_DG_ACCEL_S", 0.36)))
STT_MAX_WAIT_S             = max(2.0, min(10.0, _env_float("STT_MAX_WAIT_S", 4.5)))
STT_MAX_DURATION_S         = max(8.0, min(60.0, _env_float("STT_MAX_DURATION_S", 28.0)))
STT_POST_TTS_GUARD_S       = max(0.12, min(1.0, _env_float("STT_POST_TTS_GUARD_S", 0.26)))
STT_PREROLL_MS             = max(160, min(960, _env_int("STT_PREROLL_MS", 576)))
STT_HIGHPASS_HZ            = max(40.0, min(140.0, _env_float("STT_HIGHPASS_HZ", 75.0)))
STT_NORMALIZE_DEVANAGARI   = _env_bool("STT_NORMALIZE_DEVANAGARI", True)
STT_MIN_CONFIDENCE         = max(0.0, min(0.95, _env_float("STT_MIN_CONFIDENCE", 0.50)))
STT_MIN_VOICED_S           = max(0.0, min(1.0, _env_float("STT_MIN_VOICED_S", 0.14)))


USER_NAME                = _env("USER_NAME", "Sir")
DEEP_RESEARCH_TIMEOUT    = _env_int("DEEP_RESEARCH_TIMEOUT", 420)
EMAIL_SUMMARY_MAX_TOKENS = _env_int("EMAIL_SUMMARY_MAX_TOKENS", 40)
_raw_gui_vision_mode     = _env("GUI_VISION_MODE", "auto").lower()
GUI_VISION_MODE          = _raw_gui_vision_mode if _raw_gui_vision_mode in ("auto", "on", "off") else "auto"


CONFIG = {
    "AGENT_MAX_STEPS":            max(10, min(200, _env_int("AGENT_MAX_STEPS", 200))),
    "AGENT_TIMEOUT":              _env_int("AGENT_TIMEOUT", 14400),
    "AGENT_RETRY_LIMIT":          _env_int("AGENT_RETRY_LIMIT", 4),
    "AGENT_SCRATCHPAD_MAX_CHARS": _env_int("AGENT_SCRATCHPAD_MAX_CHARS", 1000000),
    "LOG_FILE":                   str(LOGS_DIR / "jarvis.log"),
}


def validate_config() -> list:
    missing = []

    if not FAST_BRAIN_API_KEY:
        missing.append("FAST_BRAIN_API_KEY")
    if not ROUTER_API_KEY:
        missing.append("ROUTER_API_KEY")
    if not LTM_EXTRACTION_API_KEY:
        missing.append("LTM_EXTRACTION_API_KEY")
    if not PROACTIVE_API_KEY:
        missing.append("PROACTIVE_API_KEY")
    if not MEMORY_SUMMARY_API_KEY:
        missing.append("MEMORY_SUMMARY_API_KEY (or LTM_EXTRACTION_API_KEY)")

    if not PRIMARY_API_KEY:
        missing.append("PRIMARY_API_KEY")
    if not FALLBACK_API_KEY:
        missing.append("FALLBACK_API_KEY")

    return missing


__all__ = [
    "PROJECT_ROOT", "DATA_DIR", "LOGS_DIR",
    "ICONS_DIR", "JARVIS_ICON_PNG", "JARVIS_ICON_ICO",
    "GEMINI_API_KEY",
    "TOGETHER_API_KEY", "TAVILY_API_KEY",
    "PRIMARY_API_KEY", "PRIMARY_BASE_URL", "PRIMARY_MODEL", "PRIMARY_THINKING_ENABLED",
    "FALLBACK_API_KEY", "FALLBACK_BASE_URL", "FALLBACK_MODEL", "FALLBACK_THINKING_ENABLED",
    "GEMINI_EMBEDDING_MODEL",
    "FAST_BRAIN_API_KEY", "FAST_BRAIN_MODEL", "FAST_BRAIN_ENDPOINT",
    "FAST_BRAIN_THINKING_ENABLED", "FAST_BRAIN_MAX_TOKENS", "FAST_GUI_ENABLED", "FAST_GUI_MAX_STEPS",
    "FAST_GUI_VISION_MODE", "FAST_LOCAL_REFLEX_ENABLED", "FAST_PREWARM_ENABLED",
    "JARVIS_UI_SFX",
    "LIVE_VISION_ENABLED", "LIVE_VISION_TTL_SECONDS",
    "VISION_API_KEY", "VISION_ENDPOINT", "VISION_MODEL",
    "GROQ_VISION_MODEL", "GEMINI_VISION_MODEL",
    "ROUTER_API_KEY", "ROUTER_MODEL", "ROUTER_ENDPOINT",
    "IMAGE_GEN_API_KEY", "IMAGE_GEN_MODEL", "IMAGE_GEN_ENDPOINT",
    "FLUX_IMAGE_MODEL", "AI_HORDE_IMAGE_MODEL",
    "LTM_EXTRACTION_API_KEY", "LTM_EXTRACTION_MODEL", "LTM_EXTRACTION_ENDPOINT",
    "PROACTIVE_API_KEY", "PROACTIVE_MODEL", "PROACTIVE_ENDPOINT",
    "AGENT_PROACTIVE",
    "MEMORY_SUMMARY_API_KEY", "MEMORY_SUMMARY_MODEL", "MEMORY_SUMMARY_ENDPOINT",
    "MEMORY_RAW_RETENTION_DAYS", "MEMORY_SUMMARY_RETENTION_DAYS",
    "MEMORY_SUMMARY_MIN_MESSAGES", "MEMORY_SUMMARY_CATCHUP_ON_STARTUP",
    "MEMORY_SUMMARY_MAX_CATCHUP_DAYS",
    "EMBEDDING_DIM", "RAG_CHUNK_SIZE", "RAG_CHUNK_OVERLAP",
    "RAG_TOP_K", "RAG_RECENCY_BOOST",
    "EDGE_TTS_VOICE", "GROQ_API_KEY",
    "DEEPGRAM_API_KEY", "DEEPGRAM_MODEL", "DEEPGRAM_LANGUAGE",
    "DEEPGRAM_LANGUAGE_HINTS", "DEEPGRAM_ENDPOINTING_MS", "DEEPGRAM_KEYTERMS_ENABLED",
    "DEEPGRAM_CONNECT_TIMEOUT", "DEEPGRAM_FINALIZE_TIMEOUT",
    "DEEPGRAM_TTS_MODEL", "DEEPGRAM_TTS_SAMPLE_RATE", "DEEPGRAM_TTS_SPEED",
    "DEEPGRAM_TTS_EXPRESSIVITY", "DEEPGRAM_TTS_NORMALIZE_VOLUME",
    "DEEPGRAM_TTS_CONTEXT_ENABLED", "DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED", "DEEPGRAM_TTS_STREAMING_ENABLED",
    "DEEPGRAM_TTS_PREWARM_ENABLED", "DEEPGRAM_TTS_KEEPALIVE_S",
    "DEEPGRAM_TTS_CONNECT_TIMEOUT", "DEEPGRAM_TTS_FIRST_AUDIO_TIMEOUT",
    "DEEPGRAM_TTS_SESSION_MAX_AGE_S",
    "STT_SAMPLE_RATE", "STT_FRAME_SAMPLES",
    "STT_VAD_START_THRESHOLD", "STT_VAD_END_THRESHOLD",
    "STT_VAD_FOLLOWUP_THRESHOLD", "STT_VAD_WAKE_THRESHOLD", "STT_VAD_HANGOVER_MS",
    "STT_SILENCE_SHORT_S", "STT_SILENCE_MEDIUM_S", "STT_SILENCE_LONG_S",
    "STT_SILENCE_DG_ACCEL_S", "STT_MAX_WAIT_S", "STT_MAX_DURATION_S",
    "STT_POST_TTS_GUARD_S", "STT_PREROLL_MS", "STT_HIGHPASS_HZ",
    "STT_NORMALIZE_DEVANAGARI", "STT_MIN_CONFIDENCE", "STT_MIN_VOICED_S",
    "USER_NAME", "DEEP_RESEARCH_TIMEOUT", "EMAIL_SUMMARY_MAX_TOKENS",
    "GUI_VISION_MODE",
    "CONFIG", "validate_config",
]
