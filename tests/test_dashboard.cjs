const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../web/app/app.js'), 'utf8');
const start = source.indexOf('  async function loadLogs() {');
const end = source.indexOf("  for(const kind of ['services','levels'])", start);
assert.ok(start > 0 && end > start);
function harness() {
  const requests = [], renders = [];
  let selection = 'info';
  const context = vm.createContext({
    selectedLogs: kind => kind === 'services' ? ['proxy'] : selection ? [selection] : [],
    logQuery: () => selection,
    api: () => new Promise((resolve, reject) => requests.push({resolve, reject})),
    text: (_, value) => renders.push(value),
    record: value => renders.push(value)
  });
  vm.runInContext('let logRequestId=0, logLines=[]; function drawLogs(){record(JSON.stringify(logLines));}\n' + source.slice(start, end) + '\nthis.load=loadLogs;', context);
  return {requests, renders, load: context.load, select: value => {selection=value;}};
}
test('late response cannot overwrite a newer filter selection', async () => {
  const h=harness(), first=h.load(); h.select('warning'); const second=h.load();
  h.requests[1].resolve({lines:['warning']}); await second;
  h.requests[0].resolve({lines:['info']}); await first;
  assert.equal(h.renders.at(-1),'["warning"]');
});
test('deselecting all invalidates a pending response', async () => {
  const h=harness(), first=h.load(); h.select(''); await h.load();
  h.requests[0].resolve({lines:['info']}); await first;
  assert.equal(h.renders.at(-1),'[]');
});
test('stale errors cannot replace a successful newer response', async () => {
  const h=harness(), first=h.load(); h.select('error'); const second=h.load();
  h.requests[1].resolve({lines:['error']}); await second;
  h.requests[0].reject(Error('old timeout')); await first;
  assert.equal(h.renders.at(-1),'["error"]');
});

test('another browser never opens the transaction guard', () => {
  const a=source.indexOf('  function showTrial() {'), b=source.indexOf('  async function guardTick()',a);
  const context=vm.createContext({trial:{web_changed:true,can_manage:false}});
  vm.runInContext(source.slice(a,b)+';this.show=showTrial;',context);
  assert.doesNotThrow(()=>context.show());
});

test('initial cover sizing reserves space for the final enlarged title and footer', () => {
  const a=source.indexOf('  let layoutPending=false;'),b=source.indexOf("  addEventListener('resize',layout)",a);
  assert.ok(a>0&&b>a);
  for(const details of [0,100]) {
    const vars=new Map();
    const head={clientHeight:82},foot={clientHeight:65},main={clientWidth:1100,clientHeight:1170},hero={};
    const track={getBoundingClientRect:()=>({height:parseFloat(vars.get('--vp-responsive-title')||48)*1.06+25+details})};
    for(const item of [head,foot])item.getBoundingClientRect=()=>({height:item.clientHeight});
    const root={querySelector:name=>({'.vp-head':head,'.vp-foot':foot,'.vp-main':main,'.vp-hero':hero,'.vp-trackinfo':track})[name],style:{setProperty:(key,value)=>vars.set(key,value)}};
    const context=vm.createContext({root,page:'playing',prefs:{displayOnly:false},innerHeight:1317,requestAnimationFrame:fn=>fn(),getComputedStyle:el=>({display:'block',paddingTop:el===main?'32px':el===hero?'10px':'0px',paddingBottom:el===main?'32px':el===hero?'35px':'0px',paddingLeft:'32px',paddingRight:'32px',rowGap:'28px'})});
    vm.runInContext(source.slice(a,b)+';layout();',context);
    const occupied=parseFloat(vars.get('--vp-responsive-cover'))+track.getBoundingClientRect().height+82+65+64+45+28;
    assert.ok(occupied<=1317,'Footer must fit after title font enlargement: '+occupied);
  }
});

test('native audio URL stays HTTP even when web UI uses HTTPS', () => {
  const a=source.indexOf('  function streamOrigin('),b=source.indexOf('  function render()',a);
  assert.ok(a>0&&b>a);
  const context=vm.createContext({location:{protocol:'https:'}});
  vm.runInContext(source.slice(a,b)+';this.address=streamAddress;',context);
  const settings={base:'',port:8001,mount:'vinyl.mp3'};
  assert.equal(context.address(settings,'vinylpi.example.net'),'http://vinylpi.example.net:8001/vinyl.mp3');
  assert.equal(context.address({...settings,base:'https://audio.example.net'},'vinylpi.example.net'),'https://audio.example.net/vinyl.mp3');
  assert.equal(context.address(settings,'[::1]'),'http://[::1]:8001/vinyl.mp3');
  assert.equal(context.address({...settings,https_host:'vinylpi.example.net',https_enabled:true},'192.168.1.10'),'http://vinylpi.example.net:8001/vinyl.mp3');
  assert.equal(context.address({...settings,https_host:'fd00::5'},'192.168.1.10'),'http://[fd00::5]:8001/vinyl.mp3');
});

