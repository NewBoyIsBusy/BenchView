'use strict';

const folderKinds={
  data:{name:'数据',current:'currentData',open:['openData','openDataRail']},
  screenshots:{name:'截图',current:'currentShots',open:['openShots','fileShots']},
  photos:{name:'照片',current:'currentPhotos',open:['cameraOpen']},
  'phone-videos':{name:'手机录像',current:'currentPhoneVideos',open:['cameraVideoOpen','cameraVideoFolder']},
  videos:{name:'仪器录像',current:'currentVideos',open:['videoFolder']}
};
const folderButtons=kind=>all(kind==='screenshots'?'[data-shot-settings]':'[data-folder-settings="'+kind+'"]');

// A user may spend minutes in the native Windows folder picker.
async function browseFolder(folder,kind='screenshots'){
  const res=await fetch('/api/'+kind+'/folder',{method:'POST',cache:'no-store',
    headers:{'Content-Type':'application/json','X-BenchView':'1'},
    body:JSON.stringify({action:'choose',folder})});
  const data=await res.json();
  if(!res.ok)throw new Error(data.error||'无法选择'+folderKinds[kind].name+'目录');
  return data.folder;
}

function displayFolder(path,kind='screenshots'){
  const {name,current,open}=folderKinds[kind];
  for(const button of folderButtons(kind))button.title='设置'+name+'目录 · '+path;
  for(const id of open)$(id).title='打开'+name+'目录 · '+path;
  text(current,path);$(current).title=path;
  if(kind==='videos'){
    text('recordingPath',path);$('recordingPath').title=path;
  }
}

(() => {
  const dialog=$('folderDialog'),field=$('folderInput'),browse=$('folderBrowse');
  const shotHelp=$('folderHelp').textContent;
  let original='',pending=false,kind='screenshots';
  function lock(locked){
    pending=locked;
    for(const el of dialog.querySelectorAll('button,input'))el.disabled=locked;
  }
  function error(msg=''){text('folderError',msg);show('folderError',!!msg)}
  function close(){if(!pending)dialog.close()}
  async function open(key){
    if(pending||dialog.open)return;
    kind=key;
    const name=folderKinds[kind].name;
    text('folderTitle',name+'保存目录');
    text('folderHelp',kind==='data'?
      '选择本机空文件夹。保存后，测量记录、仪器方案和软件设置会复制到这里，原件保留。截图、照片和录像仍各用原目录。':
      kind==='screenshots'?shotHelp:
      '设置后，新'+name+'将保存到所选文件夹，列表也会切换到该目录。原有文件留在原处。');
    lock(true);error();
    field.value=original='';
    dialog.showModal();
    try{
      const current=await api(kind+'/folder');
      field.value=current.folder;original=current.default;
      displayFolder(current.folder,kind);
    }catch(e){error(e.message)}
    finally{lock(false);field.focus();field.select()}
  }
  for(const key of Object.keys(folderKinds)){
    for(const button of folderButtons(key))button.onclick=()=>open(key);
    api(key+'/folder').then(data=>displayFolder(data.folder,key)).catch(()=>{});
  }
  dialog.oncancel=e=>{if(pending)e.preventDefault()};
  $('folderCancel').onclick=$('folderClose').onclick=close;
  field.oninput=()=>error();
  $('folderReset').onclick=()=>{field.value=original;error();field.focus();field.select()};
  browse.onclick=async()=>{
    if(pending)return;
    lock(true);error();browse.querySelector('span').textContent='选择中…';
    try{field.value=await browseFolder(field.value,kind)}
    catch(e){error(e.message)}
    finally{lock(false);browse.querySelector('span').textContent='选择文件夹';field.focus()}
  };
  $('folderForm').onsubmit=async e=>{
    e.preventDefault();
    if(pending)return;
    lock(true);error();
    if(kind==='data')text('folderSave','正在复制…');
    try{
      const {folder}=await api(kind+'/folder',{action:'save',folder:field.value});
      displayFolder(folder,kind);dialog.close();
      toast(folderKinds[kind].name+'目录已保存 · '+folder);
      if(kind==='data'){
        window.refreshPresets?.();
        if(!$('files').hidden)listFiles();
      }else if(kind==='videos'){mediaLibrary.videos.reset();listVideos()}
      else if(kind!=='screenshots')window.cameraFolderChanged(kind);
    }catch(e){error(e.message)}
    finally{lock(false);text('folderSave','保存目录');if(dialog.open)field.focus()}
  };
})();

