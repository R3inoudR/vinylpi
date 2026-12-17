/* Device playback stays on the Pi when this browser is closed. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id), dialog=$('vp-playback');
  let csrf='', state=null, reading=false, changing=false, listKey='',revision=0,readPromise=null,optionsDevice=null;
  async function request(body) {
    if(body&&!csrf){const response=await fetch('/api/session',{cache:'no-store'});csrf=(await response.json()).csrf;}
    const response=await fetch('/api/playback',{cache:'no-store',...(body?{method:'POST',headers:{'Content-Type':'application/json','X-VinylPi-CSRF':csrf},body:JSON.stringify(body)}:{})});
    const data=await response.json();if(!response.ok)throw Error(data.error||'Device playback is unavailable.');return data;
  }
  function render() {
    if(!state)return;
    const sessions=state.sessions||[];
    const active=sessions.filter(session=>session.owned&&['playing','paused','buffering','connecting','transitioning'].includes(session.phase));
    const label=active.length===1?active[0].device.name:active.length?active.length+' players':'Play on';
    $('vp-play-on').setAttribute('aria-pressed',String(Boolean(active.length)));
    $('vp-play-on').setAttribute('aria-label',active.length?'Play on · '+label:'Play on a speaker or TV');
    if($('vp-play-on-label').textContent!==label){$('vp-play-on-label').textContent=label;dispatchEvent(new Event('resize'));}
    $('vp-playback-message').textContent=state.error||((state.busy||changing)?(state.operation==='discover'?'Searching your network…':state.operation==='connecting'?'Connecting to '+(sessions.find(session=>session.phase==='connecting')?.device.name||'player')+'…':'Contacting player…'):'');
    $('vp-playback-message').hidden=!$('vp-playback-message').textContent;
    $('vp-playback-message').classList.toggle('vp-playback-error',Boolean(state.error));
    $('vp-playback-refresh').disabled=state.busy||changing;
    const pairing=state.pairing;
    $('vp-airplay-pair').hidden=!pairing;
    if(pairing){
      $('vp-airplay-pair-title').textContent='Pair '+pairing.name;
      $('vp-airplay-pair-message').textContent=pairing.phase==='pin'?'Enter the code shown on your TV. Pairing expires after 90 seconds.':'Waiting for your TV…';
      $('vp-airplay-pin').disabled=pairing.phase!=='pin'||state.busy||changing;
      $('vp-airplay-pair-submit').disabled=pairing.phase!=='pin'||state.busy||changing;
      $('vp-airplay-pair-cancel').disabled=state.busy||changing;
    }
    const devices=[...state.devices];
    for(const session of sessions)if(!devices.some(device=>device.id===session.device.id))devices.push(session.device);
    devices.sort((a,b)=>Number(sessions.some(s=>s.device.id===b.id))-Number(sessions.some(s=>s.device.id===a.id)));
    const key=JSON.stringify([devices,state.cast_group_source,state.busy,changing,sessions.map(s=>[s.device.id,s.phase,s.owned])]);
    if(key!==listKey){
      listKey=key;const list=$('vp-playback-devices');list.replaceChildren();playerControls.clear();
      for(const device of devices){
        const session=sessions.find(session=>session.device.id===device.id);
        const entry=document.createElement('div');entry.className='vp-device-entry';
        const row=document.createElement('div');row.className='vp-device-row';row.dataset.active=String(Boolean(session?.owned));
        const detail=document.createElement('div');detail.className='vp-device-info';
        const name=document.createElement('strong');name.textContent=device.name;
        const info=document.createElement('span');
        const phases={playing:'Playing',paused:'Paused',buffering:'Buffering',connecting:'Connecting',transitioning:'Connecting',unavailable:'Unavailable',released:'Changed in another app',idle:'Stopped'};
        info.textContent=(state.protocols.find(p=>p.id===device.protocol)?.name||device.protocol)+(device.group?' · Group':'')+(session?' · '+(phases[session.phase]||'Connected'):'');
        detail.append(name,info);row.append(detail);
        const slot=document.createElement('div');slot.className='vp-device-more-slot';
        if(device.protocol==='airplay'&&device.paired){
          const more=document.createElement('button');more.type='button';more.className='vp-device-more';more.textContent='⋯';more.setAttribute('aria-label','Options for '+device.name);more.setAttribute('aria-haspopup','menu');more.disabled=state.busy||changing;
          more.onclick=()=>{optionsDevice=device;$('vp-device-options-title').textContent=device.name;$('vp-device-pair-action').textContent='Forget pairing';const menu=$('vp-device-options');menu.showPopover();const box=more.getBoundingClientRect();menu.style.left=Math.max(8,Math.min(innerWidth-menu.offsetWidth-8,box.right-menu.offsetWidth))+'px';menu.style.top=Math.max(8,Math.min(innerHeight-menu.offsetHeight-8,box.bottom+6))+'px';};slot.append(more);
        }
        row.append(slot);
        const play=document.createElement('button');play.type='button';play.className='vp-button vp-device-play';
        const groupPlaying=state.cast_group_source===device.id;
        const needsPairing=device.protocol==='airplay'&&!device.paired;
        play.textContent=groupPlaying?'Stop':needsPairing?'Pair':'Play';play.setAttribute('aria-label',(groupPlaying?'Stop Cast session through ':needsPairing?'Pair ':'Play on ')+device.name);play.disabled=state.busy||changing;
        play.onclick=()=>change({action:session||groupPlaying?'stop':needsPairing?'pair':'play',device:device.id});row.append(play);entry.append(row);
        if(session){
          const controls=document.createElement('div');controls.className='vp-player-controls';
          const label=document.createElement('label'),caption=document.createElement('span'),value=document.createElement('output'),slider=document.createElement('input');
          caption.textContent='Volume';slider.type='range';slider.min='0';slider.max='100';slider.setAttribute('aria-label','Volume for '+device.name);
          const heading=document.createElement('span');heading.className='vp-player-volume-label';heading.append(caption,value);label.append(heading,slider);
          slider.oninput=()=>{value.textContent=slider.value+'%';};slider.onchange=()=>change({action:'volume',device:device.id,value:Number(slider.value)});
          const mute=document.createElement('button');mute.type='button';mute.className='vp-button';mute.onclick=()=>change({action:'mute',device:device.id,value:!state.sessions.find(s=>s.device.id===device.id)?.muted});
          controls.append(label,mute);entry.append(controls);playerControls.set(device.id,{stop:play,slider,value,mute});
        }
        list.append(entry);
      }
      if(!devices.length){const empty=document.createElement('p');empty.className='vp-playback-empty';empty.textContent=state.busy?'Looking for speakers and TVs…':'No players found. Refresh, or add a device by IP address below.';list.append(empty);}
    }
    for(const session of sessions){const controls=playerControls.get(session.device.id);if(controls)updatePlayerControls(controls,session,state.busy||changing);}
    const protocols=state.protocols.filter(protocol=>protocol.available);
    $('vp-playback-add').hidden=!protocols.length;
    const select=$('vp-playback-protocol'), selected=select.value;
    if(select.dataset.protocols!==JSON.stringify(protocols)){
      select.dataset.protocols=JSON.stringify(protocols);select.replaceChildren();
      for(const protocol of protocols){const option=document.createElement('option');option.value=protocol.id;option.textContent=protocol.name;select.append(option);}
      if(protocols.some(protocol=>protocol.id===selected))select.value=selected;
    }
    $('vp-playback-add-submit').disabled=state.busy||changing;
    $('vp-stream-url').value=state.stream_url||'';
  }
  const playerControls=new Map();
  function updatePlayerControls(controls,session,busy){
    const active=session.owned&&['playing','paused','buffering','connecting','transitioning'].includes(session.phase);
    controls.stop.disabled=busy;controls.stop.textContent=session.phase==='connecting'?'Wait…':active?'Stop':'Disconnect';
    controls.stop.setAttribute('aria-label',(session.phase==='connecting'?'Connecting to ':active?'Stop playback on ':'Disconnect ')+session.device.name);
    controls.slider.disabled=busy||!active;controls.mute.disabled=busy||!active;
    if(document.activeElement!==controls.slider){controls.slider.value=session.volume??0;controls.value.textContent=(session.volume??0)+'%';}
    controls.mute.textContent=session.muted?'Unmute':'Mute';
    controls.mute.setAttribute('aria-label',(session.muted?'Unmute ':'Mute ')+session.device.name);
    controls.mute.setAttribute('aria-pressed',String(session.muted));
  }
  async function read() {
    if(reading)return readPromise;
    if(changing||document.hidden)return;
    reading=true;const ownRevision=revision;
    readPromise=(async()=>{
      try{const value=await request();if(ownRevision===revision){state=value;render();}}catch(error){if(ownRevision===revision){$('vp-playback-message').textContent=error.message;$('vp-playback-message').hidden=false;}}finally{reading=false;}
    })();
    return readPromise;
  }
  async function change(body){
    if(changing||state?.busy)return;revision++;changing=true;render();
    try{await request(body);state=await request();}catch(error){if(state)state.error=error.message;else {$('vp-playback-message').textContent=error.message;$('vp-playback-message').hidden=false;}}finally{changing=false;}
    render();
  }
  let panelAnimation=null, panelRevision=0;
  function movePanel(open){
    if(!open)$('vp-device-options').hidePopover();
    const token=++panelRevision;
    panelAnimation?.cancel();
    if(open&&!dialog.open)dialog.show();
    $('vp-play-on').setAttribute('aria-expanded',String(open));
    if(open)document.getElementById('vp-design').classList.remove('vp-controls-idle');
    const finish=()=>{if(token!==panelRevision)return;if(!open){dialog.close();$('vp-play-on').focus();}panelAnimation=null;};
    if(matchMedia('(prefers-reduced-motion: reduce)').matches){finish();return;}
    const offset=matchMedia('(max-width:640px)').matches?'translateY(32px)':'translateY(16px)';
    panelAnimation=dialog.animate(open?[{opacity:0,transform:offset},{opacity:1,transform:'none'}]:[{opacity:1,transform:'none'},{opacity:0,transform:offset}],{duration:200,easing:'cubic-bezier(.2,.8,.2,1)'});
    panelAnimation.finished.then(finish,()=>{});
  }
  $('vp-play-on').onclick=async()=>{
    if(dialog.open){movePanel(false);return;}
    movePanel(true);$('vp-playback-close').focus();await read();
    if(state?.protocols.some(protocol=>protocol.available)&&!state.devices.length&&!state.busy)await change({action:'discover'});
  };
  $('vp-playback-close').onclick=()=>movePanel(false);
  document.addEventListener('click',event=>{if(dialog.open&&!event.composedPath().includes(dialog)&&!event.composedPath().includes($('vp-device-options'))&&!event.composedPath().includes($('vp-play-on')))movePanel(false);});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&dialog.open){event.preventDefault();movePanel(false);}});
  $('vp-device-pair-action').onclick=()=>{if(optionsDevice)change({action:optionsDevice.paired?'forget':'pair',device:optionsDevice.id});$('vp-device-options').hidePopover();};
  $('vp-airplay-pair').onsubmit=event=>{event.preventDefault();change({action:'pair',device:state.pairing.device,pin:$('vp-airplay-pin').value.trim()});$('vp-airplay-pin').value='';};
  $('vp-airplay-pair-cancel').onclick=()=>change({action:'cancel-pairing'});
  $('vp-playback-refresh').onclick=()=>change({action:'discover'});
  $('vp-playback-add').onsubmit=event=>{event.preventDefault();change({action:'add',protocol:$('vp-playback-protocol').value,host:$('vp-playback-host').value.trim()});};
  $('vp-stream-copy').onclick=async()=>{
    const input=$('vp-stream-url');
    try{if(!navigator.clipboard)throw Error('Clipboard unavailable');await navigator.clipboard.writeText(input.value);}
    catch{input.focus();input.select();if(!document.execCommand('copy')){$('vp-playback-message').textContent='Select and copy the stream address below.';return;}}
    $('vp-playback-message').textContent='Stream address copied.';$('vp-playback-message').hidden=false;
  };
  setInterval(()=>{if(dialog.open||state?.sessions?.length)read();},2500);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)read();});
  read();
})();
