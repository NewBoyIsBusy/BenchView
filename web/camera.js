'use strict';
(() => {
  let info, summary, pending=false, selected='', reveal=false, mode='live';
  let fetchingFrame=false, lastFrame=0, qrKey='', galleryKey='', retryAt=0;
  const visible=()=>!$('camera').hidden&&!document.hidden&&!ended;
  const modes={
    live:['cameraModeLive','扫码开启实时取景','首次使用请先点「首次配对」配置信任证书。再次扫码后，在手机上开启相机。'],
    basic:['cameraModeBasic','扫码拍摄或选择照片、视频','无需安装证书，照片和视频会以 HTTP 明文上传。请使用可信的 Wi-Fi。'],
    cert:['cameraModeCert','扫码下载本机证书','核对指纹、安装并信任证书后，切换到「实时取景」重新扫码。']
  };
  function error(message=''){
    show('cameraError',!!message);text('cameraError',message);
  }
  function pairing(){
    const active=!!info?.active&&!failed, connected=active&&info.online;
    const code=active&&(!connected||reveal);
    show('cameraStart',!active);show('cameraSetup',!active);
    show('cameraLink',active);show('cameraCode',code);show('cameraReady',active&&!code);
    show('cameraHide',connected);show('cameraRefresh',!active);
    $('cameraHost').disabled=pending||active||!info?.hosts.length||failed;
    $('cameraStart').disabled=pending||!$('cameraHost').value||failed;
    $('cameraRefresh').disabled=pending||failed;
    $('cameraStop').disabled=pending;
    const status=$('cameraStatus');
    status.classList.toggle('online',!!connected);
    text('cameraStatus',failed?'服务离线':!info?'正在读取':!active?'未开启':connected?'手机在线':'等待扫码');
    if(!code){
      $('cameraQr').removeAttribute('src');qrKey='';
      return;
    }
    if(!info.url)mode='basic';
    for(const [key,[id]] of Object.entries(modes)){
      $(id).setAttribute('aria-pressed',String(key===mode));
      $(id).disabled=key==='cert'?!info.cert_url:key==='live'?!info.url:!info.basic_url;
    }
    text('cameraQrLabel',modes[mode][1]);text('cameraQrHelp',modes[mode][2]);
    show('cameraGuide',mode!=='basic');
    text('cameraFingerprint',info.fingerprint||'');
    text('cameraExpiry',info.expires?'证书有效期至 '+info.expires:'');
    const link=mode==='live'?info.url:mode==='basic'?info.basic_url:info.cert_url;
    if(qrKey!==link){
      qrKey=link;
      $('cameraQr').style.visibility='hidden';
      $('cameraQr').alt=modes[mode][1]+'的配对二维码';
      $('cameraQr').src='/api/camera/qr?mode='+mode;
    }
  }
  for(const [key,[id]] of Object.entries(modes))$(id).onclick=()=>{
    mode=key;
    $('cameraGuide').open=key==='cert';
    pairing();
  };
  $('cameraReveal').onclick=()=>{reveal=true;pairing()};
  $('cameraHide').onclick=()=>{reveal=false;pairing()};
  $('cameraQr').onload=()=>{$('cameraQr').style.visibility='visible'};
  $('cameraQr').onerror=()=>{if(qrKey){qrKey='';error('无法读取配对二维码，请重新打开手机拍摄页。')}};

  const photoUrl=id=>'/api/camera/photo?id='+encodeURIComponent(id);
  const player=$('cameraVideo'),videoDialog=$('cameraVideoDialog');
  let videoKey='',photoOffset=0,videoOffset=0;
  const photosView=mediaLibrary.photos,videosView=mediaLibrary['phone-videos'];
  function turnPage(photos,offset){
    if(photos){photoOffset=offset;selected='';galleryKey=null}
    else{videoOffset=offset;videoKey=null}
    if(pending)refreshQueued=true;else refresh();
  }
  function videoHint(message,problem=false){
    text('cameraVideoHint',message);
    $('cameraVideoHint').classList.toggle('error',problem);
  }
  function videoProblem(){
    if(!videoDialog.open)return;
    player.pause();
    videoHint('无法播放或编码不受支持，请打开手机录像目录，用本地播放器查看原文件。',true);
  }
  player.onerror=videoProblem;
  player.onloadedmetadata=()=>{
    if(!player.videoWidth)videoProblem();
  };
  function playVideo(video){
    text('cameraVideoTitle',video.name);
    videoHint('播放手机原文件，可用播放器控制音量。');
    videoDialog.showModal();
    player.src='/api/camera/video?id='+encodeURIComponent(video.id);
    player.play().catch(e=>{
      if(!videoDialog.open||e.name==='AbortError')return;
      if(e.name==='NotAllowedError')videoHint('请点播放按钮开始播放。');
      else videoProblem();
    });
  }
  $('cameraVideoClose').onclick=()=>videoDialog.close();
  videoDialog.onclose=()=>{
    player.pause();
    player.removeAttribute('src');
    player.load();
    liveFrame();
  };
  function videos(){
    const rows=info.videos||[],key=[info.video_count,info.video_offset,...rows.map(v=>v.id)].join('/');
    const count=info.video_count||0;
    text('cameraVideoCount',count?'共 '+count+' 段':'等待手机上传');
    if(videoKey===key)return;
    videoKey=key;
    videosView.render(rows,count,videoOffset,n=>turnPage(false,n));
    $('cameraVideoList').replaceChildren(...rows.map(v=>{
      const button=document.createElement('button'),play=document.createElement('i');
      const details=document.createElement('span'),name=document.createElement('b'),meta=document.createElement('small');
      play.innerHTML=icon('play');
      button.title='播放 '+v.name;
      name.textContent=v.name;
      meta.textContent=stamp(v.time,true)+' · '+(v.size>=2**30?(v.size/2**30).toFixed(2)+' GiB':humanSize(v.size));
      details.append(name,meta);button.append(play,details);
      videosView.attach(button,v,()=>playVideo(v));
      const card=document.createElement('div');card.className='videoTile';
      card.append(button,videosView.actions(v));
      return card;
    }));
  }
  function gallery(){
    const {photos,count}=info, key=[count,info.photo_offset,...photos.map(p=>p.id)].join('/');
    text('cameraCount',count?count+' 张':'');
    if(galleryKey===key)return;
    const strip=$('cameraStrip');
    galleryKey=key;
    photosView.render(photos,count,photoOffset,n=>turnPage(true,n));
    if(!photos.some(p=>p.id===selected))selected='';
    strip.replaceChildren(...photos.map(p=>{
      const btn=document.createElement('button'),img=new Image();
      btn.dataset.id=p.id;
      btn.title=p.name+' · '+stamp(p.time,true);
      img.alt=p.name;img.src=photoUrl(p.id)+'&thumb=1';
      btn.append(img);
      photosView.attach(btn,p,()=>{selected=p.id;stage()});
      return btn;
    }));
    strip.scrollLeft=0;
    show('cameraStrip',photos.length>0);
  }
  function hasFrame(){return !failed&&info?.active&&summary?.frame}
  // Decode the next frame before replacing the previous image. Slow phones
  // never queue extra work and previews are discarded when this page is hidden.
  async function liveFrame(){
    const t=hasFrame();
    if(!t||selected||!visible()||videoDialog.open||fetchingFrame||t===lastFrame)return;
    fetchingFrame=true;
    const next=new Image();
    next.src='/api/camera/frame?t='+encodeURIComponent(t);
    try{
      await next.decode();
      if(!visible()||selected||!hasFrame())return;
      next.alt='手机相机实时画面';next.id='cameraLive';
      $('cameraLive').replaceWith(next);
      lastFrame=t;
      show('cameraEmpty',false);show('cameraLiveBadge',true);
      $('cameraExpand').disabled=false;
    }catch{
      // A phone may stop streaming between the status poll and this request.
    }finally{fetchingFrame=false}
  }
  function clearFrame(){
    if(lastFrame){
      $('cameraLive').removeAttribute('src');
      show('cameraLive',false);lastFrame=0;
    }
    show('cameraLiveBadge',false);
  }
  function stage(){
    const frame=hasFrame();
    const photo=info?.photos.find(p=>p.id===selected)||(!frame&&info?.photos[0]);
    const preview=$('cameraPreview');
    show('cameraInfo',!!photo);show('cameraPreview',!!photo);
    show('cameraBackLive',!!photo&&!!frame);
    text('cameraTitle',photo?'照片预览':'手机取景');
    if(photo||!frame)clearFrame();
    show('cameraEmpty',!photo&&!lastFrame);
    $('cameraExpand').disabled=!photo&&!lastFrame;
    for(const b of $('cameraStrip').children)b.setAttribute('aria-pressed',String(photo?.id===b.dataset.id));
    if(photo){
      const actions=$('photoActions');
      if(actions.dataset.id!==photo.id){
        photosView.actions(photo,actions);
        actions.dataset.id=photo.id;
      }
      text('cameraName',photo.name);$('cameraName').title=photo.name;
      text('cameraResolution',photo.width+' × '+photo.height+' · '+humanSize(photo.size));
      text('cameraTime',stamp(photo.time,true));
      const url=photoUrl(photo.id);
      if(preview.getAttribute('src')!==url)preview.src=url;
      return;
    }
    preview.removeAttribute('src');
    text('cameraPrompt',frame?'正在加载画面':info?.online?'手机已连接':'等待手机连接');
    text('cameraHint',info?.online?'手机可拍照、拍视频或选择相册文件。打开实时取景后，这里将显示手机画面。':'扫码配对后，在手机上拍照、拍视频或选择相册文件。');
    liveFrame();
  }
  $('cameraPreview').onerror=()=>{
    if(!$('cameraPreview').hasAttribute('src'))return;
    show('cameraEmpty',true);show('cameraPreview',false);
    $('cameraExpand').disabled=true;
    text('cameraPrompt','照片预览不可用');text('cameraHint','请打开照片目录查看原文件。');
  };
  $('cameraBackLive').onclick=()=>{selected='';stage()};
  $('cameraExpand').onclick=async()=>{
    try{
      if(document.fullscreenElement)await document.exitFullscreen();
      else await $('cameraGallery').requestFullscreen();
    }catch{toast('当前浏览器无法切换全屏',true)}
  };
  document.addEventListener('fullscreenchange',()=>{
    $('cameraExpand').title=document.fullscreenElement?'退出全屏（Esc）':'全屏查看';
  });

  let refreshQueued=false;
  async function refresh(command='',body){
    if(pending||ended)return;
    pending=true;error();pairing();
    try{
      const search='?photos='+photoOffset+'&videos='+videoOffset;
      let next=await api('camera'+(command||search),body);
      if(command&&(photoOffset||videoOffset))next=await api('camera'+search);
      if(ended||refreshQueued)return;
      photoOffset=next.photo_offset||0;videoOffset=next.video_offset||0;
      if(next.online!==info?.online||next.active!==info?.active)reveal=false;
      const host=$('cameraHost'), choice=host.value;
      const hosts=next.hosts.slice();
      if(next.active&&!hosts.includes(next.host))hosts.unshift(next.host);
      if(host.dataset.list!==hosts.join()){
        host.dataset.list=hosts.join();
        host.replaceChildren(...hosts.map(ip=>new Option(ip,ip)));
      }
      host.value=!next.active&&hosts.includes(choice)?choice:hosts.includes(next.host)?next.host:hosts[0]||'';
      if(!hosts.length)error('没有可用的局域网地址，请连接网络后刷新。');
      info=next;
      gallery();videos();stage();
    }catch(e){
      retryAt=Date.now()+3000;
      if(!ended){
        if(videoDialog.open)videoHint(e.message||'无法打开手机录像目录',true);
        else error(e.message||'读取手机连接信息失败');
      }
    }finally{
      pending=false;
      if(!ended)pairing();
      if(refreshQueued){refreshQueued=false;refresh()}
    }
  }
  window.cameraMediaChanged=(kind,focus)=>{
    summary=undefined;retryAt=0;
    if(kind==='photos'){selected=focus||'';galleryKey=null}
    else videoKey=null;
    if(pending){refreshQueued=true;return}
    return refresh();
  };
  window.cameraFolderChanged=(kind='photos')=>{
    // Invalidate IDs even when two folders contain files with identical names.
    retryAt=0;
    summary=undefined;
    if(kind==='photos'){
      photoOffset=0;photosView.reset();
      selected='';galleryKey=null;
      $('cameraStrip').replaceChildren();
      $('cameraPreview').removeAttribute('src');
      show('cameraStrip',false);text('cameraCount','');
      if(info)info={...info,photos:[],count:0};
      stage();
    }else{
      videoOffset=0;videosView.reset();
      videoKey=null;
      $('cameraVideoList').replaceChildren();
      text('cameraVideoCount','');
      if(info)info={...info,videos:[],video_count:0};
    }
    if(pending){refreshQueued=true;return}
    return refresh();
  };
  $('cameraRefresh').onclick=()=>refresh();
  $('cameraStart').onclick=()=>refresh('/start',{host:$('cameraHost').value});
  $('cameraStop').onclick=()=>refresh('/stop',{});
  $('cameraOpen').onclick=()=>refresh('/open',{});
  $('cameraVideoOpen').onclick=$('cameraVideoFolder').onclick=()=>refresh('/videos/open',{});
  window.cameraEnter=()=>{selected='';refresh()};
  window.cameraRefresh=s=>{
    if(!s||ended)return;
    const previous=summary;
    summary=failed?{...s,online:false,frame:0,unreachable:true}:s;
    show('cameraDot',!failed&&s.active);
    $('cameraDot').classList.toggle('online',!!s.online);
    $('navCamera').title=failed?'服务离线':s.online?'手机在线':s.active?'等待手机连接':'手机拍摄';
    if(previous&&s.latest&&s.latest!==previous.latest&&s.count>=previous.count&&!failed&&$('toastUndo').hidden){
      toast('已收到手机照片，已保存到电脑');
    }
    if(previous&&s.latest_video&&s.latest_video!==previous.latest_video&&s.video_count>=(previous.video_count||0)&&!failed&&$('toastUndo').hidden){
      toast('已收到手机录像，已保存到电脑');
    }
    if(!visible()){clearFrame();return}
    if(!!previous?.unreachable!==failed)pairing();
    if(failed){clearFrame();stage();return}
    if(!pending&&Date.now()>=retryAt&&(!info||s.active!==info.active||s.online!==info.online||
       s.count!==info.count||(s.latest||'')!==(info.latest||'')||
       s.video_count!==info.video_count||(s.latest_video||'')!==(info.latest_video||'')))refresh();
    if(!!previous?.frame!==!!summary.frame)stage();
    else liveFrame();
  };
  document.addEventListener('visibilitychange',()=>{if(!visible())clearFrame()});
})();
