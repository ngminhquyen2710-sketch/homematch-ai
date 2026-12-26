"""Gemini judge with no fallback, bounded requests and local-only DeepEval use."""
import asyncio
import os
import threading
import time

from eval.judge.config import JUDGE_MODEL

os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
os.environ["CONFIDENT_TRACING_ENABLED"] = "NO"

from deepeval.models import DeepEvalBaseLLM  # noqa: E402
from google import genai  # noqa: E402
from google.genai import types  # noqa: E402


class FreeGeminiJudge(DeepEvalBaseLLM):
    def __init__(self, api_key, *, max_calls=40, request_interval=6):
        if not api_key or not 1 <= max_calls <= 100:
            raise ValueError("Judge requires credentials and a finite call budget")
        self.api_key = api_key
        self.max_calls = max_calls
        self.calls = 0
        self.request_interval = request_interval
        self.last_request = 0
        self.lock = threading.Lock()
        self.failed = False
        super().__init__(JUDGE_MODEL)

    def load_model(self):
        return genai.Client(api_key=self.api_key, http_options=types.HttpOptions(
            timeout=30000, retry_options=types.HttpRetryOptions(attempts=1)))

    def generate(self, prompt, schema=None, **kwargs):
        with self.lock:
            if self.failed or self.calls >= self.max_calls:
                raise RuntimeError("Judge stopped: failed request or call budget exhausted")
            wait = max(0, self.request_interval - (time.monotonic() - self.last_request))
            if wait:
                time.sleep(wait)
            self.calls += 1
            self.last_request = time.monotonic()
            config = {"max_output_tokens": 4096, "temperature": 0}
            if schema is not None:
                config.update(response_mime_type="application/json", response_json_schema=schema.model_json_schema())
            try:
                response = self.model.models.generate_content(
                    model=JUDGE_MODEL, contents=prompt, config=types.GenerateContentConfig(**config))
                if not response.text:
                    raise ValueError("Empty judge response")
                return schema.model_validate_json(response.text) if schema else response.text
            except Exception as exc:
                self.failed = True
                # Provider exceptions may include credentials/URLs; retain only their class.
                raise RuntimeError(f"Judge unavailable: {type(exc).__name__}") from None

    async def a_generate(self, prompt, schema=None, **kwargs):
        return await asyncio.to_thread(self.generate, prompt, schema=schema, **kwargs)

    def get_model_name(self):
        return JUDGE_MODEL
