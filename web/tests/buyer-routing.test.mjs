import {test} from 'node:test';
import assert from 'node:assert/strict';
import {buyerHref,agencyPrefix} from '../lib/agency.js';
import {proxyConversationEvents} from '../lib/conversation-proxy.js';

test('buyer links retain their agency without rewriting staff or global service links',()=>{
  const path='/agencies/team1/chat';
  assert.equal(agencyPrefix(path),'/agencies/team1');
  for(const [href,expected] of [['/','/agencies/team1'],['/homes/a?x=1','/agencies/team1/homes/a?x=1'],['/chat?unit_id=a','/agencies/team1/chat?unit_id=a'],['/about','/agencies/team1/about']])assert.equal(buyerHref(href,path),expected);
  for(const href of ['/staff/chat','/workspace','/agency','/pricing','/agencies/other/chat','https://example.com','//example.com'])assert.equal(buyerHref(href,path),href);
  assert.equal(buyerHref('/chat','/homes'),'/chat');
  assert.equal(agencyPrefix('/agencies/team1-'),'/agencies/team1-');
});

test('root buyer SSE forwards the reviewed public host to the trusted API proxy',async()=>{
  const original=globalThis.fetch;let forwarded;
  globalThis.fetch=async(url,options)=>{forwarded=options.headers;return new Response('event: ready\ndata: {}\n\n',{headers:{'Content-Type':'text/event-stream'}});};
  try{
    const response=await proxyConversationEvents(new Request('https://buyer.example/api/hm/conversations/one/events?role=customer'), 'one');
    assert.equal(response.status,200);
    assert.equal(forwarded.get('x-forwarded-host'),'buyer.example');
  }finally{globalThis.fetch=original;}
});


test('public helpers explicitly separate a buyer tab from a staff tab',async()=>{
  const {api}=await import('../lib/api.js');
  const originalFetch=globalThis.fetch,originalWindow=globalThis.window;const seen=[];
  globalThis.fetch=async(url,options)=>{seen.push({url,role:options.headers['X-HomeMatch-Role']});return new Response('{}',{headers:{'Content-Type':'application/json'}});};
  try{
    globalThis.window={location:{pathname:'/chat'}};
    await api('/catalog/properties');
    globalThis.window.location.pathname='/staff/chat';
    await api('/catalog/properties');
    globalThis.window.location.pathname='/agencies/team1/chat';
    await api('/catalog/properties');
    assert.deepEqual(seen,[{url:'/api/hm/catalog/properties',role:'CUSTOMER'},{url:'/api/hm/catalog/properties',role:'SALE'},{url:'/api/hm/agencies/team1/catalog/properties',role:'CUSTOMER'}]);
  }finally{globalThis.fetch=originalFetch;if(originalWindow===undefined)delete globalThis.window;else globalThis.window=originalWindow;}
});
