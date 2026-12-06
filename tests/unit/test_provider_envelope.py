from functools import partial
from unittest import TestCase
from unittest.mock import patch

import httpx
from pydantic import BaseModel

from agents.base import generate_with_json_repair
from providers import GeminiProvider, InvalidProviderJSONError, OllamaProvider


class Answer(BaseModel):
    result: str


class ProviderEnvelopeTests(TestCase):
    def test_malformed_envelope_triggers_one_repair(self) -> None:
        for provider in (OllamaProvider(), GeminiProvider("offline-fixture")):
            with self.subTest(provider=provider.provider_name):
                self.check_repair(provider)

    def check_repair(self, provider: OllamaProvider | GeminiProvider) -> None:
        requests = []

        def respond(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, content=b"not JSON")

        transport = httpx.MockTransport(respond)
        factory = partial(httpx.Client, transport=transport)
        with patch("httpx.Client", side_effect=factory), self.assertRaises(InvalidProviderJSONError):
            generate_with_json_repair(provider, "Extract", "Fixture", Answer, 1.0)
        self.assertEqual(len(requests), 2)
        self.assertIn(b"CORRECTION NOTICE", requests[1].content)
