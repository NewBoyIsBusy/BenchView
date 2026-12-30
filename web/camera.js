'use strict';
(() => {
  let info, summary, pending=false, selected='', reveal=false, mode='live';
  let fetchingFrame=false, lastFrame=0, qrKey='', galleryKey='', retryAt=0;
  const visible=()=>!$('camera').hidden&&!document.hidden&&!ended;
  const modes={
    live:['cameraModeLive','扫码开启实时取景','首次使用请先点「首次配对」配置信任证书。再次扫码后，在手机上开启相机。'],
    basic:['cameraModeBasic','扫码使用手机相机拍照','无需安装证书。手机确认后，照片以 HTTP 明文上传，不提供实时取景。'],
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
  $('cameraQr').onerror=()=>{if(qrKey){qrKey='';error('无法读取配对二维码，请重新打开手机拍照页。')}};

  const photoUrl=id=>'/api/camera/photo?id='+encodeURIComponent(id);
  function gallery(){
    const {photos,count}=info, key=photos.map(p=>p.id).join('/');
    text('cameraCount',count?count+' 张':'');
    if(galleryKey===key)return;
    const strip=$('cameraStrip');
    galleryKey=key;
    if(!photos.some(p=>p.id===selected))selected='';
    strip.replaceChildren(...photos.map(p=>{
      const btn=document.createElement('button'),img=new Image();
      btn.dataset.id=p.id;
      btn.title=p.name+' · '+stamp(p.time,true);
      img.alt=p.name;img.src=photoUrl(p.id)+'&thumb=1';
      btn.append(img);
      btn.onclick=()=>{selected=p.id;stage()};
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
    if(!t||selected||!visible()||fetchingFrame||t===lastFrame)return;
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
      text('cameraName',photo.name);$('cameraName').title=photo.name;
      text('cameraResolution',photo.width+' × '+photo.height+' · '+humanSize(photo.size));
      text('cameraTime',stamp(photo.time,true));
      const url=photoUrl(photo.id);
      if(preview.getAttribute('src')!==url)preview.src=url;
      return;
    }
    preview.removeAttribute('src');
    text('cameraPrompt',frame?'正在加载画面':info?.online?'手机已连接':'等待手机连接');
    text('cameraHint',info?.online?'在手机上开启相机即可实时取景。普通拍照仅在确认后显示照片。':'配对后，在手机上开启取景并按快门。');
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

  async function refresh(command='',body){
    if(pending||ended)return;
    pending=true;error();pairing();
    try{
      const next=await api('camera'+command,body);
      if(ended)return;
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
      gallery();stage();
    }catch(e){
      retryAt=Date.now()+3000;
      if(!ended)error(e.message||'读取手机连接信息失败');
    }finally{
      pending=false;
      if(!ended)pairing();
    }
  }
  $('cameraRefresh').onclick=()=>refresh();
  $('cameraStart').onclick=()=>refresh('/start',{host:$('cameraHost').value});
  $('cameraStop').onclick=()=>refresh('/stop',{});
  $('cameraOpen').onclick=()=>refresh('/open',{});
  window.cameraEnter=()=>{selected='';refresh()};
  window.cameraRefresh=s=>{
    if(!s||ended)return;
    const previous=summary;
    summary=failed?{...s,online:false,frame:0,unreachable:true}:s;
    show('cameraDot',!failed&&s.active);
    $('cameraDot').classList.toggle('online',!!s.online);
    $('navCamera').title=failed?'服务离线':s.online?'手机在线':s.active?'等待手机连接':'手机拍照';
    if(previous&&s.latest&&s.latest!==previous.latest&&s.count>=previous.count&&!failed&&$('toastUndo').hidden){
      toast('已收到手机照片，已保存到电脑');
    }
    if(!visible()){clearFrame();return}
    if(!!previous?.unreachable!==failed)pairing();
    if(failed){clearFrame();stage();return}
    if(!pending&&Date.now()>=retryAt&&(!info||s.active!==info.active||s.online!==info.online||
       s.count!==info.count||(s.latest||'')!==(info.photos[0]?.id||'')))refresh();
    if(!!previous?.frame!==!!summary.frame)stage();
    else liveFrame();
  };
  document.addEventListener('visibilitychange',()=>{if(!visible())clearFrame()});
})();
