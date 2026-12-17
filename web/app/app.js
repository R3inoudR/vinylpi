/* VinylPi live dashboard. No simulated playback, actions or configuration. */
(() => {
  'use strict';
  const root=document.getElementById('vp-design'), $=id=>document.getElementById(id);
  const defaults={theme:'vinyl',showInfo:true,displayOnly:false,wrap:true,plain:false};
  let prefs; try {prefs={...defaults,...JSON.parse(localStorage.getItem('vinylpi-view')||'{}')};} catch {prefs={...defaults};}
  let live=null, session={csrf:null}, online=false, page='playing', artwork=null, pendingAction=null, trial=null, trialUntil=0, power=null;
  let lastIdle=0;
  let polling=false, logLines=[], idleTimer, toastTimer, trialChecking=false;
  const names={stream:'Audio input',icecast:'Audio sharing',recognition:'Song recognition',proxy:'Audio stream',web:'Web interface'};
  const numeric=new Set(['bitrate','interval','port','iceport','webport','httpsport','logdays','logbytes']);
  const fields=['bitrate','interval','rate','channels','port','iceport','webport','httpsport','https_host','proxy_host','http_enabled','https_enabled','mount','base','logdays','logbytes'];
  const systemTheme=matchMedia('(prefers-color-scheme: dark)');
  const remember=()=>{try {localStorage.setItem('vinylpi-view',JSON.stringify(prefs));} catch {}};
  const text=(id,value)=>{const node=$(id);if(node&&node.textContent!==String(value))node.textContent=value;};
  let captionKey='',trackLayoutKey='',logRenderKey='',logRequestId=0;
  const toast=message=>{text('vp-toast',message);$('vp-toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('vp-toast').hidden=true,6500);};
  async function api(path,body) {
    const response=await fetch(path,{cache:'no-store',headers:body?{'Content-Type':'application/json','X-VinylPi-CSRF':session.csrf||''}:{},...(body?{method:'POST',body:JSON.stringify(body)}:{})});
    const data=await response.json();
    if(!response.ok) {throw Error(data.error||'The request could not be completed.');}
    return data;
  }
  function theme() {
    root.style.colorScheme=prefs.theme==='auto'?(systemTheme.matches?'dark':'light'):prefs.theme==='light'?'light':'dark';
    root.dataset.palette=prefs.theme==='auto'?(systemTheme.matches?'vinyl':'light'):prefs.theme;
    root.querySelectorAll('[data-theme-choice]').forEach(button=>button.setAttribute('aria-checked',String(button.dataset.themeChoice===prefs.theme)));
    root.querySelectorAll('[data-theme-choice]').forEach(button=>{const selected=button.dataset.themeChoice===prefs.theme;button.setAttribute('aria-checked',String(selected));button.tabIndex=selected?0:-1;});
    document.body.style.backgroundColor=getComputedStyle(root).backgroundColor;
    document.documentElement.style.backgroundColor=getComputedStyle(root).backgroundColor;
  }
  function navigate(target) {
    page=target;
    for(const key of ['playing','system','logs']) $('vp-'+key).hidden=key!==page;
    root.querySelectorAll('[data-page]').forEach(button=>button.setAttribute('aria-current',button.dataset.page===(page==='logs'?'system':page)?'page':'false'));
    root.dataset.page=page;

    if(page==='logs') loadLogs();
    layout();
  }
  function view() {
    root.classList.toggle('vp-display-only',prefs.displayOnly);
    root.classList.toggle('vp-info-hidden',!prefs.showInfo);
    root.querySelector('.vp-recognized').hidden=!prefs.showInfo;
    $('vp-info-toggle').setAttribute('aria-checked',String(prefs.showInfo));
    if(prefs.displayOnly) navigate('playing');
    wake();layout();remember();
  }
  function wake() {
    root.classList.remove('vp-controls-idle');clearTimeout(idleTimer);
    if(prefs.displayOnly) idleTimer=setTimeout(()=>{
      if(!root.querySelector(':popover-open')&&!root.querySelector('dialog[open]')) root.classList.add('vp-controls-idle');
    },3500);
  }
  ['pointermove','pointerdown','touchstart'].forEach(event=>document.addEventListener(event,wake,{passive:true}));
  document.addEventListener('keydown',event=>{
    if(prefs.displayOnly&&root.classList.contains('vp-controls-idle')&&event.key==='Enter') {event.preventDefault();event.stopImmediatePropagation();wake();return;}
    wake();if(event.key==='Escape'&&prefs.displayOnly&&!root.querySelector('dialog[open]')) {prefs.displayOnly=false;view();}
  },true);
  root.querySelectorAll('[data-page]').forEach(button=>button.onclick=()=>{if(prefs.displayOnly){prefs.displayOnly=false;view();}navigate(button.dataset.page);if($('vp-view-menu').matches(':popover-open'))$('vp-view-menu').hidePopover();});
  $('vp-home').onclick=()=>{prefs.displayOnly=false;view();navigate('playing');};
  $('vp-system-link').onclick=()=>navigate('system');
  $('vp-log-back').onclick=()=>navigate('system');
  $('vp-display-exit').onclick=()=>{prefs.displayOnly=false;view();};
  $('vp-info-toggle').onclick=()=>{prefs.showInfo=!prefs.showInfo;view();};
  $('vp-display-toggle').onclick=()=>{$('vp-view-menu').hidePopover();prefs.displayOnly=true;view();};
  for(const name of ['view']) {
    const menu=$('vp-'+name+'-menu'),trigger=$('vp-'+name+'-toggle');
    trigger.onclick=()=>{menu.togglePopover();};
    menu.addEventListener('toggle',()=>{trigger.setAttribute('aria-expanded',String(menu.matches(':popover-open')));if(menu.matches(':popover-open')) {const box=trigger.getBoundingClientRect();menu.style.top=(box.bottom+8)+'px';menu.style.left=Math.max(8,Math.min(document.documentElement.clientWidth-menu.offsetWidth-8,box.right-menu.offsetWidth))+'px';}else wake();});
    menu.addEventListener('keydown',event=>{
      const options=[...menu.querySelectorAll('button')].filter(button=>button.getClientRects().length),i=options.indexOf(document.activeElement);
      if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)) {event.preventDefault();options[event.key==='Home'?0:event.key==='End'?options.length-1:(i+(event.key==='ArrowDown'?1:options.length-1))%options.length].focus();}
    });
  }
  const themeTiles=[...root.querySelectorAll('[data-theme-choice]')];
  themeTiles.forEach((button,index)=>{button.onclick=()=>{prefs.theme=button.dataset.themeChoice;theme();remember();};button.onkeydown=event=>{if(!['ArrowRight','ArrowLeft','ArrowUp','ArrowDown','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?themeTiles.length-1:(index+(['ArrowLeft','ArrowUp'].includes(event.key)?themeTiles.length-1:1))%themeTiles.length;themeTiles[next].click();themeTiles[next].focus();};});
  systemTheme.addEventListener('change',theme);
  function permitted() {
    if(!live?.controls_available) {toast('This live view is read-only. Device management setup is still required.');return false;}
    return true;
  }
  function requestAction(action,service=null) {
    if(!permitted())return;
    pendingAction={action,service};
    const description={
      'restart-all':['Restart all services?','Music will stop briefly while audio and song recognition restart.','Restart services'],
      'restart-service':[`Restart ${names[service]}?`,'Music or song information may pause while this service restarts.','Restart service'],
      reboot:['Reboot system?','Playback stops while the device restarts. This page will reconnect automatically.','Reboot system'],
      shutdown:['Shutdown system?','Playback and this page will stop. You must power the device on again manually.','Shutdown system'],
      'clear-logs':['Clear stored VinylPi logs?','This permanently deletes stored VinylPi logs. New messages will still appear.','Clear logs']
    }[action];
    $('vp-confirm-accept').classList.toggle('vp-danger',['shutdown','clear-logs'].includes(action));text('vp-confirm-title',description[0]);text('vp-confirm-description',description[1]);text('vp-confirm-accept',description[2]);$('vp-confirm').returnValue='cancel';$('vp-confirm').showModal();
  }
  root.querySelectorAll('[data-action]').forEach(button=>button.onclick=()=>requestAction(button.dataset.action));
  root.querySelectorAll('[data-restart]').forEach(button=>button.onclick=()=>requestAction('restart-service',button.dataset.restart));
  $('vp-confirm').addEventListener('close',async()=>{
    const action=pendingAction;pendingAction=null;if($('vp-confirm').returnValue!=='confirm'||!action)return;
    try {const result=await api('/api/action',action);live.action=result;
      if(['reboot','shutdown'].includes(action.action)) {power={name:action.action,boot:live.boot_id};showPower();}
      render();await poll();
    } catch(error){toast(error.message);}
  });
  function showPower() {
    const reboot=power.name==='reboot';
    $('vp-port-home').setAttribute('aria-label','VinylPi');
    text('vp-port-title',reboot?'Rebooting system…':'Shutting down system…');
    text('vp-port-message',reboot?'Playback is paused. Waiting for the device to restart.':'Playback and the web interface will become unavailable.');
    text('vp-port-help',reboot?'This page reconnects when the device returns.':'Power the device on manually. This page reconnects when it returns.');
    text('vp-port-countdown','');$('vp-port-old').closest('dl').hidden=true;
    for(const id of ['keep','revert','done']) $('vp-port-'+id).hidden=true;
    if(!$('vp-port-guard').open)$('vp-port-guard').showModal();
  }
  function serviceStatus(key) {
    if(!online)return 'Unavailable';
    const state=live.services[key]||{};
    if(live.action?.phase==='running'&&live.action.affected.includes(key))return 'Restarting';
    if(['applying','waiting'].includes(live.trial?.phase)&&live.trial.affected.includes(key))return 'Restarting';
    if(['activating','deactivating'].includes(state.ActiveState))return 'Restarting';
    if(state.ActiveState==='failed')return 'Failed';
    if(state.ActiveState!=='active')return 'Stopped';
    if(key==='recognition'&&live.recognition?.phase==='retrying')return 'Warning';
    return 'Running';
  }
  function streamOrigin(settings,hostname) {const host=(settings.https_host||hostname).replace(/^\[|\]$/g,'');return settings.base||'http://'+(host.includes(':')?'['+host+']':host)+':'+settings.port;}
  function streamAddress(settings,hostname) {return streamOrigin(settings,hostname)+'/'+settings.mount;}
  function render() {
    if(!live)return;
    const settings=live.settings,resolved=live.resolved,meta=live.metadata||{};
    const streaming=online&&['stream','icecast','proxy'].every(key=>serviceStatus(key)==='Running');
    const activity=live.activity||{}, signalFresh=live.now-Number(activity.updated_at||0)<12;
    const playing=streaming&&signalFresh&&activity.phase==='playing';
    const idle=signalFresh&&['quiet','noise'].includes(activity.phase);
    if(idle)lastIdle=live.now;
    const age=live.now-Number(meta.updated_at||0),fresh=playing&&Number(meta.updated_at||0)>lastIdle&&age>=0&&age<=(live.metadata_max_age||180)&&meta.title&&meta.title!==(live.fallback||'Turntable');
    let title=fresh?meta.title:(idle?'Nothing playing':playing?'Identifying this record…':'Checking audio input…'),artist='';
    if(fresh&&title.includes(' - ')) {const pos=title.indexOf(' - ');artist=title.slice(0,pos);title=title.slice(pos+3);}
    text('vp-title',title);text('vp-artist',artist);$('vp-artist').hidden=!artist;$('vp-album').hidden=true;
    const browserTitle=fresh&&streaming?'VinylPi · '+meta.title:'VinylPi';if(document.title!==browserTitle)document.title=browserTitle;
    const url=fresh&&typeof meta.artwork==='string'&&/^https?:\/\//.test(meta.artwork)?meta.artwork:'';
    if(url!==artwork) {artwork=url;const art=$('vp-artwork');art.replaceChildren();art.classList.toggle('vp-live-art',Boolean(url));art.classList.toggle('vp-idle-art',!url);
      if(url) {const img=new Image();img.alt='Album cover';img.referrerPolicy='no-referrer';img.src=url;img.onerror=()=>{if(img.parentElement!==art)return;art.classList.remove('vp-live-art');art.classList.add('vp-idle-art');art.setAttribute('aria-label','Artwork unavailable');art.replaceChildren(Object.assign(document.createElement('div'),{className:'vp-idle-disc'}));};art.append(img);}
      else art.append(Object.assign(document.createElement('div'),{className:'vp-idle-disc'}));
      art.setAttribute('aria-label',url?'Album cover':'VinylPi record');
    }
    text('vp-recognition',!online?'Device connection lost':idle?'Waiting for music':fresh?'Track recognized':live.recognition?.phase==='retrying'?'Recognition temporarily unavailable':'Checking the audio signal…');
    text('vp-recency',fresh?'Updated '+Math.max(0,Math.floor(age))+' seconds ago':idle?'Put a record on to begin.':'Song information appears when music is detected.');
    const nextCaption=[playing,idle,resolved.channels,resolved.rate,settings.bitrate].join('|');
    if(nextCaption!==captionKey) {captionKey=nextCaption;
    const caption=root.querySelector('.vp-status-caption');caption.replaceChildren();
    const label=document.createElement('strong');label.textContent=playing?'Live audio':idle?'Audio input idle':'Checking audio';caption.append(label);
    if(playing)caption.append(Object.assign(document.createElement('span'),{className:'vp-live-dot'}));
    caption.append(' · '+(resolved.channels===2?'Stereo':'Mono')+' · '+resolved.rate/1000+' kHz · MP3 '+settings.bitrate+' kbps');
    }
    const issues=[];
    root.querySelectorAll('[data-health]').forEach(pill=>{const key=pill.dataset.health,status=serviceStatus(key);if(pill.textContent!==status)pill.textContent=status;pill.classList.toggle('vp-warning',['Warning','Failed','Stopped','Unavailable'].includes(status));pill.classList.toggle('vp-restarting',status==='Restarting');if(status!=='Running')issues.push(key);});
    const busy=live.action?.phase==='running'||['applying','waiting'].includes(live.trial?.phase);
    root.querySelectorAll('[data-restart]').forEach(button=>{button.hidden=!['Warning','Failed','Stopped'].includes(serviceStatus(button.dataset.restart));button.disabled=!online||busy||!live.controls_available;});
    root.querySelectorAll('[data-action]').forEach(button=>button.disabled=!online||busy||!live.controls_available);
    const health=$('vp-system-link');health.firstChild.textContent=!online?'Device unavailable':busy?'Operation in progress':issues.length?'Service needs attention':'All systems healthy';
    text('vp-technical-stream',streamAddress(settings,location.hostname));
    text('vp-technical-upstream','http://127.0.0.1:'+settings.iceport+'/'+settings.mount);
    text('vp-technical-quality',`MP3 / libmp3lame · ${resolved.rate} Hz · ${resolved.channels} ch · ${settings.bitrate} kb/s`);
    text('vp-technical-recognition',`ShazamIO · interval ${settings.interval} s · sample 12 s @ 16 kHz mono`);
    text('vp-technical-track',meta.title||'No current title');text('vp-technical-artwork',meta.artwork||'Not available');text('vp-technical-json',JSON.stringify(meta,null,2));
    text('vp-rec-service',live.recognition?.phase==='retrying'?'Song identification is retrying. Audio continues.':'Finds the song title, artist and cover.');
    if(live.action)text('vp-action-result',live.action.message);
    $('vp-configure').disabled=!online||busy;
    $('vp-logs-link').disabled=!online||!live.controls_available;
    const ownTrial=trial?.id===live.trial?.id&&trial?.can_manage?trial:null;
    text('vp-config-state',ownTrial?ownTrial.message:live.trial&&['applying','waiting'].includes(live.trial.phase)?'Configuration update in progress…':'Audio, recognition, network and log settings.');
    const nextLayout=[title,artist,prefs.showInfo].join('|');
    if(nextLayout!==trackLayoutKey){trackLayoutKey=nextLayout;layout();} // Data polling never wakes fading controls.
  }
  $('vp-logs-link').onclick=()=>{if(permitted())navigate('logs');};
  function selectedLogs(kind) {return [...root.querySelectorAll('[data-log-kind="'+kind+'"]:checked')].map(input=>input.value);}
  function logQuery(download=false) {const query=new URLSearchParams();selectedLogs('services').forEach(value=>query.append('service',value));selectedLogs('levels').forEach(value=>query.append('severity',value));if(download)query.set('download','1');return query.toString();}
  async function loadLogs() {
    const requestId=++logRequestId;
    if(!selectedLogs('services').length||!selectedLogs('levels').length){logLines=[];drawLogs();return;}
    try {const data=await api('/api/logs?'+logQuery());if(requestId!==logRequestId)return;logLines=data.lines;drawLogs();}catch(error){if(requestId===logRequestId){logRenderKey='';text('vp-log-output',error.message);}}
  }
  for(const kind of ['services','levels']) {
    const menu=$('vp-log-'+kind+'-menu'),button=$('vp-log-'+kind+'-toggle'),inputs=[...root.querySelectorAll('[data-log-kind="'+kind+'"]')];
    const prefKey='log_'+kind;
    if(Array.isArray(prefs[prefKey]))inputs.forEach(input=>input.checked=prefs[prefKey].includes(input.value));
    function sync(){const selected=inputs.filter(input=>input.checked),count=selected.length===inputs.length?'All':selected.length===0?'None':String(selected.length);root.querySelector('[data-filter-count="'+kind+'"]').textContent=count;button.setAttribute('aria-label',(kind==='services'?'Service':'Severity')+': '+count+' selected');prefs[prefKey]=selected.map(input=>input.value);$('vp-download').disabled=!selectedLogs('services').length||!selectedLogs('levels').length;}
    button.onclick=()=>menu.togglePopover();
    menu.addEventListener('toggle',()=>{const open=menu.matches(':popover-open');button.setAttribute('aria-expanded',String(open));if(open){const box=button.getBoundingClientRect();menu.style.top=(box.bottom+6)+'px';menu.style.left=Math.max(8,Math.min(document.documentElement.clientWidth-menu.offsetWidth-8,box.left))+'px';}});
    for(const [action,checked] of [['select',true],['clear',false]])root.querySelector('[data-log-'+action+'="'+kind+'"]').onclick=()=>{inputs.forEach(input=>input.checked=checked);sync();remember();loadLogs();};
    inputs.forEach(input=>input.onchange=()=>{sync();remember();loadLogs();});sync();
  }
  function drawLogs() {
    const key=JSON.stringify([logLines,prefs.wrap,prefs.plain]);if(key===logRenderKey)return;logRenderKey=key;
    const output=$('vp-log-output');output.replaceChildren();output.classList.toggle('vp-wrap',prefs.wrap);output.classList.toggle('vp-plain',prefs.plain);
    if(!logLines.length)output.textContent='No log entries match these filters.';
    for(const line of logLines) {const span=document.createElement('span');span.className=prefs.plain?'':'vp-log-'+line.level.toLowerCase();span.textContent=`${line.timestamp} ${line.level.padEnd(7)} [${line.service}] ${line.message}\n`;output.append(span);}
    $('vp-wrap').setAttribute('aria-pressed',String(prefs.wrap));$('vp-plain').setAttribute('aria-pressed',String(prefs.plain));
  }
  $('vp-wrap').onclick=()=>{prefs.wrap=!prefs.wrap;drawLogs();remember();};
  $('vp-plain').onclick=()=>{prefs.plain=!prefs.plain;drawLogs();remember();};
  $('vp-download').onclick=()=>{location.href='/api/logs?'+logQuery(true);};
  const booleanFields=new Set(['http_enabled','https_enabled']);
  $('vp-configure').onclick=()=>{for(const key of fields){const input=$('vp-setting-'+key);if(booleanFields.has(key))input.checked=live.settings[key];else input.value=live.settings[key];}$('vp-setting-base-auto').checked=!live.settings.base;for(const key of ['chain','key'])$('vp-tls-'+key).value='';text('vp-tls-status',live.tls?.fingerprint?'Installed':'Not installed');$('vp-tls-status').classList.toggle('vp-attention',!live.tls?.fingerprint);settingsImpact();$('vp-settings').showModal();};
  const settingsForm=$('vp-settings').querySelector('form');
  const settingsDialog=$('vp-settings');
  let settingsBackdropDown=false;
  function outsideSettings(event){const box=settingsDialog.getBoundingClientRect();return event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom;}
  settingsDialog.addEventListener('pointerdown',event=>{settingsBackdropDown=event.target===settingsDialog&&outsideSettings(event);});
  settingsDialog.addEventListener('click',event=>{if(settingsBackdropDown&&event.target===settingsDialog&&outsideSettings(event))settingsDialog.close('cancel');settingsBackdropDown=false;});
  function draft() {return Object.fromEntries(fields.map(key=>[key,key==='base'&&$('vp-setting-base-auto').checked?'':booleanFields.has(key)?$('vp-setting-'+key).checked:numeric.has(key)?Number($('vp-setting-'+key).value):$('vp-setting-'+key).value.trim()]));}
  function settingsImpact() {
    const values=draft(),automatic=$('vp-setting-base-auto').checked;
    $('vp-setting-base').readOnly=automatic;
    $('vp-setting-base').required=!automatic;
    if(automatic)$('vp-setting-base').value=streamOrigin({...values,base:''},location.hostname);
    const changed=fields.filter(key=>values[key]!==live.settings[key]);
    $('vp-setting-http_enabled').disabled=values.http_enabled&&!values.https_enabled;
    $('vp-setting-https_enabled').disabled=values.https_enabled&&!values.http_enabled;
    $('vp-setting-webport').disabled=!values.http_enabled;
    $('vp-setting-httpsport').disabled=!values.https_enabled;
    $('vp-https-fields').hidden=!values.https_enabled;
    if(!values.https_enabled)for(const key of ['chain','key'])$('vp-tls-'+key).value='';
    const certChanged=$('vp-tls-chain').files.length||$('vp-tls-key').files.length;if(certChanged)changed.push('certificate');
    text('vp-setting-impact',!changed.length?'':changed.some(key=>['webport','httpsport','https_host','proxy_host','http_enabled','https_enabled','certificate'].includes(key))?'The web interface restarts. If your current address changes, confirm the new address within 60 seconds. Otherwise you stay here while the listeners are checked.':changed.every(key=>['base','logdays','logbytes'].includes(key))?'Updates stream address or log retention. Audio keeps playing.':'Affected services restart. Audio may pause. Failed settings are reverted automatically.');
    $('vp-setting-impact').hidden=!changed.length;
    $('vp-settings-apply').disabled=!changed.length;
  }
  settingsForm.addEventListener('input',settingsImpact);
  settingsForm.addEventListener('submit',async event=>{
    if(event.submitter?.value!=='apply')return;
    event.preventDefault();if(!permitted())return;$('vp-settings-apply').disabled=true;
    try {let certificate;const chain=$('vp-tls-chain').files[0],key=$('vp-tls-key').files[0];if(chain||key){if(!chain||!key)throw Error('Choose both certificate chain and private key.');if(chain.size>65536||key.size>65536)throw Error('Each PEM file must be at most 64 KiB.');certificate={chain:await chain.text(),key:await key.text()};}const result=await api('/api/settings',{settings:draft(),...(certificate?{certificate}:{})});$('vp-settings').close();setTrial(result);if(result.web_changed)showTrial();else toast('Applying settings and checking services…');await poll();}catch(error){$('vp-setting-impact').hidden=false;text('vp-setting-impact',error.message);$('vp-settings-apply').disabled=false;}
  });
  function webAddress(port,scheme=location.protocol.slice(0,-1),hostname='') {const host=hostname||location.hostname;return scheme+':'+'//'+(host.includes(':')?'['+host+']':host)+':'+port+'/';}
  function setTrial(value) {trial=value;trialUntil=performance.now()+(value?.remaining||0)*1000;}
  function showTrial() {
    if(!trial?.web_changed||!trial.can_manage)return;
    $('vp-port-home').setAttribute('aria-label','VinylPi — return to Now playing; cancel pending port change');
    const guard=$('vp-port-guard'),pending=['applying','waiting'].includes(trial.phase),newPage=Number(location.port)===trial.new_port&&location.protocol===(trial.new_scheme||'http')+':'&&(!trial.new_host||location.hostname===trial.new_host);
    $('vp-port-old').closest('dl').hidden=false;text('vp-port-old',webAddress(trial.old_port,trial.old_scheme||'http',trial.old_host));text('vp-port-new',webAddress(trial.new_port,trial.new_scheme||'http',trial.new_host));
    text('vp-port-title',trial.phase==='accepted'?'New web address saved':trial.phase==='reverted'?'Previous settings restored':newPage?'Keep this new web address?':'Restarting web interface…');
    text('vp-port-message',trial.message);
    text('vp-port-help',pending?'Confirm on the new address within 60 seconds of applying. Without confirmation, the device restores the previous settings even if you close this browser.':trial.phase==='accepted'?'The new port is now kept.':'Use the previous address to reconnect.');
    $('vp-port-keep').hidden=!pending||!newPage||!trial.can_manage;
    $('vp-port-keep').disabled=trial.phase!=='waiting'||!session.csrf;
    $('vp-port-revert').hidden=!pending||!trial.can_manage;$('vp-port-done').hidden=pending;
    if(!guard.open)guard.showModal();
    guardTick();
  }
  async function guardTick() {
    if(!trial?.web_changed||!$('vp-port-guard').open||power)return;
    const pending=['applying','waiting'].includes(trial.phase),remaining=Math.max(0,Math.ceil((trialUntil-performance.now())/1000));
    text('vp-port-countdown',pending?'Automatic rollback in '+remaining+' seconds':'');
    if(trialChecking||!pending)return;
    const target=remaining>0?trial.new_port:trial.old_port,scheme=(remaining>0?trial.new_scheme:trial.old_scheme)||'http',host=(remaining>0?trial.new_host:trial.old_host)||location.hostname;
    const destination=webAddress(target,scheme,host)+'?trial='+trial.id+(remaining>0&&trial.handoff?'#handoff='+trial.handoff:'');
    if(Number(location.port)===target&&location.protocol===scheme+':'&&location.hostname===host&&remaining>0)return;
    if((location.protocol!==scheme+':'||location.hostname!==host)&&remaining>0){if(trial.phase==='waiting'||remaining<=57)location.replace(destination);return;}
    trialChecking=true;
    try {const response=await fetch(webAddress(target,scheme,host)+'api/health',{mode:'cors',credentials:'omit',cache:'no-store',signal:AbortSignal.timeout(2000)});const health=await response.json();
      if(response.ok&&health.instance_id===live.instance_id&&health.trial_id===trial.id&&health.port===target)location.replace(destination);
    } catch {if(!remaining)text('vp-port-help','Reconnecting to '+webAddress(trial.old_port,trial.old_scheme||'http',trial.old_host)+'. If this page does not reconnect, open that address manually.');}finally{trialChecking=false;}
  }
  $('vp-port-guard').addEventListener('cancel',event=>event.preventDefault());
  $('vp-port-keep').onclick=async()=>{try {setTrial(await api('/api/confirm',{id:trial.id}));showTrial();await poll();}catch(error){toast(error.message);}};
  $('vp-port-revert').onclick=async()=>{try {setTrial(await api('/api/revert',{id:trial.id}));showTrial();if((Number(location.port)!==trial.old_port||location.protocol!==(trial.old_scheme||'http')+':'))setTimeout(()=>location.replace(webAddress(trial.old_port,trial.old_scheme||'http',trial.old_host)),1500);}catch(error){toast(error.message);}};
  $('vp-port-done').onclick=()=>{if(trial?.phase==='reverted'&&(Number(location.port)!==trial.old_port||location.protocol!==(trial.old_scheme||'http')+':'))location.replace(webAddress(trial.old_port,trial.old_scheme||'http',trial.old_host));else {$('vp-port-guard').close();navigate('system');}};
  $('vp-port-home').onclick=()=>{if(power)return;if(trial&&['applying','waiting'].includes(trial.phase))$('vp-port-revert').click();else {$('vp-port-guard').close();navigate('playing');}};
  async function poll() {
    if(polling)return;polling=true;
    try {const previousAction=live?.action;live=await api('/api/snapshot');online=true;
      if(live.action?.name==='clear-logs'&&live.action.phase==='complete'&&previousAction?.id===live.action.id&&previousAction.phase!=='complete'){toast('Stored VinylPi logs cleared.');logRenderKey='';}
      if(power&&power.boot&&live.boot_id&&live.boot_id!==power.boot) {power=null;$('vp-port-guard').close();toast('The device has restarted.');}
      if(session.csrf&&live.trial) {const value=await api('/api/trial');if(value) {setTrial(value);if(value.can_manage&&value.web_changed&&(['applying','waiting'].includes(value.phase)||new URLSearchParams(location.search).get('trial')===value.id))showTrial();}}
      render();if(page==='logs')await loadLogs();
    }catch {online=false;render();}finally{polling=false;}
  }
  let layoutPending=false;
  function layout() {
    if(layoutPending)return;layoutPending=true;
    requestAnimationFrame(()=>{layoutPending=false;if(page!=='playing'||prefs.displayOnly)return;
      const height=el=>el&&!el.hidden&&getComputedStyle(el).display!=='none'?el.getBoundingClientRect().height:0;
      const main=root.querySelector('.vp-main'),hero=root.querySelector('.vp-hero');
      const mc=getComputedStyle(main),hc=getComputedStyle(hero),num=value=>parseFloat(value)||0;
      const fixed=height(root.querySelector('.vp-head'))+height(root.querySelector('.vp-foot'))+num(mc.paddingTop)+num(mc.paddingBottom)+num(hc.paddingTop)+num(hc.paddingBottom)+num(hc.rowGap);
      const width=main.clientWidth-num(mc.paddingLeft)-num(mc.paddingRight),compact=innerHeight<600;
      const minimum=compact?48:64;
      let size=Math.max(minimum,Math.min(width,innerHeight-fixed));
      // A bounded fit after setting typography avoids measuring the smaller startup title.
      // Only view/track/viewport changes run this; no observer or polling-driven layout loop.
      for(let pass=0;pass<3;pass++) {
        root.style.setProperty('--vp-responsive-title',Math.min(80,Math.max(compact?22:28,size*.085))+'px');
        root.style.setProperty('--vp-responsive-artist',Math.min(30,Math.max(compact?14:16,size*.04))+'px');
        root.style.setProperty('--vp-responsive-album',compact?'12px':'14px');
        size=Math.max(minimum,Math.min(width,Math.floor(innerHeight-fixed-height(root.querySelector('.vp-trackinfo'))-8)));
      }
      root.style.setProperty('--vp-responsive-cover',size+'px');
    });
  }
  addEventListener('resize',layout);
  window.visualViewport?.addEventListener('resize',layout);
  theme();view();navigate('playing');
  api('/api/session').then(async value=>{session=value;const token=new URLSearchParams(location.hash.slice(1)).get('handoff'),id=new URLSearchParams(location.search).get('trial');if(token&&id){await api('/api/claim',{id,token});history.replaceState(null,'',location.pathname+location.search);}return poll();}).catch(()=>toast('The device could not be reached.'));
  setInterval(poll,2500);setInterval(guardTick,1000);
})();
