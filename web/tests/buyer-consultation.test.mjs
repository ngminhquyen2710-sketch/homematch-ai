import test from 'node:test';
import assert from 'node:assert/strict';
import { buyerFlow, mergeBuyerMessages, expireRecommendationMessages } from '../lib/buyer-consultation.js';

const proposal = { kind: 'CRITERIA_PROPOSAL', payload: { proposal_id: 'p1', status: 'PENDING' } };
const confirmation = { sender_role: 'CUSTOMER', kind: 'CRITERIA_CONFIRMED', payload: { proposal_id: 'p1' } };
const publication = { kind: 'RECOMMENDATION', payload: { status: 'CURRENT' } };

test('an expired no-match assessment stops current journey evidence without losing history',()=>{
  const deadline=Date.parse('2026-10-09T07:00:00Z');
  const assessment={...publication,payload:{status:'CURRENT',source_fresh_until:new Date(deadline).toISOString(),items:[]}};
  const messages=[proposal,confirmation,assessment];
  assert.equal(expireRecommendationMessages(messages,deadline-1),messages);
  const expired=expireRecommendationMessages(messages,deadline);
  assert.equal(expired[2].payload.status,'EXPIRED');
  assert.equal(buyerFlow(expired).currentStep,2);
  assert.equal(expired[0],proposal);assert.equal(expired[1],confirmation);
  assert.deepEqual(expired[2].payload.items,[]);
});

test('progress requires current public evidence, not an old proposal or failed send', () => {
  assert.equal(buyerFlow([]).currentStep, 0);
  assert.equal(buyerFlow([proposal]).currentStep, 1);
  assert.equal(buyerFlow([proposal, confirmation]).currentStep, 2);
  assert.equal(buyerFlow([proposal, confirmation, publication]).currentStep, 3);
  assert.equal(buyerFlow([proposal, confirmation, publication, { sender_role: 'CUSTOMER', kind: 'TEXT', failed: true }]).currentStep, 3);
  assert.equal(buyerFlow([proposal, confirmation, publication, { sender_role: 'CUSTOMER', kind: 'TEXT' }]).currentStep, 0);
  assert.equal(buyerFlow([proposal, confirmation, publication, { sender_role: 'CUSTOMER', kind: 'TEXT' }, { sender_role: 'CUSTOMER', kind: 'CALLBACK_REQUEST' }]).currentStep, 0);
  const newer = { ...proposal, payload: { proposal_id: 'p2', status: 'PENDING' } };
  assert.equal(buyerFlow([proposal, confirmation, newer]).currentStep, 1);
});

test('timeline refresh retains an unacknowledged message until the server confirms its identity', () => {
  const failed = { id: 'optimistic', client_message_id: 'same-command', failed: true, text: 'Needs' };
  assert.deepEqual(mergeBuyerMessages([], [failed]), [failed]);
  const acknowledged = { id: 'persisted', client_message_id: 'same-command', text: 'Needs' };
  assert.deepEqual(mergeBuyerMessages([acknowledged], [failed]), [acknowledged]);
});
