(() => {
  const $=id=>document.getElementById(id),root=$('vp-design');
  try {
    const prefs=JSON.parse(localStorage.getItem('vinylpi-view')||'{}'),choice=prefs.theme||'vinyl';
    root.dataset.palette=choice==='auto'?(matchMedia('(prefers-color-scheme: dark)').matches?'vinyl':'light'):choice;
  } catch {}
  fetch('/api/playback',{cache:'no-store'}).then(response=>{
    if(!response.ok)throw Error();return response.json();
  }).then(data=>{
    if(typeof data.stream_url!=='string'||!data.stream_url)throw Error();
    $('guide-url').value=data.stream_url;
    const url=JSON.stringify(data.stream_url);
    $('guide-ha-action').textContent='action: media_player.play_media\ntarget:\n  entity_id: media_player.your_speaker\ndata:\n  media_content_id: '+url+'\n  media_content_type: music';
    $('guide-ha-card').textContent='type: shortcut\nlabel: VinylPi\nicon: mdi:record-player\ntap_action:\n  action: perform-action\n  perform_action: media_player.play_media\n  target:\n    entity_id: media_player.your_speaker\n  data:\n    media_content_id: '+url+'\n    media_content_type: music';
  }).catch(()=>{
    $('guide-url').value='Open VinylPi to copy the current stream address.';
    for(const id of ['guide-ha-action','guide-ha-card'])$(id).textContent='Open this guide from your running VinylPi to generate configuration with your stream URL.';
  });
})();
