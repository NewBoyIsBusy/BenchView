'use strict';
(() => {
  const scopeCard=$('scopeCard'), face=$('meterFace'), screenWrap=$('screenWrap');
  let view='DMM',page=2,pageKey='',saving=false;
  const ns='http://www.w3.org/2000/svg';
  const functions=[
    ['DCV','VOLT:DC','DC VOLTAGE'],['DCI','CURR:DC','DC CURRENT'],['2W Ω','RES','2W RESISTANCE'],['Freq','FREQ','FREQUENCY'],['Temp','TEMP','TEMPERATURE'],
    ['ACV','VOLT:AC','AC VOLTAGE'],['ACI','CURR:AC','AC CURRENT'],['4W Ω','FRES','4W RESISTANCE'],['Period','PER','PERIOD'],['Cap','CAP','CAPACITANCE'],
    ['Digi V',null],['Digi I',null],['Cont','CONT','CONTINUITY'],['Diode','DIOD','DIODE'],['Ratio',null]
  ];
  const panelTitles=['HOME','RANGE','FUNCTIONS','STATISTICS','SYSTEM'];
  const terminalName=d=>d.terminals==='rear'?'Rear':d.terminals==='front'?'Front':'—';
  const lamp=(id,on)=>$(id).setAttribute('fill',on?'#36fc33':'#bdc6bd');
  const element=(parent,name,attrs={},label)=>{
    const item=document.createElementNS(ns,name);
    Object.entries(attrs).forEach(([k,v])=>item.setAttribute(k,v));
    if (label!==undefined)item.textContent=label;
    parent.append(item);
    return item;
  };
  function label(x,y,content,size=15,color='#ddd',bold=false) {
    return element($('meterPage'),'text',{x,y,'font-size':size,fill:color,'font-weight':bold?'bold':'normal'},content);
  }
  function btn(x,y,w,title,command,on=false,disabled=false,help=''){
    const t=element($('meterPage'),'g',{transform:'translate('+x+' '+y+')'});
    const g=element(t,'g',{class:'soft',role:'button',tabindex:disabled?-1:0,'data-task':command,'aria-label':title,'aria-disabled':disabled});
    element(g,'title',{},help||title);
    element(g,'rect',{width:w,height:36,rx:5,fill:'url(#lcdKey)',stroke:'#232323'});
    element(g,'text',{x:w/2,y:23,'font-weight':'bold','font-size':title.length>8?13:15.4,'text-anchor':'middle',fill:on?'#ffe628':disabled?'#555':'#101010'},title);
  }
  function meterScreen(d){
    const ok=d.online&&!failed, local=ok&&!d.remote,number=ok&&Number.isFinite(d.value);
    const v=number?d.value:null;
    text('meterLink',local?'LAN':ok?'TCPIP':'OFFLINE');
    text('meterStatus',!ok?'离线':d.continuous?'连续测量':d.status||'');
    $('meterStatus').setAttribute('fill',!ok||!d.live?'#ffd174':'#ddd');
    text('meterRun',!ok||local?'—':d.continuous?'RUN':/EMPTY|IDLE|ABORTED/.test(d.trigger)?'IDLE':'BUSY');
    $('bufferLevel').setAttribute('width',Math.min(48,Math.floor(48*(d.buffer_count||0)/(d.buffer_capacity||1))));
    text('meterMode',ok&&!local?(functions.find(i=>i[1]===d.function)?.[2]||'MEASUREMENT')+': '+terminalName(d):'DMM6500');
    text('meterImpedance',ok?d.impedance||'':'');
    text('meterZero',ok&&d.autozero?'AZERO':'');
    text('meterSign',!number?'':v<0?'−':'+');
    let read=local?'未启用远控':'—';
    if(number) {
      const a=Math.abs(v);
      if(d.range&&d.range>=1&&d.range<=1000&&['V','Ω','A'].includes(d.unit)&&a<10000){
        read=a.toFixed(Math.max(0,6-Math.round(Math.log10(d.range))))+d.unit;
      }else read=eng(a,d.unit,7,true).join('');
    }
    text('meterValue',read);
    $('meterValue').setAttribute('font-size',local?38:Math.min(76,Math.round(775/read.length)));
    text('meterRange',ok&&d.range?fmt(d.range,d.unit).replace(' ',''):'—');
    text('meterAuto',!ok||!d.ranges?.length?'—':d.auto?'Auto':'Manual');
    text('meterTime',local?'已保留原机状态，启用远控后可读取数据':number&&d.sample_time?'仪器时间  '+stamp(d.sample_time):'');
    lamp('screenLED',ok);lamp('meterPower',ok);lamp('lampFront',ok&&d.terminals==='front');lamp('lampRear',ok&&d.terminals==='rear');
    for(const name of ['RANGE','TRIGGER']){
      const disabled=!ok||local||busy||!!d.continuous||(name==='RANGE'&&!d.ranges?.length);
      face.querySelector('[data-hard="'+name+'"]').setAttribute('aria-disabled',disabled);
    }
    renderPage(d);
  }
  function go(p){page=p;pageKey='';renderPage(state?.dmm||{})}
  function renderPage(d) {
    const live=d.online&&d.remote&&!failed,lock=busy||!live||d.continuous||!modes[d.function];
    const signature=[page,d.function,live,d.auto,d.range,d.continuous,lock,d.unit,d.ranges?.join(','),d.terminals].join('|');
    if(signature===pageKey&&page!==3&&page!==4){
      if(page===0)text('homeCount',String(d.buffer_count??'—'));
      return;
    }
    pageKey=signature;
    text('lcdTitle',panelTitles[page]);
    Array.from($('meterDots').children).forEach((g,i)=>g.lastElementChild.setAttribute('fill',page===i?'#eee':'#080808'));
    $('meterPage').replaceChildren();
    if(page===2){
      functions.forEach(([caption,f],i)=>{
        const disabled=lock||!f;
        btn(203+i%5*98,256+Math.floor(i/5)*45,71,caption,f?'func/'+f:'unavailable',!!f&&f===d.function,disabled,
          !f?'请在原机面板操作':d.continuous?'请先停止连续测量':modes[f]);
      });
    }else if(page===1){
      if(!d.ranges?.length){label(177,304,'当前功能不提供手动量程。');btn(178,330,115,'Functions','page/2');return}
      const levels=[['auto','Auto'],...d.ranges.map(v=>[v,fmt(v,d.unit)])];
      levels.forEach(([v,title],i)=>btn(176+(i%5)*106,256+Math.floor(i/5)*45,94,title,'range/'+v,v==='auto'?d.auto:!d.auto&&v===d.range,lock));
      if(d.continuous)label(180,374,'更改量程前，请先停止连续测量。',13,'#ffd174');
    }else if(page===0){
      label(176,273,'测量功能',14,'#99a9b7');label(347,273,'量程',14,'#99a9b7');label(540,273,'缓冲区读数',14,'#99a9b7');
      label(176,305,modes[d.function]||'—',21,'#77e375',true);label(347,305,fmt(d.range,d.unit),21,'#77e375',true);
      label(540,305,String(d.buffer_count??'—'),21,'#77e375',true).id='homeCount';
      btn(176,337,114,'Functions','page/2');btn(306,337,114,'Range','page/1');btn(436,337,114,'Single','single',false,lock);
      btn(566,337,114,d.continuous?'Stop':'Continuous','continuous',d.continuous,!live||busy);
    }else if(page===3){
      const values=historyData.filter(([t])=>state.now-t<=60).map(p=>p[1]);
      const nums=values.length?[Math.min(...values),values.reduce((a,b)=>a+b,0)/values.length,Math.max(...values)]:[null,null,null];
      ['MIN','AVG','MAX'].forEach((n,i)=>{
        label(177+i*177,278,n,15,'#aaa',true);
        label(177+i*177,314,fmt(nums[i],d.unit,6),21,'#65e566',true);
      });
      label(177,362,'最近 60 秒  ·  '+values.length+' 条新读数',15);
    }else{
      label(177,277,'DMM6500     '+(d.firmware||''),19,'#66e46b',true);
      label(177,308,(d.host||'')+'     TCP 5025     '+(d.language||''),16);
      label(177,335,d.remote?'defbuffer1      '+d.buffer_count+' / '+d.buffer_capacity:d.status||d.error||'连接中',14);
      label(177,366,'按 HELP 查看面板操作。',14,'#aaa');
    }
  }
  panelTitles.forEach((name,i)=>{
    const g=element($('meterDots'),'g',{'data-task':'page/'+i,tabindex:0,role:'button','aria-label':name+' 页面'});
    element(g,'title',{},name);element(g,'rect',{x:381+i*18,y:219,width:18,height:24,fill:'transparent'});
    element(g,'circle',{cx:390+i*18,cy:230,r:4.3,stroke:'#444',fill:'#111'});
  });
  function press(el){
    if(!el||!state||busy)return;
    if(el.getAttribute('aria-disabled')==='true'){
      toast(el.dataset.task==='unavailable'?'此功能请在万用表原机面板上操作':!state.dmm.remote?'请先启用万用表远控':state.dmm.continuous?'请先停止连续测量':'当前状态不支持此操作');return;
    }
    const hard=el.dataset.hard;
    if(hard){
      if(hard==='HELP')return ask('万用表面板','FUNCTION 选择测量功能，MENU 或 Range 选择量程，TRIGGER 单次测量。HOME 查看测量主页，APPS 查看统计，EXIT 返回功能页。ENTER 切换到当前页的下一个可用操作。\n\n这是本机模拟面板。端子和电源仅显示状态，Digi V、Digi I、Ratio 请在原机上操作。\n\n「截图到电脑」直接读取万用表实际屏幕，无需启用远控。\n\n原机网页中点击 Virtual Front Panel，出厂用户名和密码均为 admin，改过密码请使用当前密码。','知道了','loginBox');
      if(hard==='TRIGGER')return $('single').click();
      if(hard==='ENTER'){
        const first=face.querySelector('#meterPage g[data-task][aria-disabled="false"]');
        if(first)first.focus();else go(2);
        return;
      }
      return go(({HOME:0,MENU:1,RANGE:1,APPS:3,EXIT:2,FUNCTION:2})[hard]??2);
    }
    const [task,key]=el.dataset.task.split('/');
    if(task==='page')go(Number(key));
    if(task==='func'&&key!==state.dmm.function)changeMode(key);
    if(task==='range'){
      if((key==='auto'&&state.dmm.auto)||(!state.dmm.auto&&Number(key)===state.dmm.range))return go(2);
      changeRange(key,key==='auto'?'自动':fmt(Number(key),state.dmm.unit));
    }
    if(task==='single'||task==='continuous')$(task).click();
  }
  face.addEventListener('click',e=>press(e.target.closest('[data-task],[data-hard]')));
  face.addEventListener('keydown',e=>{
    if(e.key==='Enter'||e.key===' '){e.preventDefault();if(!e.repeat)press(e.target.closest('[data-task],[data-hard]'))}
    if(e.key==='Escape')go(2);
  });

  function updateFace(){
    togglePresets();
    window.meterLiveRefresh?.();
    if (!state)return;
    const meter=view==='DMM', d=state.dmm,o=state.scope, current=meter?d:o;
    const valid=current.online&&!failed;
    meterScreen(d);
    if(view==='Scope')window.zdsUpdate?.(o,busy||failed||!valid);
    statusBadge('faceOnline',valid,meter?(valid?(d.remote?'远控中':'已识别'):'离线'):scopeLabel(state));
    text('faceIP',current.host);
    show('faceWeb',!!current.host);
    $('faceWeb').href=$(meter?'dmmLink':'scopeLink').href;
    $('captureMeter').disabled=saving||busy||failed||!d.online;
    $('savePC').disabled=saving||busy||(meter?$('captureMeter').disabled:$('capture').disabled);
    $('savePC').title=$(meter?'captureMeter':'capture').title+'（Ctrl+S）';
    for(const id of ['frontRange','frontSingle','frontContinuous'])show(id,!!d.remote);
    $('frontSingle').disabled=$('single').disabled;
    $('frontContinuous').disabled=$('continuous').disabled;
    $('frontRange').disabled=$('range').disabled;
    $('frontContinuous').lastElementChild.textContent=d.continuous?'停止测量':'连续测量';
    $('frontContinuous').firstElementChild.innerHTML=icon(d.continuous?'stop':'play');
    $('frontContinuous').classList.toggle('active',!!d.continuous);
    text('faceStatus',!valid?current.error||'连接不可用':meter&&!d.remote?'万用表 · 仅识别设备':meter?
         (modes[d.function]||'测量')+'  ·  '+(Number.isFinite(d.value)?fmt(d.value,d.unit,8):'—'):
         '时基  '+fmt(o.timebase,'s')+'/div  ·  '+fmt(o.sample_rate,'Sa/s'));
    text('faceExtra',!valid?'':meter&&!d.remote?'保留当前档位、量程和触发方式':meter?(d.status||'')+'  ·  '+(d.terminals==='rear'?'后面板':'前面板'):'滚轮调节旋钮，点击中心按下');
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
      if(device==='dmm'&&view==='Live'&&$('dmmScreen').dataset.frame)payload.frame=$('dmmScreen').dataset.frame;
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
  $('frontRange').onclick=()=>go(1);
  $('frontSingle').onclick=()=>$('single').click();
  $('frontContinuous').onclick=()=>$('continuous').click();
  $('frontMonitor').onclick=()=>{navigate('Live');$('channels').scrollIntoView({behavior:'smooth',block:'center'})};
  function toggleFull(el) {
    if(document.fullscreenElement)document.exitFullscreen().catch(()=>{});
    else el.requestFullscreen().catch(()=>toast('当前浏览器不支持面板全屏',true));
  }
  $('faceExpand').onclick=()=>toggleFull($('front'));
  $('frontZoom').onclick=()=>toggleFull(screenWrap);
  document.addEventListener('fullscreenchange',()=>{
    $('faceExpand').title=document.fullscreenElement?'退出全屏（Esc）':'面板全屏';
    (document.fullscreenElement||document.body).append($('toast'));
  });
  function navigate(tab) {
    view=tab;
    const physical=tab==='DMM'||tab==='Scope';
    show('front',physical);show('files',tab==='Files');show('live',tab==='Live');
    show('camera',tab==='Camera');show('profileTools',tab!=='Camera');
    show('faceScope',tab==='Scope');show('faceDMM',tab==='DMM');
    show('dmmActions',tab==='DMM');show('scopeActions',tab==='Scope');
    $('front').classList.toggle('scopeView',tab==='Scope');
    if(tab==='Scope')$('zdsDisplay').append(screenWrap);
    else if(screenWrap.parentElement!==scopeCard)scopeCard.insertBefore(screenWrap,scopeCard.querySelector('.scopeActions'));
    all('nav button').forEach(btn=>{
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

