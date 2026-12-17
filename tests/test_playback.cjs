const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../web/app/playback.js'),'utf8');
function harness(){
  const start=source.indexOf('  async function read() {'),end=source.indexOf('  async function change(',start);
  assert.ok(start>0&&end>start);
  const requests=[],renders=[],message={textContent:''};
  const context=vm.createContext({document:{hidden:false},request:()=>new Promise((resolve,reject)=>requests.push({resolve,reject})),$:()=>message,render:()=>renders.push(context.value())});
  vm.runInContext('let reading=false,changing=false,revision=0,state=null,readPromise=null;'+source.slice(start,end)+';this.read=read;this.value=()=>state;this.changed=value=>{revision++;state=value;};',context);
  return {requests,renders,message,read:context.read,changed:context.changed,value:context.value};
}
test('a late player poll cannot replace the state after a control action',async()=>{
  const h=harness(),pending=h.read();h.changed({session:'new-player'});
  h.requests[0].resolve({session:'old-player'});await pending;
  assert.equal(h.value().session,'new-player');assert.equal(h.renders.length,0);
});
test('a stale polling failure cannot overwrite newer playback feedback',async()=>{
  const h=harness(),pending=h.read();h.changed({session:'new-player'});h.message.textContent='Playing';
  h.requests[0].reject(Error('Old request failed'));await pending;
  assert.equal(h.message.textContent,'Playing');
});

test('refreshing device rows does not turn their click into an outside click',()=>{
  const listeners={},dialog={open:true},trigger={},closed=[];
  const context=vm.createContext({document:{addEventListener:(type,handler)=>listeners[type]=handler},dialog,$:()=>trigger,movePanel:value=>closed.push(value)});
  const handler=source.split('\n').find(line=>line.includes("document.addEventListener('click'"));
  vm.runInContext(handler,context);
  // Rendering has detached the clicked row; its original propagation path remains.
  listeners.click({target:{isConnected:false},composedPath:()=>[{},dialog,{}]});
  assert.deepEqual(closed,[]);
  listeners.click({composedPath:()=>[trigger,{}]});
  assert.deepEqual(closed,[]);
  listeners.click({composedPath:()=>[{},{}]});
  assert.deepEqual(closed,[false]);
});

test('opening the player panel waits for an already pending discovery-state read',async()=>{
  const h=harness(),first=h.read();let completed=false;
  const second=h.read().then(()=>{completed=true;});
  await Promise.resolve();assert.equal(completed,false);assert.equal(h.requests.length,1);
  h.requests[0].resolve({devices:[],protocols:[{available:true}]});
  await Promise.all([first,second]);assert.equal(completed,true);
  assert.equal(h.value().protocols[0].available,true);
});

test('player options in the popover stay inside the playback interaction',()=>{
  const listeners={},dialog={open:true},trigger={},options={},closed=[];
  const context=vm.createContext({document:{addEventListener:(type,handler)=>listeners[type]=handler},dialog,
    $:id=>id==='vp-device-options'?options:trigger,movePanel:value=>closed.push(value)});
  vm.runInContext(source.split('\n').find(line=>line.includes("document.addEventListener('click'")),context);
  listeners.click({composedPath:()=>[{},options,{}]});
  assert.deepEqual(closed,[]);
  listeners.click({composedPath:()=>[{},{}]});
  assert.deepEqual(closed,[false]);
});

test('each unavailable player can be disconnected without volume or mute controls',()=>{
  const start=source.indexOf('  function updatePlayerControls('),end=source.indexOf('  async function read()',start);
  assert.ok(start>0&&end>start);
  const node=()=>({setAttribute(){}}),controls={stop:node(),slider:node(),value:node(),mute:node()};
  const context=vm.createContext({document:{activeElement:null},controls,
    session:{device:{name:'Lost receiver'},phase:'unavailable',owned:false,muted:false}});
  vm.runInContext(source.slice(start,end)+';updatePlayerControls(controls,session,false);',context);
  assert.equal(controls.stop.disabled,false);assert.equal(controls.stop.textContent,'Disconnect');
  assert.equal(controls.slider.disabled,true);assert.equal(controls.mute.disabled,true);
  vm.runInContext('updatePlayerControls(controls,session,true);',context);
  assert.equal(controls.stop.disabled,true);
});

test('active controls are scoped to their player and do not move a slider during a drag',()=>{
  const start=source.indexOf('  function updatePlayerControls('),end=source.indexOf('  async function read()',start);
  const node=()=>({attributes:{},setAttribute(key,value){this.attributes[key]=value;}});
  const controls={stop:node(),slider:node(),value:node(),mute:node()};
  const context=vm.createContext({document:{activeElement:controls.slider},controls,
    session:{device:{name:'Kitchen'},phase:'playing',owned:true,muted:true,volume:25}});
  controls.slider.value=60;controls.value.textContent='60%';
  vm.runInContext(source.slice(start,end)+';updatePlayerControls(controls,session,false);',context);
  assert.equal(controls.stop.textContent,'Stop');assert.equal(controls.stop.attributes['aria-label'],'Stop playback on Kitchen');
  assert.equal(controls.mute.textContent,'Unmute');assert.equal(controls.slider.value,60);
  assert.equal(controls.value.textContent,'60%');
});

test('a connecting player shows progress instead of a disconnect action',()=>{
  const start=source.indexOf('  function updatePlayerControls('),end=source.indexOf('  async function read()',start);
  const node=()=>({attributes:{},setAttribute(key,value){this.attributes[key]=value;}});
  const controls={stop:node(),slider:node(),value:node(),mute:node()};
  const context=vm.createContext({document:{activeElement:null},controls,
    session:{device:{name:'Slow speaker'},phase:'connecting',owned:false,muted:false}});
  vm.runInContext(source.slice(start,end)+';updatePlayerControls(controls,session,true);',context);
  assert.equal(controls.stop.textContent,'Wait…');assert.equal(controls.stop.disabled,true);
  assert.equal(controls.stop.attributes['aria-label'],'Connecting to Slow speaker');
  assert.equal(controls.slider.disabled,true);
});