// A pending PNG is a copy of the selected frame on the PC. The preview and
// eventual file address that same copy, even if the instrument has moved on.
function mediaDialog({title,shot,record,submit}){
  const dialog=$('mediaDialog'),input=$('mediaName'),source=$('videoSource');
  if(dialog.open)throw new Error('请先完成当前保存操作');
  const now=new Date(),z=n=>String(n).padStart(2,'0');
  const time=now.getFullYear()+z(now.getMonth()+1)+z(now.getDate())+'_'+z(now.getHours())+z(now.getMinutes())+z(now.getSeconds());
  const prefixes={scope:'ZDS3024Plus',dmm:'DMM6500',both:'BenchView'};
  let defaultName='',inFlight=false;
  const confirmLabel=shot?'保存截图':record?'开始记录和录像':'开始录像';
  $('mediaIcon').innerHTML=icon(shot?'camera':'video');
  text('mediaTitle',title);text('mediaExt',shot?'.png':'.mp4');text('mediaConfirm',confirmLabel);
  show('shotPreview',!!shot);show('sourceField',!shot);show('mediaError',false);
  show('shotFolderField',!!shot);
  show('recordingLocation',!shot);
  input.value='';
  if(shot){
    const preview=$('shotPreview');
    $('shotFolderPath').value=shot.folder;
    preview.onload=()=>text('mediaHint',preview.naturalWidth+' × '+preview.naturalHeight+' PNG · 回车保存，同名自动编号。保存后两台仪器共用此截图目录。');
    preview.onerror=()=>text('mediaHint','预览加载失败，请取消后重新截图。');
    preview.src='/api/screenshot/preview?id='+encodeURIComponent(shot.id);
  }else{
    const s=!!state.screen,d=!!state.dmm.remote;
    const preferred=!$('live').hidden&&s&&d?'both':$('navDMM').getAttribute('aria-pressed')==='true'&&d?'dmm':s?'scope':'dmm';
    source.replaceChildren();
    for(const [key,label,enabled] of [['scope','示波器屏幕',s],['dmm','万用表读数',d],['both','双机同屏 · 波形和万用表读数',s&&d]]){
      const option=new Option(label,key);option.disabled=!enabled;source.add(option);
    }
    source.value=preferred;
  }
  function setDefault(){
    const original=!input.value.trim()||input.value===defaultName;
    defaultName=shot?shot.name:prefixes[source.value]+'_'+time;
    input.placeholder=defaultName;
    if(original)input.value=defaultName;
    let hint=shot?'正在加载原屏预览…':
      '静音 MP4 保存到上方仪器录像目录，同名自动编号。';
    if(!shot&&source.value!=='dmm')hint+=' 波形刷新取决于示波器和网络。';
    if(!shot&&source.value!=='scope'&&!record?.start_dmm&&!state.dmm.continuous)
      hint+=' 万用表未开启连续采集，录像只显示已有读数及更新状态。';
    if(!shot&&!state.dmm.remote)hint+=' 双机同屏需先启用万用表远控。';
    text('mediaHint',hint);
  }
  source.onchange=setDefault;setDefault();
  $('mediaDefault').onclick=()=>{input.value=defaultName;input.select();show('mediaError',false)};
  input.oninput=()=>show('mediaError',false);
  function lock(flag,picking=false){
    inFlight=flag;
    for(const id of ['mediaDefault','mediaClose','mediaCancel','mediaConfirm','mediaName','videoSource','shotFolderChoose','shotFolderDefault','shotFolderPath','setRecordingFolder'])$(id).disabled=flag;
    text('shotFolderLabel',picking?'选择中…':'选择文件夹');
    text('mediaConfirm',flag&&!picking?(shot?'保存中…':'启动中…'):confirmLabel);
  }
  async function changeFolder(action){
    if(!shot||inFlight)return;
    lock(true,true);show('mediaError',false);
    try{
      const field=$('shotFolderPath');
      field.value=action==='reset'?(await api('screenshots/folder')).default:await browseFolder(field.value);
    }catch(error){
      text('mediaError',error.message||'无法选择截图目录');show('mediaError',true);
    }finally{
      lock(false);input.focus();
    }
  }
  $('shotFolderChoose').onclick=()=>changeFolder('choose');
  $('shotFolderDefault').onclick=()=>changeFolder('reset');
  lock(false);
  return new Promise(resolve=>{
    let result=null;
    dialog.oncancel=e=>{if(inFlight)e.preventDefault()};
    $('mediaCancel').onclick=$('mediaClose').onclick=()=>{if(!inFlight)dialog.close()};
    dialog.onclose=()=>{
      $('shotPreview').onload=$('shotPreview').onerror=null;
      $('shotPreview').removeAttribute('src');
      $('mediaForm').onsubmit=null;
      resolve(result);
    };
    $('mediaForm').onsubmit=async e=>{
      e.preventDefault();
      if(inFlight||e.isComposing)return;
      lock(true);show('mediaError',false);
      try{
        result=await submit(input.value.trim()||defaultName,source.value);
        dialog.close();
      }catch(error){
        text('mediaError',error.message||'操作失败，请重试');show('mediaError',true);
      }finally{
        lock(false);
        if(dialog.open)input.focus();
      }
    };
    dialog.showModal();input.focus();input.select();
  });
}
async function promptScreenshot(payload){
  const loading=payload.device==='dmm'?setTimeout(()=>toast('正在读取万用表原屏，首次连接可能需要几秒…'),600):null;
  let shot;
  try{shot=await api('screenshot/prepare',payload)}
  finally{clearTimeout(loading)}
  let result;
  try{
    result=await mediaDialog({
      title:payload.device==='scope'?'保存示波器原屏截图':'保存万用表原屏截图',shot,
      submit:name=>api('screenshot',{id:shot.id,name,folder:$('shotFolderPath').value})
    });
    if(result&&!result.warning)displayFolder(result.folder);
    if(result)toast('已保存至 '+result.folder+'\\'+result.name+(result.warning?' · '+result.warning:''),!!result.warning);
  }finally{
    if(!result)api('screenshot/cancel',{id:shot.id}).catch(()=>{});
  }
}
async function promptVideo(record=null){
  const result=await mediaDialog({
    title:record?'随数据记录同步录像':'开始录像',record,
    submit:(name,source)=>record?post('record/start',{...record,video:{source,name}}):post('video/start',{source,name})
  });
  if(result)toast((record?'记录和录像已开始 · ':'录像已开始 · ')+result.video.name);
}
$('videoToggle').onclick=()=>action(async()=>{
  if(state.video.active){
    const result=await post('video/stop',{});
    if(!result.video.error)toast('仪器录像已保存 · '+result.video.name+(result.record.active?'，CSV 仍在记录':''));
  }else await promptVideo();
  if(!$('files').hidden)listVideos();
});
$('videoFolder').onclick=()=>action(()=>api('videos/open',{}));
const clip=$('player');
function playbackHint(message){
  show('playerHint',!!message);
  text('playerHint',message);
}
function playerClock(seconds){
  const ticks=Math.max(0,Math.floor((seconds||0)*100+0.0001));
  const pad=n=>String(n).padStart(2,'0');
  return Math.floor(ticks/6000)+':'+pad(Math.floor(ticks/100)%60)+'.'+pad(ticks%100);
}
function refreshPlayback(){
  const duration=Number.isFinite(clip.duration)?clip.duration:0;
  $('seek').disabled=!duration;
  $('seek').max=duration||1;
  $('seek').value=clip.currentTime;
  text('playerTime',playerClock(clip.currentTime)+' / '+playerClock(duration));
  text('togglePlay',clip.paused?'播放':'暂停');
}
function playClip(){
  playbackHint('');
  clip.play().catch(e=>{
    if($('playerDialog').open&&e.name!=='AbortError')playbackHint('请按播放键，或从录像目录打开文件');
  });
}
function playVideo(name){
  text('playerName',name);
  clip.src='/api/video?name='+encodeURIComponent(name);
  $('speed').value='1';clip.playbackRate=1;refreshPlayback();
  $('playerDialog').showModal();
  playClip();
}
for(const event of ['timeupdate','pause','play','ended','loadedmetadata','durationchange','seeked'])clip.addEventListener(event,refreshPlayback);
clip.onerror=()=>{if(clip.hasAttribute('src'))playbackHint('无法播放，请检查文件是否完整或从录像目录打开文件')};
function stepClip(dir){
  if(!Number.isFinite(clip.duration))return;
  clip.pause();
  // BenchView writes a constant four frames per second. Seek to the exact
  // start of each frame using quarter-second increments.
  const frame=Math.min(Math.ceil(clip.duration*4)-1,Math.floor(clip.currentTime*4+0.0001));
  const target=Math.max(0,Math.min(Math.ceil(clip.duration*4)-1,frame+dir));
  clip.currentTime=target/4;refreshPlayback();
}
$('prevFrame').onclick=()=>stepClip(-1);
$('nextFrame').onclick=()=>stepClip(1);
$('togglePlay').onclick=clip.onclick=()=>clip.paused?playClip():clip.pause();
$('speed').onchange=()=>{clip.playbackRate=Number($('speed').value)};
$('seek').oninput=()=>{clip.currentTime=Number($('seek').value)};
$('playerZoom').onclick=async()=>{
  try{
    if(document.fullscreenElement)await document.exitFullscreen();
    else await $('playerStage').requestFullscreen();
  }catch(e){playbackHint('浏览器未允许全屏播放')}
};
$('playerDialog').onkeydown=e=>{
  if(e.target.matches('select,input'))return;
  if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();stepClip(e.key==='ArrowLeft'?-1:1)}
};
$('playerClose').onclick=()=>$('playerDialog').close();
$('playerDialog').onclose=()=>{
  clip.pause();clip.removeAttribute('src');clip.load();
};
let videoListRequest=0;
async function listVideos(){
  const list=$('videoList');
  const request=++videoListRequest;
  try{
    const videos=await api('videos');
    if(request!==videoListRequest)return;
    mediaLibrary.videos.render(videos);
    list.replaceChildren();
    if(!videos.length){
      list.innerHTML='<p class="fileHint muted">暂无录像。点「开始录像」即可录制 MP4。</p>';
    }
    for(const item of videos){
      const row=document.createElement('div');row.className='fileRow';
      row.innerHTML='<i>'+icon('video')+'</i><div class="videoItem"><strong></strong><div class="sub"></div></div><div class="grow"></div><button></button>';
      row.querySelector('strong').textContent=item.name;
      row.querySelector('.sub').textContent=humanSize(item.bytes)+' · '+stamp(item.modified,true);
      const button=row.querySelector('button');
      button.disabled=item.active;button.innerHTML=item.active?'录像中':'<i>'+icon('play')+'</i>本地播放';
      if(!item.active)mediaLibrary.videos.attach(button,item,()=>playVideo(item.name));
      row.append(mediaLibrary.videos.actions(item));
      list.append(row);
    }
  }catch(e){if(request===videoListRequest)list.textContent='录像列表读取失败，'+e.message}
}
