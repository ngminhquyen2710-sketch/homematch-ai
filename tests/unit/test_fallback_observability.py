"""Fallbacks stay usable, observable and free of exception-message disclosures."""
import asyncio
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sale_ai'))
from ai import highlights  # noqa: E402

from ai_ops import runtime  # noqa: E402
from src.services.event_hub import ConversationEventHub  # noqa: E402


@pytest.fixture
def highlight_spans(monkeypatch):
    spans = []

    @contextmanager
    def span(operation, attributes=None, **kwargs):
        detail = {'input': attributes, 'outcome': 'COMPLETED'}
        spans.append((operation, detail))
        yield detail

    monkeypatch.setattr(runtime, 'span', span)
    monkeypatch.setattr(highlights, 'current_tenant', lambda: None)
    monkeypatch.setattr(highlights, '_cache', {})
    return spans


def test_highlights_failure_keeps_code_result_and_records_sanitized_reason(highlight_spans, monkeypatch, caplog):
    class FailedModel:
        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, messages):
            raise RuntimeError('PRIVATE provider details and credential')

    monkeypatch.setattr(highlights, 'llm_available', lambda: True)
    monkeypatch.setattr(highlights, 'get_llm', FailedModel)
    result = highlights.highlights_for([{'id': 'SYNTHETIC', 'description': 'Căn hộ thoáng sáng gần công viên.'}])
    assert result['SYNTHETIC']
    operation, detail = highlight_spans[0]
    assert operation == 'tool.highlights'
    assert detail['outcome'] == 'MANUAL'
    assert detail['fallback_reason'] == 'HIGHLIGHTS_GENERATION_FAILED'
    assert detail['error_category'] == 'RuntimeError'
    assert detail['output']['mode'] == 'rule'
    assert 'highlights_generation_fallback' in caplog.text
    assert 'PRIVATE' not in caplog.text


def test_tenant_highlights_do_not_dispatch_ai(highlight_spans, monkeypatch):
    monkeypatch.setattr(highlights, 'current_tenant', lambda: object())

    def unexpected():
        raise AssertionError('Tenant highlights must remain deterministic')

    monkeypatch.setattr(highlights, 'llm_available', unexpected)
    monkeypatch.setattr(highlights, 'get_llm', unexpected)
    result = highlights.highlights_for([{'id': 'SYNTHETIC', 'description': 'Căn hộ thoáng sáng gần công viên.'}])
    assert result['SYNTHETIC']
    assert highlight_spans[0][1]['output']['mode'] == 'structured'


def test_cached_highlights_do_not_claim_another_model_call(highlight_spans, monkeypatch):
    calls = []

    class Model:
        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, messages):
            calls.append(1)
            return highlights._Batch(items=[highlights._UnitPoints(index=0, points=['Gần công viên'])])

    monkeypatch.setattr(highlights, 'llm_available', lambda: True)
    monkeypatch.setattr(highlights, 'get_llm', Model)
    unit = {'id': 'SYNTHETIC', 'description': 'Căn hộ thoáng sáng gần công viên.'}
    assert highlights.highlights_for([unit])['SYNTHETIC'] == ['Gần công viên']
    assert highlight_spans[0][1]['output']['mode'] == 'llm'
    assert highlights.highlights_for([unit, unit])['SYNTHETIC'] == ['Gần công viên']
    assert highlight_spans[1][1]['output']['mode'] == 'cached'
    assert highlight_spans[1][1]['output']['matched'] == 1
    assert calls == [1]


def test_failed_event_scheduling_never_mutates_queue_off_loop(caplog):
    class FailedLoop:
        def is_running(self):
            return True

        def call_soon_threadsafe(self, callback):
            raise RuntimeError('PRIVATE scheduler details')

    hub = ConversationEventHub()
    pending = asyncio.Queue()
    hub._subscribers['synthetic'].add(pending)
    hub.set_loop(FailedLoop())
    hub.publish('synthetic', {'type': 'message.created'})
    assert pending.empty()
    assert 'event_delivery_schedule_failed' in caplog.text
    assert 'PRIVATE' not in caplog.text


def test_unexpected_event_delivery_failure_is_logged_without_payload(caplog):
    class Loop:
        def is_running(self):
            return True

        def call_soon_threadsafe(self, callback):
            callback()

    class FailedQueue:
        def put_nowait(self, event):
            raise ValueError('PRIVATE message contents')

    hub = ConversationEventHub()
    hub.set_loop(Loop())
    hub._subscribers['synthetic'].add(FailedQueue())
    hub.publish('synthetic', {'text': 'PRIVATE'})
    assert 'event_listener_delivery_failed' in caplog.text
    assert 'PRIVATE' not in caplog.text


def test_stopped_event_loop_does_not_mutate_listener_queue():
    class StoppedLoop:
        def is_running(self):
            return False

    hub = ConversationEventHub()
    pending = asyncio.Queue()
    hub._subscribers['synthetic'].add(pending)
    hub.set_loop(StoppedLoop())
    hub.publish('synthetic', {'type': 'message.created'})
    assert pending.empty()


@pytest.mark.parametrize('probe', [runtime.available, runtime.has_allowance])
def test_failed_policy_probe_denies_dispatch_and_logs_category(monkeypatch, caplog, probe):
    @contextmanager
    def failed():
        raise RuntimeError('PRIVATE database credentials')
        yield  # pragma: no cover

    monkeypatch.setattr(runtime, 'connection', failed)
    assert probe() is False
    assert 'check_failed' in caplog.text
    assert 'PRIVATE' not in caplog.text


def test_failed_sanitization_is_visible_without_returning_source(monkeypatch, caplog):
    def failed(value):
        raise ValueError('PRIVATE payload')

    monkeypatch.setattr(runtime, 'sanitize', failed)
    assert runtime.bounded({'text': 'PRIVATE'}) == {'output': '[SANITIZATION_FAILED]'}
    assert 'ai_telemetry_sanitization_failed' in caplog.text
    assert 'PRIVATE' not in caplog.text
