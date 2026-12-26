"""Explicit experimental Gemini adapter; never silently replaces production LLM."""
from types import SimpleNamespace

MODEL = "gemini-3.5-flash-lite"


class ExperimentalGemini:
    def __init__(self, key, schema=None):
        self.key, self.schema = key, schema

    def with_structured_output(self, schema, **kwargs):
        return ExperimentalGemini(self.key, schema)

    def invoke(self, messages):
        from google import genai
        from google.genai import types

        system = "\n".join(str(m.content) for m in messages if m.type == "system")
        content = "\n".join(str(m.content) for m in messages if m.type != "system")
        config = {"temperature": .2, "max_output_tokens": 4096, "system_instruction": system}
        if self.schema:
            config.update(response_mime_type="application/json", response_json_schema=self.schema.model_json_schema())
        with genai.Client(api_key=self.key, http_options=types.HttpOptions(
                timeout=60000, retry_options=types.HttpRetryOptions(attempts=1))) as client:
            response = client.models.generate_content(model=MODEL, contents=content,
                                                     config=types.GenerateContentConfig(**config))
        if not response.text:
            raise ValueError("Empty experimental generator response")
        return self.schema.model_validate_json(response.text) if self.schema else SimpleNamespace(content=response.text)
