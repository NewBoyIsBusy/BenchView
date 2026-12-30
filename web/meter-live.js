'use strict';
(() => {
  const wrap=$('meterScreenWrap');
  let host='',problem='',running=null,timer,displayUrl='';

  function visible(){
    return !ended&&!document.hidden&&!wrap.hidden&&(!$('live').hidden||(!$('front').hidden&&$('front').contains(wrap)))&&
      (!document.fullscreenElement||document.fullscreenElement.contains(wrap));
  }
  function clearFrame(){
    const frame=$('dmmScreen');
    frame.hidden=true;
    delete frame.dataset.frame;
    frame.removeAttribute('src');
    if(displayUrl)URL.revokeObjectURL(displayUrl);
    displayUrl='';
    text('meterScreenTime','');
    $('meterScreenExpand').disabled=true;
  }
  function stop(){
    clearTimeout(timer);
    running?.abort();
    running=null;
    clearFrame();
  }
  function placeholder(message,retry=false){
    show('meterScreenEmpty',true);
    $('meterScreenEmpty').classList.toggle('error',retry);
    text('meterScreenMessage',message);
    show('meterScreenRetry',retry);
  }

  async function loadFrame(controller){
    if(running!==controller||!visible())return;
    let url='';
    const timeout=setTimeout(()=>controller.abort(),19000);
    try{
      const res=await fetch('/api/dmm/screen',{cache:'no-store',headers:{'X-BenchView':'1'},signal:controller.signal});
      if(!res.ok){
        const data=await res.json().catch(()=>null);
        const fallback=[401,403].includes(res.status)?'万用表网页登录失败，请检查原机账号。':'读取万用表原屏失败（HTTP '+res.status+'）';
        throw new Error(data?.error||fallback);
      }
      const id=res.headers.get('X-Frame-Id');
      if(!id)throw new Error('原屏缺少画面编号，请重试。');
      url=URL.createObjectURL(await res.blob());
      const image=new Image();
      image.id='dmmScreen';image.alt='DMM6500 实时原屏';
      image.src=url;
      await image.decode();
      if(running!==controller||!visible())return;
      // Swap pixels and frame ID together so a screenshot always matches what was visible.
      image.dataset.frame=id;
      $('dmmScreen').replaceWith(image);
      if(displayUrl)URL.revokeObjectURL(displayUrl);
      displayUrl=url;url='';
      show('meterScreenEmpty',false);
      text('meterScreenTime','更新于 '+stamp(Date.now()/1000));
      $('meterScreenExpand').disabled=false;
      timer=setTimeout(()=>loadFrame(controller),500);
    }catch(e){
      if(running!==controller||ended)return;
      problem=controller.signal.aborted?'读取万用表原屏超时。':e.name==='EncodingError'?'原屏图像无法解码。':
        e instanceof TypeError?'无法连接本机服务，请检查连接。':e.message;
      stop();
      placeholder(problem,true);
    }finally{
      clearTimeout(timeout);
      if(url)URL.revokeObjectURL(url);
    }
  }

  function refresh(){
    if(ended)return;
    const d=state?.dmm;
    if(host!==d?.host){stop();host=d?.host;problem=''}
    if(!visible()||failed||!d?.online){
      if(running)stop();
      placeholder(failed?'本机服务已断开':d&&!d.online?d.host?d.error||'万用表离线，等待连接…':'请先设置万用表 IP 地址':'正在连接万用表…');
      return;
    }
    if(problem){placeholder(problem,true);return}
    if(running)return;
    placeholder('正在读取万用表原屏…');
    running=new AbortController();
    loadFrame(running);
  }
  function select(original){
    for(const id of ['meterOriginal','meterDigits']){
      const selected=(id==='meterOriginal')===original;
      $(id).classList.toggle('on',selected);
      $(id).setAttribute('aria-pressed',String(selected));
    }
    show('meterScreenWrap',original);show('meterScreenExpand',original);
    show('meterReadout',!original);
    refresh();
  }
  $('meterOriginal').onclick=()=>select(true);
  $('meterDigits').onclick=()=>select(false);
  $('meterScreenRetry').onclick=()=>{problem='';refresh()};
  $('meterScreenExpand').onclick=()=>wrap.requestFullscreen().catch(()=>toast('当前浏览器不支持全屏',true));
  document.addEventListener('visibilitychange',refresh);
  document.addEventListener('fullscreenchange',refresh);
  window.meterLiveRefresh=refresh;
  refresh();
})();
