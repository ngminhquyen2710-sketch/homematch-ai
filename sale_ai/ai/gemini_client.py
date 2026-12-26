"""
Client Gemini goi thang qua REST API, khong qua thu vien langchain-google-genai.

Ly do: langchain-google-genai (voi model gemini-3.6-flash tai thoi diem viet code nay)
bi treo vo thoi han khi goi qua LangChain, trong khi goi REST truc tiep luon on dinh
(~10-15s/lan). Class nay chi lam mot viec toi thieu: gui messages, nhan ve text,
giu API giong het cac ChatOpenAI/ChatMistralAI cua LangChain (co .invoke() tra ve
object co .content) de ai/nodes.py khong can sua gi them.
"""

from dataclasses import dataclass

import requests
from langchain_core.messages import HumanMessage, SystemMessage

from ai_ops.runtime import provider_call


@dataclass
class _SimpleResponse:
    content: str


class GeminiRestClient:
    def __init__(self, model: str, api_key: str, temperature: float = 0.2, timeout: int = 60):
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout

    def invoke(self, messages: list) -> _SimpleResponse:
        system_text = ""
        contents = []
        for m in messages:
            if isinstance(m, SystemMessage):
                system_text += (m.content if isinstance(m.content, str) else str(m.content)) + "\n"
            elif isinstance(m, HumanMessage):
                text = m.content if isinstance(m.content, str) else str(m.content)
                contents.append({"role": "user", "parts": [{"text": text}]})
            else:
                text = getattr(m, "content", str(m))
                contents.append({"role": "user", "parts": [{"text": text}]})

        payload: dict = {"contents": contents}
        if system_text.strip():
            payload["systemInstruction"] = {"parts": [{"text": system_text.strip()}]}
        payload["generationConfig"] = {"temperature": self.temperature}

        def dispatch():
            response=requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                params={"key":self.api_key},json=payload,timeout=self.timeout)
            response.raise_for_status()
            return response
        resp=provider_call(dispatch,provider='gemini',model=self.model,inputs=payload['contents'],service='sale-ai')
        resp.raise_for_status()
        data = resp.json()

        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError) as exc:
            raise RuntimeError(f"Phan hoi Gemini khong dung dinh dang mong doi: {data}") from exc

        return _SimpleResponse(content=text)
