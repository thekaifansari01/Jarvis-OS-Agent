from core.brain.Providers.baseProvider import OpenAICompatibleProvider
from core.brain.config import (
    PRIMARY_API_KEY,
    PRIMARY_BASE_URL,
    PRIMARY_MODEL,
    PRIMARY_THINKING_ENABLED,
)
from core.logger.logger import logger


class PrimaryProvider(OpenAICompatibleProvider):
    def __init__(
        self,
        api_key: str = None,
        base_url: str = None,
        model: str = None,
        thinking_enabled: bool = None,
    ):
        resolved_api_key = api_key or PRIMARY_API_KEY
        if not resolved_api_key:
            raise ValueError("PRIMARY_API_KEY not found in config")

        super().__init__(
            api_key=resolved_api_key,
            base_url=base_url or PRIMARY_BASE_URL or "https://api.openai.com/v1",
            model=model or PRIMARY_MODEL or "gpt-4o-mini",
            thinking_enabled=(
                thinking_enabled
                if thinking_enabled is not None
                else PRIMARY_THINKING_ENABLED
            ),
            provider_label="primary",
        )

        logger.info(
            f"✅ PrimaryProvider initialized | Endpoint: {self.base_url} | Model: {self.model}"
        )