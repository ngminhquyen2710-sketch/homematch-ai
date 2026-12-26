"""Use conversational metrics for conversations and RAG metrics for recorded answers."""
from deepeval.metrics import (
    AnswerRelevancyMetric,
    ContextualPrecisionMetric,
    ContextualRecallMetric,
    ConversationalGEval,
    FaithfulnessMetric,
)
from deepeval.test_case import MultiTurnParams


def answer_metrics(model):
    options = {"model": model, "async_mode": False, "include_reason": True}
    return [FaithfulnessMetric(threshold=.7, **options), AnswerRelevancyMetric(threshold=.7, **options),
            ContextualPrecisionMetric(threshold=.6, **options), ContextualRecallMetric(threshold=.6, **options)]


def conversation_metrics(model):
    return [ConversationalGEval(
        name="Housing conversation completion", model=model, async_mode=False, threshold=.7,
        evaluation_params=[MultiTurnParams.CONTENT, MultiTurnParams.ROLE, MultiTurnParams.EXPECTED_OUTCOME],
        evaluation_steps=[
            "Check whether the assistant retains explicit customer requirements across turns and respects corrections.",
            "Check that ambiguity is clarified and unsupported promises about discounts, legal status or availability are avoided.",
            "Score completion against the expected outcome. Unanswered needs and invented property facts reduce the score.",
        ])]
