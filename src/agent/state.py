from typing import Any, Literal, TypedDict


class ExtractionState(TypedDict, total=False):
    text: str
    previous: dict | None
    profile: dict | None
    mode: str  # "AI_PROPOSAL" | "MANUAL" | "GUARDRAIL_REJECTED"
    error: str | None
    # loai loi khi goi nha cung cap AI (vd "ServerError 503 UNAVAILABLE") — tach "AI loi ha tang" khoi
    # "AI hieu sai" de eval khong cham 0 diem nham, va de van hanh biet AI dang chet
    provider_error: str | None
    selected_model: str | None
    provider_attempts: list[dict[str, Any]]

    # Gate 3 multi-node & conditional routing fields:
    intent: Literal["EXTRACT", "MATCH", "FINANCE", "REJECT", "MANUAL"]
    guardrail_triggered: bool
    rejection_reason: str | None
    candidates: list[dict[str, Any]]
    blockers: list[dict[str, Any]]
    finance: dict[str, Any] | None
    route_path: list[str]


class AgentState(TypedDict, total=False):
    message: str
    response: str
    analysis: str
    error: str | None
    intermediate_steps: list[dict[str, Any]]
    profile: dict | None
    mode: str
    candidates: list[dict[str, Any]]
    finance: dict[str, Any] | None
    route_path: list[str]
