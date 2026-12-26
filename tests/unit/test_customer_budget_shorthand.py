"""Money punctuation must not change a buyer's budget across intake turns."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sale_ai'))
from ai.extractor import latest_customer_facts


@pytest.mark.parametrize('amount,expected', [('4 tỷ 5', 4_500_000_000), ('4 tỷ 500', 4_500_000_000),
                                           ('3 tỉ 25', 3_250_000_000)])
@pytest.mark.parametrize('punctuation', [', ưu tiên gần trường học', '. Ưu tiên gần trường học', '; gần trường', ''])
def test_trailing_punctuation_preserves_shorthand_fraction(amount, expected, punctuation):
    messages = [{'role': 'customer', 'text': 'Nhà 3pn tầm ' + amount + punctuation},
                {'role': 'sale', 'text': 'Ngân sách tối đa 4 tỷ'},
                {'role': 'customer', 'text': 'Quận Bắc Từ Liêm'},
                {'role': 'customer', 'text': 'Như tôi đã đề cập'},
                {'role': 'customer', 'text': 'ok'}]
    assert latest_customer_facts(messages)['budget_max'] == expected
    assert latest_customer_facts(messages)['bedrooms_min'] == 3


@pytest.mark.parametrize('detail', ['3 phòng ngủ', '3pn', '5 người', '5 tầng', '50 m2', '3 căn'])
def test_other_numeric_fields_do_not_become_a_budget_fraction(detail):
    assert latest_customer_facts([{'role': 'customer', 'text': 'Ngân sách 4 tỷ ' + detail}])['budget_max'] == 4_000_000_000


def test_customer_budget_revision_still_overrides_the_original_amount():
    assert latest_customer_facts([
        {'role': 'customer', 'text': 'Nhà 3pn tầm 4 tỷ 5, gần trường học'},
        {'role': 'customer', 'text': 'Giảm ngân sách xuống 4 tỷ, vẫn giữ 3pn'},
    ])['budget_max'] == 4_000_000_000


@pytest.mark.parametrize('text,hard', [
    ('Nhà 3pn tầm 4 tỷ 5, ưu tiên gần trường học', True),
    ('Nhà 3pn và ưu tiên gần trường học', True),
    ('Ưu tiên 3pn, gần trường học', False),
    ('Nếu được 3 phòng ngủ, gần trường học', False),
    ('Bắt buộc 3pn, ưu tiên gần trường học', True),
    ('Ưu tiên gần trường học; 3pn', True),
])
def test_bedroom_requirement_is_scoped_to_its_own_clause(text, hard):
    facts = latest_customer_facts([{'role': 'customer', 'text': text},
                                   {'role': 'sale', 'text': 'Ưu tiên 2 phòng ngủ'},
                                   {'role': 'customer', 'text': 'ok'}], include_bedroom_hard=True)
    assert facts['bedrooms_min'] == 3 and facts['bedrooms_hard'] is hard


def test_existing_sales_fact_payload_does_not_acquire_a_new_override():
    assert 'bedrooms_hard' not in latest_customer_facts([{'role': 'customer', 'text': 'Nhà 3pn, gần trường học'}])
