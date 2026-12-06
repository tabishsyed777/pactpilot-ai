import os

import pytest
from pydantic import BaseModel

from providers import GeminiProvider


class Greeting(BaseModel):
    greeting: str


@pytest.mark.skipif(not os.getenv("GEMINI_API_KEY"), reason="requires GEMINI_API_KEY")
def test_live_structured_completion() -> None:
    provider = GeminiProvider(os.environ["GEMINI_API_KEY"])
    assert provider.generate_structured("Return JSON", "Say hello.", Greeting).greeting.strip()
