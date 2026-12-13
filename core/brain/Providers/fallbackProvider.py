from core.brain.Providers.baseProvider import OpenAICompatibleProvider
from core.brain.config import (
    FALLBACK_API_KEY,
    FALLBACK_BASE_URL,
    FALLBACK_MODEL,
    FALLBACK_THINKING_ENABLED,
)
from core.logger.logger import logger


class FallbackProvider(OpenAICompatibleProvider):
    def __init__(
        self,
        api_key: str = None,
        base_url: str = None,
        model: str = None,
        thinking_enabled: bool = None,
    ):
        resolved_api_key = api_key or FALLBACK_API_KEY
        if not resolved_api_key:
            raise ValueError("FALLBACK_API_KEY not found in config")

        super().__init__(
            api_key=resolved_api_key,
            base_url=base_url or FALLBACK_BASE_URL or "https://api.openai.com/v1",
            model=model or FALLBACK_MODEL or "gpt-4o-mini",
            thinking_enabled=(
                thinking_enabled
                if thinking_enabled is not None
                else FALLBACK_THINKING_ENABLED
            ),
            provider_label="fallback",
        )

        logger.info(
            f"✅ FallbackProvider initialized | Endpoint: {self.base_url} | Model: {self.model}"
        )