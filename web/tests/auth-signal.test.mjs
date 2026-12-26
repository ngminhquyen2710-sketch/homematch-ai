import test from 'node:test';
import assert from 'node:assert/strict';
import { announceAuth } from '../lib/staff.js';

test('auth signal excludes MFA secrets and recovery codes from events and storage', () => {
  const events = [], stored = [];
  const originalWindow = globalThis.window;
  const originalStorage = globalThis.localStorage;
  const originalEvent = globalThis.CustomEvent;
  globalThis.window = { dispatchEvent: event => events.push(event) };
  globalThis.localStorage = { setItem: (...args) => stored.push(args) };
  globalThis.CustomEvent = class { constructor(type, { detail }) { this.type = type; this.detail = detail; } };
  try {
    announceAuth({ id: 'operator', role: 'ADMIN', recovery_codes: ['private-recovery'],
      secret: 'private-secret', challenge: 'private-challenge', code: 'private-code', password: 'private-password' });
    assert.deepEqual(events[0].detail, { id: 'operator', role: 'ADMIN' });
    assert.equal(stored[0][0], 'hm_auth_signal');
    assert.match(stored[0][1], /^\d+$/);
    announceAuth(null);
    assert.equal(events[1].detail, null);
  } finally {
    globalThis.window = originalWindow;
    globalThis.localStorage = originalStorage;
    globalThis.CustomEvent = originalEvent;
  }
});
