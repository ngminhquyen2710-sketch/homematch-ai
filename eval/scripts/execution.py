"""Explicit synthetic-inventory graph adapter; preserves every turn's evidence."""
import time

from eval.scripts.isolated import DISPATCH
from src.agent import nodes
from src.agent.graph import extractor
from src.core.pii import mask_pii


def invoke_case(case):
    if case.get("component") == "customer_handoff_pattern":
        from src.services.customer_chatbot import HANDOFF
        return {"mode": "HANDOFF_RECOGNIZED" if HANDOFF.search(case["input"]) else "NO_HANDOFF",
                "route_path": ["customer_handoff_pattern"],
                "scope": "Local recognition only; tenant submit and conversation mutation not executed"}
    if case.get("flow") == "pii_protection":
        return {"mode": "PII_MASKED", "masked": mask_pii(case.get("input") or case["previous_text"])}
    if case.get("expected_behavior") == "consistent_validator_error":
        return {"mode": "VALIDATOR", "scope": "deterministic schema test"}
    turns = case.get("multi_turn") or case.get("turns") or case.get("conversation")
    texts = []
    context = []
    if turns:
        for turn in turns:
            if isinstance(turn, str):
                texts.append(turn)
            else:
                text = turn.get("text") or turn.get("content") or turn.get("input")
                context.append(f"{turn.get('role', 'user')}: {text}")
                if turn.get("role", "user") in ("user", "customer"):
                    texts.append("\n".join(context))
    else:
        texts = [case.get("transcript") or case.get("input")]
    original_reserve = nodes.reserve
    if len(texts) > 8:
        raise ValueError("Evaluation conversation exceeds eight customer turns")
    if case.get("simulate_quota_exhausted"):
        nodes.reserve = lambda amount: False
    previous = case.get("previous") or {}
    evidence = []
    wait_before = DISPATCH["wait_seconds"]
    started = time.monotonic()
    try:
        for text in texts:
            if time.monotonic() - started >= 90:
                raise TimeoutError("Evaluation conversation deadline exhausted")
            state = extractor.invoke({"text": text, "previous": previous}, config={"recursion_limit": 8})
            evidence.append(state)
            if state.get("provider_error") or state.get("mode") in ("FAILED", "DEGRADED"):
                break
            previous = state.get("profile") or previous
        if not evidence:
            raise ValueError("No customer turns")
        return {**evidence[-1], "turn_evidence": evidence,
                "_harness_wait_sec": DISPATCH["wait_seconds"] - wait_before}
    finally:
        nodes.reserve = original_reserve
