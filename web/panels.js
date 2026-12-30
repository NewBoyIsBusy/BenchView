'use strict';
(() => {
  const scopeCard=$('scopeCard'), face=$('meterFace'), screenWrap=$('screenWrap');
  let wide=false,displayKey='';
  let view='DMM',saving=false;

  // The display itself is always a frame from the meter. Local controls live
  // in their own dialog and never cover or redraw a saved instrument frame.
  function updateLamps(d){
    const ok=d.online&&!failed;
    for(const [id,on] of [['meterPower',ok],['lampFront',ok&&d.terminals==='front'],['lampRear',ok&&d.terminals==='rear']])
      $(id).setAttribute('fill',on?'#36fc33':'#bdc6bd');
    face.querySelector('[data-hard="TRIGGER"]').setAttribute('aria-disabled',$('single').disabled);
  }
  function meterMenu(key){
    if(!key||!state||busy)return;
    const d=state.dmm;
    if(key==='HELP')return ask('万用表面板','屏幕显示 DMM6500 的实机画面。FUNCTION 选择测量功能，MENU 选择量程，TRIGGER 单次测量，HOME 打开测量控制，APPS 查看统计。更改功能或量程前请先停止连续采样。\n\n如需操作触摸屏，请在原机网页打开 Virtual Front Panel。','知道了','loginBox');
    if(key==='EXIT')return;
    if(key==='TRIGGER'){
      if($('single').disabled)return toast(d.continuous?'请先停止连续测量':'请先连接万用表并启用远控');
      return $('single').click();
    }
    if(key==='APPS'){
      const values=historyData.filter(([t])=>state.now-t<=60).map(p=>p[1]);
      const stats=values.length?'最小值　'+fmt(Math.min(...values),d.unit,6)+'\n平均值　'+fmt(values.reduce((a,b)=>a+b,0)/values.length,d.unit,6)+'\n最大值　'+fmt(Math.max(...values),d.unit,6):'暂无新读数';
      return ask('万用表统计 · 近 60 秒',stats+'\n\n共 '+values.length+' 条新读数','关闭','loginBox');
    }
    const dialog=$('meterMenu'),buttons=$('meterMenuActions');
    const kind=key==='MENU'?'range':'mode';
    const home=key==='HOME';
    text('meterMenuTitle',home?'万用表控制':kind==='range'?'选择量程':'测量功能');
    buttons.replaceChildren();
    function add(label,handler,disabled=false,selected=false){
      const button=document.createElement('button');
      button.textContent=label;button.disabled=disabled;
      if(selected)button.className='accent';
      button.onclick=()=>{dialog.close();handler()};
      buttons.append(button);
    }
    const disabled=!d.online||failed||!d.remote;
    let hint=disabled?'请先连接万用表并启用远控。':d.continuous?'请先停止连续测量，再更改功能或量程。':'';
    if(home){
      add('测量功能',()=>meterMenu('FUNCTION'));
      add('量程',()=>meterMenu('MENU'));
      add('单次测量',()=>$('single').click(),$('single').disabled);
      add(d.continuous?'停止测量':'连续测量',()=>$('continuous').click(),$('continuous').disabled);
    }else{
      const control=$(kind);
      for(const option of control.options){
        if(!option.value||option.textContent==='—')continue;
        const value=option.value,label=option.textContent;
        add(label,()=>{
          if(d.host!==state.dmm.host||d.function!==state.dmm.function||control.disabled)return toast('万用表状态已变化，请重新选择');
          if(value===control.value)return;
          if(kind==='range')changeRange(value,label);else changeMode(value);
        },control.disabled,option.selected);
      }
      if(!hint&&!buttons.children.length)hint='当前功能不提供手动量程。';
    }
    text('meterMenuHint',hint);show('meterMenuHint',!!hint);
    dialog.showModal();
  }
  $('meterMenuClose').onclick=()=>$('meterMenu').close();
  face.addEventListener('click',e=>meterMenu(e.target.closest('[data-hard]')?.dataset.hard));
  face.addEventListener('keydown',e=>{
    if(e.key==='Enter'||e.key===' '){e.preventDefault();if(!e.repeat)meterMenu(e.target.closest('[data-hard]')?.dataset.hard)}
  });

  function updateFace(){
    togglePresets();
    placeDisplays();
    window.meterLiveRefresh?.();
    if (!state)return;
    const meter=view==='DMM', d=state.dmm,o=state.scope, current=meter?d:o;
    const valid=current.online&&!failed;
    updateLamps(d);
    if(view==='Scope'&&!wide)window.zdsUpdate?.(o,busy||failed||!valid);
    statusBadge('faceOnline',valid,meter?(valid?(d.remote?'远控中':'已识别'):'离线'):scopeLabel(state));
    text('faceIP',current.host);
    show('faceWeb',!!current.host);
    $('faceWeb').href=$(meter?'dmmLink':'scopeLink').href;
    $('captureMeter').disabled=saving||busy||failed||!d.online;
    $('savePC').disabled=saving||busy||(meter?$('captureMeter').disabled:$('capture').disabled);
    $('savePC').title=$(meter?'captureMeter':'capture').title+'（Ctrl+S）';
    show('frontRange',!!d.remote);
    for(const id of ['frontSingle','frontContinuous'])show(id,!!d.remote);
    $('frontSingle').disabled=$('single').disabled;
    $('frontContinuous').disabled=$('continuous').disabled;
    $('frontRange').disabled=$('range').disabled;
    $('frontContinuous').lastElementChild.textContent=d.continuous?'停止测量':'连续测量';
    $('frontContinuous').firstElementChild.innerHTML=icon(d.continuous?'stop':'play');
    $('frontContinuous').classList.toggle('active',!!d.continuous);
    text('faceStatus',!valid?current.error||'连接不可用':meter&&!d.remote?'万用表 · 仅识别设备':meter?
         (modes[d.function]||'测量')+'  ·  '+(Number.isFinite(d.value)?fmt(d.value,d.unit,8):'—'):
         '时基  '+fmt(o.timebase,'s')+'/div  ·  '+fmt(o.sample_rate,'Sa/s'));
    text('faceExtra',!valid?'':meter&&!d.remote?'保留当前档位、量程和触发方式':meter?(d.status||'')+'  ·  '+(d.terminals==='rear'?'后面板':'前面板'):wide?'原屏 · Ctrl+S 截图':'滚轮调节旋钮，点击中心按下');
  }
  let presets=[],presetView;
  const deviceNames={scope:'示波器',dmm:'万用表'};
  const panelDevice=()=>({Scope:'scope',DMM:'dmm'})[view]||'all';
  const selectionKey=device=>'benchview.preset.'+device;
  const deviceLabel=devices=>devices.length===2?'双机':deviceNames[devices[0]];
  function targets(item){
    return Object.keys(item.devices).filter(k=>panelDevice()==='all'||k===panelDevice());
  }
  function presetLabel(item){
    const names=targets(item);
    const partial=names.length<Object.keys(item.devices).length;
    return (partial?'双机 → ':'')+deviceLabel(names)+' · '+item.name;
  }
  function currentUI(){
    return {interval:Number($('interval').value),video:$('syncVideo').checked,period};
  }
  function chosen(){
    return presets.find(e=>e.id===$('presetSelect').value);
  }
  function togglePresets(){
    if(presetView!==panelDevice())renderPresets();
    const selection=chosen();
    $('presetSave').disabled=busy||failed||!state||(!state.dmm.remote&&!state.scope.online);
    $('presetSelect').disabled=busy||!selection;
    $('presetApply').disabled=busy||failed||!state||!selection;
    $('presetDelete').disabled=busy||failed||!selection;
    $('presetDelete').title=selection?'删除设置 · '+deviceLabel(Object.keys(selection.devices))+' · '+selection.name:'没有可删除的设置';
    $('presetApply').title=selection?describe(selection):'请先保存设置';
    $('presetSelect').title=selection?presetLabel(selection)+'\n'+describe(selection):'暂无可用设置';
  }
  function describe(item){
    const devices=targets(item);
    const d=devices.includes('dmm')&&item.devices.dmm,s=devices.includes('scope')&&item.devices.scope;
    const lines=[devices.length===2?'同时应用示波器和万用表':'仅应用'+deviceLabel(devices)];
    if(s){
      const active=s.channels.filter(c=>c.enabled).map(c=>'CH'+c.id+' '+fmt(c.scale,c.unit)+'/div').join('、');
      lines.push('示波器  '+fmt(s.timebase,'s')+'/div · '+(active||'无活动通道'));
    }
    if(d)lines.push('万用表  '+(modes[d.function]||d.function)+' · '+(d.auto?'自动量程':d.range?fmt(d.range,d.unit):'固定档位')+' · '+(d.terminals==='front'?'前端子':'后端子'));
    if(devices.length<Object.keys(item.devices).length){
      lines.push('保留当前记录、录像和趋势选项。要同时应用两台仪器，请前往双机监测。');
    }else{
      lines.push('记录间隔 '+item.ui.interval+' 秒'+(item.ui.video?' · 同步录像':''));
    }
    return lines.join('\n');
  }
  function renderPresets(){
    presetView=panelDevice();
    const sel=$('presetSelect'),key=selectionKey(presetView);
    const prev=localStorage.getItem(key)||localStorage.getItem('benchview.preset');
    const visible=presets.filter(item=>targets(item).length);
    sel.replaceChildren();
    if(!visible.length)sel.add(new Option('暂无'+(deviceNames[presetView]||'')+'设置',''));
    for(const backup of [false,true]){
      const group=document.createElement('optgroup');
      group.label=backup?'应用前备份':'已保存的设置';
      const entries=visible.filter(e=>e.backup===backup);
      for(const item of entries){
        const duplicate=entries.some(e=>e!==item&&e.name===item.name);
        const display=presetLabel(item)+(backup||duplicate?'  ·  '+stamp(item.created,true):'');
        const opt=new Option(display,item.id);
        opt.title=describe(item);group.append(opt);
      }
      if(entries.length)sel.append(group);
    }
    if(visible.some(e=>e.id===prev))sel.value=prev;
    if(sel.value)localStorage.setItem(key,sel.value);
    else localStorage.removeItem(key);
  }
  async function loadPresets() {
    try{
      presets=await api('presets');
      renderPresets();
      togglePresets();
    }catch(e){toast('设置列表读取失败，'+e.message,true)}
  }
  window.refreshPresets=loadPresets;
  $('presetSelect').onchange=()=>{
    localStorage.setItem(selectionKey(panelDevice()),$('presetSelect').value);
    togglePresets();
  };
  const presetsChanged=()=>localStorage.setItem('benchview.presetsChanged',String(Date.now()));
  window.addEventListener('storage',e=>{
    if(e.key==='benchview.presetsChanged')loadPresets();
  });
  $('presetDelete').onclick=()=>action(async()=>{
    const item=chosen();
    if(!item)return;
    const devices=Object.keys(item.devices);
    const label=deviceLabel(devices)+' · '+item.name;
    const detail=(item.backup?'应用前备份':'已保存的设置')+'「'+label+'」\n保存时间  '+stamp(item.created,true);
    const scope=devices.length===2?'这是双机方案，删除后两台仪器的面板都会移除此版本。':'只移除此版本，其他同名方案保留。';
    if(!await ask('删除设置',detail+'\n\n'+scope+'文件将移入「设置 / 已删除」，不会改动仪器或测量记录。','删除设置','',true))return;
    const keys=['benchview.preset',...['scope','dmm','all'].map(selectionKey)];
    const prior=keys.filter(k=>localStorage.getItem(k)===item.id);
    await api('presets/delete',{id:item.id,confirmed:true});
    prior.forEach(k=>localStorage.removeItem(k));
    presets=presets.filter(e=>e.id!==item.id);
    renderPresets();presetsChanged();
    toast('已删除「'+label+'」',false,()=>action(async()=>{
      await api('presets/restore',{id:item.id});
      prior.forEach(k=>localStorage.setItem(k,item.id));
      if(targets(item).length)localStorage.setItem(selectionKey(panelDevice()),item.id);
      await loadPresets();presetsChanged();
      toast('已恢复「'+label+'」');
    }));
  });
  $('presetName').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)$('confirm').click()};
  $('presetSave').onclick=()=>action(async()=>{
    const panel=panelDevice();
    for(const [id,key] of [['saveScope','scope'],['saveDmm','dmm']]){
      const available=state[key].online&&(key!=='dmm'||state.dmm.remote);
      $(id).checked=available&&(panel==='all'||panel===key);
      $(id).disabled=!available;
    }
    $('presetName').value='测量设置 '+stamp(state.now,true).slice(5);
    const prompt=ask('保存设置',!state.dmm.remote?'万用表未启用远控。保存万用表参数前，请先在万用表页启用远控。':'勾选要保存的仪器。两台都选时，保存为双机设置。','保存设置','presetBox');
    $('presetName').select();
    if(!await prompt)return;
    const devices=[];
    if($('saveScope').checked)devices.push('scope');
    if($('saveDmm').checked)devices.push('dmm');
    const name=$('presetName').value.trim();
    if(!devices.length||!name)throw new Error('请输入名称并勾选至少一台仪器');
    toast('正在读取仪器设置…');
    const saved=await api('presets/save',{name,devices,ui:currentUI()});
    presetsChanged();
    const list=panel==='all'||devices.includes(panel)?panel:devices[0];
    localStorage.setItem(selectionKey(list),saved.id);
    await loadPresets();
    toast('已保存「'+deviceLabel(devices)+' · '+saved.name+'」'+(list===panel?'':'，请到'+deviceLabel(devices)+'页查看'));
  });
  $('presetApply').onclick=()=>action(async()=>{
    const item=chosen();
    if(!item)return;
    const devices=targets(item);
    if(!devices.length)throw new Error('当前设置不适用于此面板');
    const d=devices.includes('dmm')&&item.devices.dmm, now=state.dmm;
    if(d&&!now.remote)throw new Error('应用万用表设置前，请先在万用表页启用远控');
    if(state.record.active)throw new Error('请先停止记录，再应用设置');
    if(d&&now.continuous)throw new Error('请先停止万用表连续测量，再应用万用表设置');
    for(const key of devices)if(!state[key].online)throw new Error(deviceNames[key]+'尚未连接');
    const change=d&&(d.function!==now.function||d.auto!==now.auto||(!d.auto&&d.range!==now.range));
    if(change&&!await ask('应用设置',describe(item)+'\n\n万用表档位将发生变化，请确认端子、接线与目标功能匹配。应用前会自动备份当前设置。','应用设置','',true))return;
    const label=deviceLabel(devices)+' · '+item.name;
    toast('正在核对并应用「'+label+'」…');
    try{
      const res=await api('presets/apply',{id:item.id,devices,confirmed:!!change,ui:currentUI()});
      $('interval').value=res.ui.interval;$('syncVideo').checked=!!res.ui.video;
      document.querySelector('[data-seconds="'+res.ui.period+'"]').click();
      toast('已应用「'+label+'」');
    }finally{await loadPresets();presetsChanged()}
  });
  loadPresets();
  window.frontRefresh=updateFace;
  window.frontControl=(type,value)=>action(async()=>{
    if(view!=='Scope'||!state.scope.online)return;
    await send('scope',type,value);
  });
  async function capture(device) {
    if(!state||saving||failed||busy||$('mediaDialog').open)return;
    saving=true;
    try{
      updateFace();
      if(device==='scope'&&!lastFrame)throw new Error('请等待示波器画面');
      const payload=device==='scope'?{device,frame:lastFrame}:{device,host:state.dmm.host};
      if(device==='dmm'&&$('dmmScreen').dataset.frame)payload.frame=$('dmmScreen').dataset.frame;
      await promptScreenshot(payload);
    }catch(e){toast('截图未保存，'+e.message,true)}
    finally{saving=false;updateFace()}
  }
  $('capture').onclick=()=>capture('scope');
  $('captureMeter').onclick=()=>capture('dmm');
  $('savePC').onclick=()=>capture(view==='DMM'?'dmm':'scope');
  $('savePC').setAttribute('aria-keyshortcuts','Control+S');
  $('navLive').title='双机监测 · Ctrl+S 同时保存两台仪器原屏';
  async function capturePair(){
    const screen=$('dmmScreen');
    const dmm={host:state.dmm.host};
    if($('meterScreenWrap').hidden)dmm.latest=true;
    else dmm.frame=screen.hidden?'':screen.dataset.frame||'';
    const scope={host:state.scope.host,frame:$('screen').hidden?0:lastFrame};
    saving=true;
    const loading=setTimeout(()=>toast('正在保存双机原屏…'),600);
    try{
      updateFace();
      const {saved,errors,folder}=await api('screenshot/pair',{scope,dmm});
      const details=['scope','dmm'].map(k=>deviceNames[k]+(saved[k]?'已保存 '+saved[k]:'未保存，'+errors[k]));
      toast(details.join(' · ')+(Object.keys(saved).length?' · '+folder:''),!!Object.keys(errors).length);
    }catch(e){toast('双机截图未完成，'+e.message,true)}
    finally{clearTimeout(loading);saving=false;updateFace()}
  }
  document.addEventListener('keydown',e=>{
    if(e.defaultPrevented||!e.ctrlKey||e.shiftKey||e.altKey||e.metaKey||e.key.toLowerCase()!=='s')return;
    if(!['DMM','Scope','Live'].includes(view))return;
    e.preventDefault();
    if(e.repeat||e.isComposing||busy||saving||!state||ended||failed||document.querySelector('dialog[open]'))return;
    if(e.target.isContentEditable||e.target.closest?.('input,textarea,select,[contenteditable]'))return;
    if(view==='Live')capturePair();
    else $('savePC').click();
  },true);
  $('fileShots').onclick=$('openShots').onclick=async()=>{
    try{await api('screenshots/open',{})}catch(e){toast(e.message,true)}
  };
  $('frontRange').onclick=()=>meterMenu('MENU');
  $('frontSingle').onclick=()=>$('single').click();
  $('frontContinuous').onclick=()=>$('continuous').click();
  $('frontMonitor').onclick=()=>{navigate('Live');$('channels').scrollIntoView({behavior:'smooth',block:'center'})};
  function toggleFull(el) {
    if(document.fullscreenElement)document.exitFullscreen().catch(()=>{});
    else el.requestFullscreen().catch(()=>toast('当前浏览器不支持面板全屏',true));
  }
  $('faceExpand').onclick=()=>toggleFull($('front'));
  $('frontZoom').onclick=()=>toggleFull(screenWrap);
  function placeDisplays(){
    const scope=view==='Scope',meter=view==='DMM';
    wide=!!state?.wide?.[panelDevice()];
    $('frontWide').disabled=!state||busy||failed;
    const key=view+wide;
    if(displayKey===key)return;
    displayKey=key;
    show('faceScope',scope&&!wide);
    show('faceDMM',meter&&!wide);
    show('wideDisplay',wide);
    // Move existing screen nodes, preserving each stream and the dual monitor's display choice.
    if(scope)$(wide?'wideDisplay':'zdsDisplay').append(screenWrap);
    else if(screenWrap.parentElement!==scopeCard)scopeCard.insertBefore(screenWrap,scopeCard.querySelector('.scopeActions'));
    const raw=$('meterScreenWrap');
    if(meter)$(wide?'wideDisplay':'meterInset').append(raw);
    else if(raw.parentElement!==$('meterReadout').parentElement)$('meterReadout').before(raw);
    show('meterScreenWrap',meter||$('meterOriginal').getAttribute('aria-pressed')==='true');
    $('frontWide').setAttribute('aria-pressed',String(wide));
    $('frontWide').lastElementChild.textContent=wide?'退出宽屏':'宽屏';
    $('frontWide').title=wide?'返回仿真面板':'隐藏仿真面板，等比显示仪器原屏';
  }
  $('frontWide').onclick=()=>action(()=>post('display/wide',{device:panelDevice(),enabled:!wide}));
  document.addEventListener('fullscreenchange',()=>{
    $('faceExpand').title=document.fullscreenElement?'退出全屏（Esc）':'面板全屏';
    (document.fullscreenElement||document.body).append($('toast'));
  });
  function navigate(tab) {
    view=tab;
    const physical=tab==='DMM'||tab==='Scope';
    text('pageName',$('nav'+tab).textContent.trim());
    text('deviceName',tab==='Scope'?'ZLG  ZDS3024 Plus':'KEITHLEY  DMM6500');
    show('front',physical);show('files',tab==='Files');show('live',tab==='Live');
    show('camera',tab==='Camera');show('profileTools',tab!=='Camera');
    show('dmmActions',tab==='DMM');show('scopeActions',tab==='Scope');
    $('front').classList.toggle('scopeView',tab==='Scope');
    all('nav button[id^="nav"]').forEach(btn=>{
      btn.classList.toggle('selected',btn.id==='nav'+tab);btn.setAttribute('aria-pressed',String(btn.id==='nav'+tab))
    });
    if(tab==='Files')listFiles();
    if(tab==='Live')draw();
    if(tab==='Camera')window.cameraEnter?.();
    updateFace();
    window.scrollTo(0,0);
  }
  for (const tab of ['DMM','Scope','Live','Camera','Files'])$('nav'+tab).onclick=()=>navigate(tab);
  navigate('DMM');
})();