function artworkErrorHarness(stale=false) {
  const a=source.indexOf('img.onerror=()=>{'),b=source.indexOf(';art.append(img)',a);
  assert.ok(a>0&&b>a);
  const classes=new Set(['vp-art','vp-live-art']),attributes={};let replacements=0;
  const art={classList:{remove:value=>classes.delete(value),add:value=>classes.add(value)},replaceChildren:()=>{replacements++;},setAttribute:(key,value)=>attributes[key]=value};
  const img={parentElement:stale?null:art};
  vm.runInNewContext(source.slice(a,b),{art,img,document:{createElement:()=>({})}});
  img.onerror();return {classes,attributes,replacements};
}
test('failed artwork restores the themed record placeholder',()=>{
  const h=artworkErrorHarness();assert.ok(h.classes.has('vp-idle-art'));assert.ok(!h.classes.has('vp-live-art'));assert.equal(h.attributes['aria-label'],'Artwork unavailable');assert.equal(h.replacements,1);
});
test('an old failed image cannot replace a newer track cover',()=>{
  const h=artworkErrorHarness(true);assert.equal(h.replacements,0);assert.ok(h.classes.has('vp-live-art'));
});

function powerPollHarness(name) {
  const a=source.indexOf('  async function poll() {'),b=source.indexOf('  let layoutPending=false;',a);
  assert.ok(a>0&&b>a);
  const messages=[], guard={open:true,close(){this.open=false;}};
  let response={boot_id:'before',action:null};
  const context=vm.createContext({
    api:async()=>{if(response instanceof Error)throw response;return response;},
    $:()=>guard,toast:value=>messages.push(value),render:()=>{},
    loadLogs:()=>{throw Error('Not on logs page');},
    session:{csrf:null},page:'playing'
  });
  vm.runInContext('let polling=false,live={boot_id:"before"},online=true,power='+JSON.stringify({name,boot:'before'})+';\n'+source.slice(a,b)+';this.poll=poll;this.state=()=>({power,online});',context);
  return {poll:context.poll,state:context.state,guard,messages,respond:value=>{response=value;}};
}
for(const action of ['reboot','shutdown']) {
  test(action+' guard stays open during shutdown/offline and closes only after a new boot',async()=>{
    const h=powerPollHarness(action);
    await h.poll();assert.equal(h.guard.open,true);assert.ok(h.state().power);
    h.respond(Error('Device offline'));await h.poll();assert.equal(h.guard.open,true);assert.equal(h.state().online,false);
    h.respond({boot_id:'after',action:null});await h.poll();assert.equal(h.guard.open,false);assert.equal(h.state().power,null);assert.equal(h.state().online,true);assert.equal(h.messages.length,1);
    await h.poll();assert.equal(h.messages.length,1,'recovery message appears once');
  });
  test(action+' guard does not mistake missing boot identity for recovery',async()=>{
    const h=powerPollHarness(action);h.respond({action:null});await h.poll();
    assert.equal(h.guard.open,true);assert.ok(h.state().power);assert.equal(h.messages.length,0);
  });
}

test('a prefilled automatic stream origin is saved as automatic rather than a custom override',()=>{
  const a=source.indexOf('  function draft()'),b=source.indexOf('  function settingsImpact()',a);
  const inputs={'vp-setting-base-auto':{checked:true},'vp-setting-base':{value:'http://vinylpi.example.net:8001'},'vp-setting-port':{value:'8001'},'vp-setting-https_host':{value:'vinylpi.example.net'}};
  const context=vm.createContext({fields:['base','port','https_host'],booleanFields:new Set(),numeric:new Set(['port']),$:key=>inputs[key]});
  vm.runInContext(source.slice(a,b)+';this.draft=draft;',context);
  assert.equal(context.draft().base,'');
  inputs['vp-setting-base-auto'].checked=false;
  assert.equal(context.draft().base,'http://vinylpi.example.net:8001');
});
