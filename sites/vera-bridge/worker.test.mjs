import assert from 'node:assert/strict';
import {test} from 'node:test';
import worker from './worker.mjs';

const env = {VERA_SITE_OWNER_ID:'sample-owner', VERA_WORK_TOKEN:'sample-source-token'};
function call(method, params, identity = 'sample-owner', config = env) {
  const headers = {'Content-Type':'application/json'};
  if (identity) headers['oai-authenticated-user-id'] = identity;
  return worker.fetch(new Request('https://site.example/mcp', {
    method:'POST',headers,body:JSON.stringify({jsonrpc:'2.0',id:1,method,params})
  }), config);
}

test('Site discovery exposes scoped tools and blocks other identities', async () => {
  const discovery = await (await call('server/discover')).json();
  assert.deepEqual(discovery.result.supportedVersions,['2026-07-28']);
  const listing = await (await call('tools/list')).json();
  assert.equal(listing.result.tools.length,9);
  const denied = await (await call('tools/call',{name:'list_tasks'},'other-owner')).json();
  assert.equal(denied.result.isError,true);
  const absent = await (await call('tools/call',{name:'read_results'},null)).json();
  assert.equal(absent.result.isError,true);
});

test('Two scheduled-style reads resume from the persisted consumer cursor', async t => {
  const fetch = t.mock.method(globalThis,'fetch',async (url, req) => {
    assert.equal(new URL(url).origin,'https://lawyer-booking-api.onrender.com');
    assert.equal(req.redirect,'error');
    assert.equal(req.headers.Authorization,'Bearer '+env.VERA_WORK_TOKEN);
    const cursor = Number(new URL(url).searchParams.get('after'));
    return Response.json(cursor === 0 ? {
      results:[{cursor:7, source_id:'demo:1', decisions:['確認日期']}],next_cursor:7
    } : {results:[],next_cursor:7});
  });
  const read = async after => {
    const response = await (await call('tools/call',{name:'read_results',arguments:{after}})).json();
    return JSON.parse(response.result.content[0].text);
  };
  const first = await read(0);
  const stored = JSON.parse(JSON.stringify({after:first.next_cursor}));
  assert.equal(first.results.length,1);
  assert.deepEqual((await read(stored.after)).results,[]);
  assert.equal(fetch.mock.callCount(),2);
});

test('Hosted bridge separates reading work from persisting a completed cursor',async t=>{
  const seen=[];
  t.mock.method(globalThis,'fetch',async(url,request)=>{
    seen.push([new URL(url).pathname,request.method,request.body]);
    return Response.json({acknowledged:request.method==='PUT'?8:0});
  });
  const invoke=async(name,args)=>(await (await call('tools/call',{name,arguments:args})).json()).result;
  const read=await invoke('resume_work',{consumer:'vera-qa'});
  assert.equal(JSON.parse(read.content[0].text).acknowledged,0);
  const completed=await invoke('ack_results',{consumer:'vera-qa',after:0,cursors:[8]});
  assert.equal(JSON.parse(completed.content[0].text).acknowledged,8);
  assert.deepEqual(seen,[['/api/v1/work/inbox/vera-qa','GET',undefined],
    ['/api/v1/work/inbox/vera-qa','PUT','{"after":0,"cursors":[8]}']]);
  assert.equal((await invoke('resume_work',{consumer:'https://invalid.example'})).isError,true);
});

test('request_call uses the scoped route and no caller-supplied device or return permission',async t=>{
  const task_id='12345678-1234-4234-8234-123456789abc';
  t.mock.method(globalThis,'fetch',async(url,req)=>{
    assert.equal(new URL(url).pathname,'/api/v1/work/tasks/'+task_id+'/request-call');
    assert.equal(req.method,'POST');
    assert.deepEqual(JSON.parse(req.body),{due_at:1800000000});
    return Response.json({state:'queued'});
  });
  const response=await (await call('tools/call',{name:'request_call',arguments:{task_id,due_at:1800000000}})).json();
  assert.equal(JSON.parse(response.result.content[0].text).state,'queued');
});

test('Explicit Booking origin is accepted; suspended or foreign origins never receive credentials',async t=>{
  const fetch=t.mock.method(globalThis,'fetch',async(url,req)=>{
    assert.equal(new URL(url).origin,'https://lawyer-booking-api.onrender.com');
    assert.equal(req.headers.Authorization,'Bearer '+env.VERA_WORK_TOKEN);
    return Response.json({tasks:[]});
  });
  const invoke=async origin=>(await (await call('tools/call',{name:'list_tasks'},'sample-owner',{...env,VERA_API_ORIGIN:origin})).json()).result;
  assert.equal((await invoke('https://lawyer-booking-api.onrender.com/')).isError,undefined);
  assert.equal((await invoke('https://publish-task.onrender.com')).isError,true);
  assert.equal((await invoke('https://lawyer-booking-api.onrender.com.attacker.example')).isError,true);
  assert.equal(fetch.mock.callCount(),1);
});
test('Only allowlisted diagnostics are forwarded, not private upstream response content',async t=>{
  const fetch=t.mock.method(globalThis,'fetch',async()=>Response.json({code:'DATA_KEY_UNAVAILABLE',error:'do-not-forward'},{status:503}));
  const invoke=async()=>(await (await call('tools/call',{name:'list_tasks'})).json()).result.content[0].text;
  assert.match(await invoke(),/503.*金鑰/);
  fetch.mock.mockImplementation(async()=>Response.json({code:'unknown',error:'do-not-forward'},{status:503}));
  const msg=await invoke();
  assert.match(msg,/503/);assert.doesNotMatch(msg,/do-not-forward/);
  fetch.mock.mockImplementation(async()=>Response.json({error:'do-not-forward'},{status:401}));
  assert.match(await invoke(),/401.*認證/);
});
