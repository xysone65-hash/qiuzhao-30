// Run with Node 20+. Exercise the actual single-page scripts with a small DOM and fake bridge.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {test} = require('node:test');
const source = fs.readFileSync(path.join(__dirname,'../index.html'),'utf8').split('<script>')[1].split('</script>')[0];

function harness({packaged=false,bridge=true}={}) {
  const elements = new Map(), events = {}, calls = [], store = new Map();
  const canvas = new Proxy({}, {get:() => () => {}});
  const node = id => {
    if (!elements.has(id)) elements.set(id, {
      open:false, id, children:[], style:{setProperty(){}}, dataset:{}, classList:{toggle(){},add(){},remove(){}},
      showModal(){ this.open=true; }, close(){ this.open=false; },
      getContext:()=>canvas, getBoundingClientRect:()=>({width:360,height:720}),
      addEventListener(){},setAttribute(){},append(){},focus(){},querySelectorAll(){return []}
    });
    return elements.get(id);
  };
  let slot='a'.repeat(64), reloads=0, serial=0;
  const tap={
    login:({success})=>success({code:'code'+(++serial),errno:0}),
    checkSession:({success})=>success({errno:0})
  };
  const browser = {
    window:{addEventListener(){},tap:bridge ? tap : undefined},
    location:{href:'https://example.invalid/game/',search:'',reload(){ reloads++; }},
    document:{
      getElementById:node,querySelectorAll:()=>[],createElement:()=>node(Symbol()),body:node('body'),
      querySelector:s=>s.includes('tap-api-base') ? (packaged ? {content:'https://api.invalid/analytics/'} : null) : node(s),
      addEventListener:(name,fn)=>{ (events[name]??=[]).push(fn); }
    },
    localStorage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)},
    fetch: async (url,options) => {
      calls.push([url.href,options]);
      return {ok:true,json:async()=>url.pathname.endsWith('/login') ? {slot,token:'test-token'} : {valid:true}};
    },
    URL,URLSearchParams,AbortController,AbortSignal,crypto,console,performance,
    setTimeout(){},clearTimeout(){},setInterval(){},clearInterval(){},matchMedia:()=>({matches:true}),
    requestAnimationFrame(){}, getComputedStyle:()=>({getPropertyValue:()=>''})
  };
  vm.createContext(browser);
  const run = s => vm.runInContext(s,browser);
  run(source);
  return {node,run,calls,tap,store,login:()=>node('tap-enter').onclick(),
    changeAccount:()=>{slot='b'.repeat(64)},reloaded:()=>reloads,
    resume:async()=>{events.visibilitychange.forEach(fn=>fn()); await new Promise(setImmediate);}};
}

test('web stays anonymous and keeps its save key',()=>{
  const h=harness({bridge:false});
  assert.equal(h.node('tap-auth').open,false);
  assert.equal(h.node('privacy-dialog').open,true);
  assert.equal(h.run('saveKey'),'qiuzhao-gameplay-rc1:save');
  assert.equal(h.calls.length,0);
});

test('packaged game cannot enter without bridge',async()=>{
  const h=harness({packaged:true,bridge:false});
  await h.login();
  assert.equal(h.node('tap-auth').open,true);
  assert.equal(h.calls.length,0);
  assert.equal(h.run('state'),undefined);
});

test('login uses code once and gates optional analytics separately',async()=>{
  const h=harness({packaged:true});
  assert.equal(h.calls.length,0);
  assert.equal(h.node('tap-auth').open,true);
  await Promise.all([h.login(),h.login()]);
  assert.equal(h.calls.length,1);
  assert.equal(h.calls[0][0],'https://api.invalid/analytics/tap/login');
  assert.deepEqual(JSON.parse(h.calls[0][1].body),{code:'code1'});
  assert.equal(h.node('privacy-dialog').open,true);
  h.node('consent-decline').onclick();
  assert.equal(h.run('state.phase'),'splash');
  assert.equal(h.calls.length,1);
  assert.equal(h.run('saveKey'),'qiuzhao-gameplay-rc1:save:tap:'+'a'.repeat(64));
  assert.ok(!Array.from(h.store.values()).join('').includes('test-token'));
  await h.resume();
  assert.equal(h.calls[1][1].headers.Authorization,'Bearer test-token');
  assert.equal(h.calls[1][0],'https://api.invalid/analytics/tap/check');
});

test('cancel, retry, invalid session and account change',async()=>{
  const h=harness();
  const login=h.tap.login;
  h.tap.login=({fail})=>fail({});
  await h.login();
  assert.equal(h.node('tap-auth').open,true);
  assert.equal(h.node('tap-enter').disabled,false);
  h.tap.login=login;
  await h.login();
  h.tap.checkSession=({fail})=>fail({});
  await h.resume();
  assert.equal(h.node('tap-auth').open,true);
  h.changeAccount();
  await h.login();
  assert.equal(h.reloaded(),1);
  assert.notEqual(h.run('saveKey').slice(-64),'b'.repeat(64));
});
