import pytest

from src.services.ai_chat_agreement import _AGREEMENT


@pytest.mark.parametrize('text', ['ok', 'Okay!', 'đồng ý', 'Vâng', 'Được, tìm giúp tôi nhé', 'ok tìm luôn', 'Dạ được ạ'])
def test_explicit_ai_summary_agreement(text):
    assert _AGREEMENT.fullmatch(text)


@pytest.mark.parametrize('text', ['chưa', 'không', 'ok nhưng ngân sách 6 tỷ', 'Có căn nào gần trường?',
                                 '3 phòng ngủ', 'Tôi muốn sửa nhu cầu', 'tìm luôn', 'ok bỏ trường học'])
def test_refusal_corrections_and_direct_search_do_not_confirm_a_summary(text):
    assert not _AGREEMENT.fullmatch(text)


@pytest.mark.parametrize('case', ['imported-history', 'missing-operation', 'different-reply', 'newer-sale-proposal', 'newer-ai-summary'])
def test_unverified_or_superseded_history_cannot_create_confirmation(monkeypatch, case):
    from types import SimpleNamespace

    from src.services import ai_chat_agreement as agreement

    summary = 'Dạ em ghi nhận ngân sách tối đa 4.5 tỷ. ' + agreement.SEARCH_CONFIRMATION
    rows = [{'sender_role': 'ASSISTANT', 'text': summary, 'seq': 2,
             'client_message_id': 'chatbot:10800000-0000-4000-8000-000000000001'},
            {'sender_role': 'CUSTOMER', 'text': 'ok', 'seq': 3}]
    if case == 'imported-history':
        rows[0]['client_message_id'] = 'imported-client-message'
    if case == 'newer-ai-summary':
        rows.append({**rows[0], 'seq': 4})

    class Connection:
        def execute(self, query, params):
            if 'FROM conversations cv' in query:
                value = {'requirement_version': None, 'status': 'OPEN'}
            elif 'FROM criteria_proposals' in query:
                value = {'id': 'new-proposal'} if case == 'newer-sale-proposal' else None
            elif 'FROM messages' in query:
                return SimpleNamespace(fetchall=lambda: rows)
            elif 'FROM usage_operations' in query:
                assert params[1:3] == ('conversation', 'chatbot:conversation')
                value = {'encrypted_result': 'output'} if case == 'different-reply' else None
            else:
                pytest.fail('Unverified history must not write requirements')
            return SimpleNamespace(fetchone=lambda: value)

    monkeypatch.setattr(agreement.job_service, 'decrypt', lambda value: {'reply': 'Another response', 'kind': 'ask', 'criteria': {}})
    monkeypatch.setattr(agreement.conversation_service, 'write_confirmed_revision', lambda *args, **kwargs: pytest.fail('No verified agreement'))
    assert agreement.recover(Connection(), 'conversation') is None
