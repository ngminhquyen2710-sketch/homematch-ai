import test from 'node:test';
import assert from 'node:assert/strict';
import { quotaLabel, salesAiError } from '../lib/sales-ai-status.js';

test('sales see plain quota exhaustion and admin-disabled notices', () => {
  assert.match(salesAiError(new Error('PROVIDER_BUDGET_UNAVAILABLE')), /Hạn mức AI đã hết/);
  assert.match(salesAiError(new Error('ACTOR_ACTION_CAP_EXHAUSTED')), /vẫn có thể chat/);
  assert.match(salesAiError(new Error('AUTOMATIC_ANALYSIS_DISABLED')), /Quản trị viên đang tắt/);
  assert.equal(quotaLabel({remaining:0}), 'Hạn mức AI còn lại: 0 lượt');
  assert.doesNotMatch(salesAiError(new Error('unhandled internal policy detail')), /internal policy/);
});
