import test from 'node:test';
import assert from 'node:assert/strict';
import { requestJson } from '../lib/request.js';
import { collectPages, priceBounds } from '../lib/pagination.js';
import { announceAuth } from '../lib/staff.js';

test('HTTP errors preserve status, give recovery, and never auto-retry writes', async () => {
  const original = globalThis.fetch;
  try {
    for (const status of [400,401,403,404,409,429,500,503]) {
      let calls = 0;
      globalThis.fetch = async () => { calls++; return new Response('<html>gateway failure</html>', { status, headers: { 'Retry-After':'37' } }); };
      await assert.rejects(requestJson('/synthetic', { method:'POST' }), error => error.status === status && error.message.length > 15 && (status !== 429 || error.retryAfter === 37));
      assert.equal(calls, 1);
    }
  } finally { globalThis.fetch = original; }
});

test('timeout includes reading the body; network, invalid success and cancellation remain distinct', async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };
    await assert.rejects(requestJson('/synthetic'), error => error.code === 'NETWORK');
    globalThis.fetch = async () => new Response('bad JSON');
    await assert.rejects(requestJson('/synthetic'), /không hợp lệ/);
    globalThis.fetch = async (_url, {signal}) => ({ ok:true, text:() => new Promise((_, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Aborted','AbortError')), {once:true});
    }) });
    await assert.rejects(requestJson('/synthetic', {}, {timeoutMs:10}), error => error.code === 'TIMEOUT');
    const controller = new AbortController();
    const promise = requestJson('/synthetic', {signal:controller.signal});
    await Promise.resolve(); controller.abort();
    await assert.rejects(promise, error => error.name === 'AbortError' && !error.code?.includes?.('TIMEOUT'));
  } finally { globalThis.fetch = original; }
});

test('pagination handles 1000 items, refuses cycles and malformed pages, and respects cancellation', async () => {
  const items = await collectPages(async offset => ({items:Array.from({length:100},(_,i)=>offset+i),next_offset:offset<900?offset+100:null}));
  assert.equal(items.length,1000); assert.equal(new Set(items).size,1000);
  await assert.rejects(collectPages(async () => ({items:[],next_offset:0})), /không tiến lên/);
  await assert.rejects(collectPages(async () => ({items:null,next_offset:null})), /không hợp lệ/);
  const controller=new AbortController();controller.abort();
  await assert.rejects(collectPages(async () => {assert.fail('must not fetch');}, {signal:controller.signal}), {name:'AbortError'});
  assert.deepEqual(priceBounds('invalid','Infinity'),[1e9,8e9]);
  assert.deepEqual(priceBounds(-1,1),[1e9,1.1e9]);
  assert.deepEqual(priceBounds(9e9,2e9),[7.9e9,8e9]);
});

test('blocked storage cannot turn an acknowledged login into a failure', () => {
  const original = {window:globalThis.window,localStorage:globalThis.localStorage,CustomEvent:globalThis.CustomEvent};
  const events=[];
  globalThis.window={dispatchEvent:event=>events.push(event)};
  globalThis.localStorage={setItem:()=>{throw new Error('SecurityError');}};
  globalThis.CustomEvent=class {constructor(type,{detail}) {this.type=type;this.detail=detail;}};
  try { announceAuth({id:'synthetic',password:'private'}); assert.deepEqual(events[0].detail,{id:'synthetic'}); }
  finally { Object.assign(globalThis, original); }
});
