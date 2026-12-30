'use strict';
const $ = id => document.getElementById(id);
const all = s => Array.from(document.querySelectorAll(s));
const paths = {
  edit:'M4 16L16 4l4 4L8 20H4zM13 7l4 4M13 20h7',
  theme:'M12 3a9 9 0 1 0 0 18h1a2 2 0 0 0 1-3.75c-1-.7-.6-2.4.8-2.4H18a3 3 0 0 0 3-3A9 9 0 0 0 12 3z M6.7 11h.4m2.2-4h.4m4.6 0h.4m2.2 4h.4',
  tick:'M4 12l5 5L20 6',
  scopeOutline:'M2 5h20v14H2z M16 5v14 M4 12h3l2-4 2 8 2-4h1 M19 8v.1M19 12v.1M19 16v.1',
  meterOutline:'M2 5h20v14H2z M5 8h10v5H5z M5 16h1m3 0h1m3 0h1M18.5 9v.1M18.5 14v.1',
  phone:'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2M10 5h4M11 19h2',
  qr:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h3v3h4M21 14v.1M14 19v2h3M21 21v-.1',
  video:'M3 5h12v14H3z M15 10l6-4v12l-6-4z',
  trash:'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7',
  save:'M4 3h13l4 4v14H3V3h1M7 3v6h10V3M7 21v-8h10v8',
  monitor:'M3 4h18v13H3z M8 21h8m-4-4v4M6 11h2l2-4 3 7 2-4h3',
  folder:'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18',
  wifi:'M2 8a16 16 0 0 1 20 0M5 12a11 11 0 0 1 14 0M8.5 15.5a6 6 0 0 1 7 0M12 19h.01',
  settings:'M10 3l.5-1h3L15 5l2 .8 2.6-.5L22 9l-2 2v2l2 2-2.4 3.7-2.6-.5-2 .8-1.5 3h-3L9 19l-2-.8-2.6.5L2 15l2-2v-2L2 9l2.4-3.7 2.6.5L9 5z M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
  power:'M12 2v10M6 5a9 9 0 1 0 12 0',
  disk:'M4 6a8 3 0 0 0 16 0 8 3 0 0 0-16 0v12a8 3 0 0 0 16 0V6 M4 12a8 3 0 0 0 16 0',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  record:'M21 12A9 9 0 1 1 3 12a9 9 0 1 1 18 0 M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  wave:'M1 12h5l3-9 5 18 4-12 2 3h3',
  meter:'M3 18a10 10 0 1 1 18 0H3z M12 14l4-6M6 11l1 1m5-6v1m6 4-1 1M13 14a1 1 0 1 1-2 0 1 1 0 0 1 2 0',
  external:'M14 3h7v7M21 3 11 13 M10 5H4v15h15v-6',
  camera:'M3 7h4l2-3h6l2 3h4v13H3z M16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
  expand:'M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5',
  play:'M6 3l14 9-14 9z',stop:'M5 5h14v14H5z',
  single:'M3 16h5V7h7v9h6M3 12h1m16 0h1',
  sliders:'M3 6h6m4 0h8M3 12h10m4 0h4M3 18h3m4 0h11M9 4h4v4H9zM13 10h4v4h-4zM6 16h4v4H6z',
  help:'M22 12A10 10 0 1 1 2 12a10 10 0 0 1 20 0M9 9a3 3 0 1 1 4 3q-1 0-1 2M12 17h.01',
  close:'M6 6l12 12M6 18 18 6',refresh:'M21 4v6h-6M3 20v-6h6M21 10a9 9 0 0 0-17-2M3 14a9 9 0 0 0 17 2'
};
function icon(name) { return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[name]+'"/></svg>' }
all('[data-i]').forEach(i=>i.innerHTML=icon(i.dataset.i));
const modes={'VOLT:DC':'直流电压','VOLT:AC':'交流电压','CURR:DC':'直流电流','CURR:AC':'交流电流','RES':'二线电阻','FRES':'四线电阻','FREQ':'频率','CAP':'电容','PER':'周期','TEMP':'温度','CONT':'通断','DIOD':'二极管'};
const chColors=['#ffce61','#91e950','#68ceff','#ec86e9'];
const timebases=Array.from({length:33},(_,i)=>Number([1,2,5][i%3]+'e'+(Math.floor(i/3)-9)));
let state, busy=false, ended=false, failed=false, lastFrame=0, gettingFrame=false, historyData=[], period=60, trendMode='', toastId=0, uiTime=0;
const text = (id,s)=>{if($(id).textContent!==s) $(id).textContent=s};
const show = (id,flag)=>$(id).hidden=!flag;
function stamp(t,full=false) {
  if (!t) return '—';
  const d=new Date(t*1000), z=x=>String(x).padStart(2,'0');
  return (full?d.getFullYear()+'-'+z(d.getMonth()+1)+'-'+z(d.getDate())+' ':'')+
          z(d.getHours())+':'+z(d.getMinutes())+':'+z(d.getSeconds());
}
function eng(v,unit,precision=5,fill=false) {
  if (!Number.isFinite(v)) return ['—',''];
  if(['°C','°F','K'].includes(unit))return [String(Number(v.toPrecision(precision))),unit];
  const idx=v===0?4:Math.min(7,Math.max(0,Math.floor(Math.log10(Math.abs(v))/3)+4));
  const x=v/Math.pow(1000,idx-4);
  const digits=x.toPrecision(precision);
  return [fill?digits:String(Number(digits)),['p','n','µ','m','','k','M','G'][idx]+unit];
}
const fmt=(v,unit,p=5)=>eng(v,unit,p).join(' ').trim();
function humanSize(n) {return n<1024?n+' B':(n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB')}
function options(id,choices,val) {
  const el=$(id);
  if(document.activeElement===el && !busy) return;
  const key=JSON.stringify(choices);
  if(key!==el.dataset.k){
    el.replaceChildren(...choices.map(([n,l])=>new Option(l,n)));
    el.dataset.k=key;
  }
  el.value=String(val);
}
function toast(msg,bad=false,undo=null) {
  clearTimeout(toastId);text('toastText',msg);$('toast').classList.toggle('bad',bad);
  $('toastUndo').onclick=undo;
  show('toastUndo',!!undo);show('toast',true);
  toastId=setTimeout(()=>show('toast',false),undo?12000:bad?6200:3000);
}
function ask(title,msg,label='确认',box='',danger=false) {
  return new Promise(resolve=>{
    text('dialogTitle',title);text('message',msg);text('confirm',label);
    ['settingsBox','recordBox','loginBox','presetBox'].forEach(id=>show(id,id===box));
    $('confirm').className=danger?'danger':'primary';
    show('cancel',box!=='loginBox');
    const d=$('dialog');
    d.returnValue='';
    d.onclose=()=>resolve(d.returnValue==='ok');
    $('confirm').onclick=()=>d.close('ok');
    $('cancel').onclick=$('closeDialog').onclick=()=>d.close('cancel');
    d.showModal();
  });
}
async function api(path,body) {
  const timeout=path.startsWith('media/')?300000:path.startsWith('presets/')?90000:path==='screenshot/pair'?30000:path==='screenshot/prepare'?19000:body?12500:4500;
  const res=await fetch('/api/'+path,{cache:'no-store',signal:AbortSignal.timeout(timeout),
    ...(body?{method:'POST',headers:{'Content-Type':'application/json','X-BenchView':'1'},body:JSON.stringify(body)}:{})});
  const data=await res.json();
  if (!res.ok) throw new Error(data.error||'操作失败');
  return data;
}
async function action(fn){
  if (busy||ended||failed) return;
  busy=true;
  try{ if(state) render(state); await fn() }
  catch(e){toast(e.message||'操作失败',true)}
  finally{busy=false;if(state)render(state)}
}
function post(path,body){return api(path,body).then(s=>{if(s.now)update(s);return s})}
const send=(device,action,value)=>post('control',{device,action,value,host:state[device].host});
function download(path) {
  const a=document.createElement('a');
  a.href='/api/'+path;
  a.download='';document.body.append(a);a.click();a.remove();
}
function statusBadge(id,ok,name){
  $(id).className='badge '+(ok?'online':'error');text(id,name)
}
function scopeLabel(s){
  if(failed)return '离线';
  if(!s.scope.online)return s.screen?'控制重连中':'离线';
  return ({Run:'运行中',Stop:'已停止',Single:'单次',Unknown:'状态待确认'})[s.scope.run]||'在线';
}
function renderScreen(s){
  const ok=s.screen && s.now-s.screen<3 && !failed;
  $('capture').disabled=!ok;
  if (!ok){
    lastFrame=0; show('screen',false);show('noScreen',true);
    text('scopeScreenMessage',failed?'本机服务已断开':s.scope.online?'等待示波器画面…':s.scope.host?s.scope.error||'正在连接示波器…':'请先设置示波器 IP 地址');
    return;
  }
  if (gettingFrame||lastFrame===s.screen) return;
  gettingFrame=true;
  const frame=new Image();
  frame.onload=()=>{
    gettingFrame=false;
    if(!state?.screen||failed||state.scope.host!==s.scope.host||state.now-s.screen>=3) return;
    frame.id='screen';frame.alt='示波器实时画面';
    $('screen').replaceWith(frame);show('noScreen',false);
    lastFrame=s.screen;
    window.frontRefresh?.();
  };
  frame.onerror=()=>{gettingFrame=false};
  frame.src='/api/screen?t='+s.screen;
}
function renderChannels(o){
  for(let i=1;i<=4;i++){
    const ch=o.channels?.find(c=>c.id===i);
    const enabled=!!ch?.enabled;
    const row=$('ch'+i),cb=$('chOn'+i),sc=$('scale'+i);
    row.classList.toggle('off',!enabled);
    cb.disabled=!ch||busy||failed;
    cb.checked=enabled;
    sc.disabled=!enabled||busy||failed;
    if(ch){
      const list=ch.scales.map(x=>[x,fmt(x,ch.unit)+'/div']);
      if(!ch.scales.includes(ch.scale)) list.unshift([ch.scale,fmt(ch.scale,ch.unit)+'/div']);
      options('scale'+i,list,ch.scale);
    }else options('scale'+i,[[0,'—']],0);
    ['min','max','avg','vpp'].forEach(key=>text(key+i,enabled?fmt(ch[key],ch.unit,6):'—'));
  }
}
function renderDmm(d) {
  const online=d.online&&!failed, isOn=online&&d.remote, valid=isOn&&Number.isFinite(d.value);
  statusBadge('dmmStatus',online,isOn?'远控中':online?'已识别':'离线');
  $('dmmStatus').title=d.error||d.host;
  for(const id of ['frontRemote','meterRemote']){
    const el=$(id);
    text(id,d.remote?'断开远控':'启用远控');
    el.classList.toggle('accent',!d.remote);
    el.disabled=busy||failed||!d.host||!!d.continuous||state.record.active;
    el.title=state.record.active||d.continuous?'请先停止记录和电脑连续采集':d.remote?'停止电脑查询，保留仪器现有设置':'接管万用表，查询当前设置和缓存';
  }
  const pair=valid?eng(d.value,d.unit,7,true):['—',''];
  text('digits',pair[0]);text('unit',pair[1]);
  text('measureMode',isOn?(modes[d.function]||'其他功能'):online?'保留仪表原状':'等待连接');
  text('fresh',!online?'离线':!isOn?'未启用远控':d.continuous&&valid?'连续采样':d.status);
  $('fresh').classList.toggle('cache',!isOn||!d.live);
  text('readTime',!online?d.error||'已断开':!isOn?'启用远控后可读取万用表数据':d.sample_time&&valid?'仪器时间 '+stamp(d.sample_time,true):'尚无有效读数');
  text('terminal',d.terminals?d.terminals==='rear'?'后面板':'前面板':'');
  const mf=Object.entries(modes);
  if(!modes[d.function])mf.unshift(['','—']);
  options('mode',mf,modes[d.function]?d.function:'');
  const ranges=(d.ranges||[]).map(x=>[x,fmt(x,d.unit)]);
  if(ranges.length && d.range!=null && !d.ranges.includes(d.range)) ranges.unshift([d.range,fmt(d.range,d.unit)]);
  ranges.unshift(['auto',d.ranges?.length?'自动'+(d.auto?' · '+fmt(d.range,d.unit):''):'—']);
  options('range',ranges,d.auto||!d.ranges?.length?'auto':d.range);
  const disabled=busy||!isOn||!modes[d.function];
  $('mode').disabled=disabled||d.continuous;
  $('range').disabled=disabled||!d.ranges?.length||d.continuous;
  $('single').disabled=disabled||d.continuous;
  $('continuous').disabled=disabled;
  $('continuous').classList.toggle('active',!!d.continuous);
  $('continuous').lastElementChild.textContent=d.continuous?'停止测量':'连续测量';
  $('continuous').firstElementChild.innerHTML=icon(d.continuous?'stop':'play');
}
function renderRecord(r) {
  const v=state.video||{};
  const active=r.active, sec=Math.max(0,Math.floor(state.now-r.started));
  const z=x=>String(x).padStart(2,'0');
  const duration=[Math.floor(sec/3600),Math.floor(sec%3600/60),sec%60].map(z).join(':');
  document.querySelector('.dock').classList.toggle('recording',active);
  text('recState',active?'记录中 · '+duration:'数据记录');
  text('recInfo',r.rows||active?(active?'':'已保存 ')+r.rows+' 行':'尚未开始');
  show('recordDot',active||v.active);
  const elapsed=Math.max(0,Math.floor(state.now-v.started));
  const timer=[Math.floor(elapsed/3600),Math.floor(elapsed%3600/60),elapsed%60].map(z).join(':');
  const button=$('videoToggle');
  button.disabled=busy||failed||(!v.active&&!state.screen&&!state.dmm.remote);
  button.classList.toggle('danger',!!v.active);
  button.lastElementChild.textContent=v.active?'停止录像 '+timer:'开始录像';
  button.title=v.active?v.name:'录制示波器、万用表或双机画面';
  button.firstElementChild.innerHTML=icon(v.active?'stop':'video');

  $('record').className=active?'danger':'primary';
  $('record').lastElementChild.textContent=active?'停止记录':'开始记录';
  $('record').firstElementChild.innerHTML=icon(active?'stop':'record');
  $('interval').disabled=active||busy||failed;
  $('syncVideo').disabled=active||busy||failed||!!v.active;
  if(active)$('syncVideo').checked=!!(v.linked&&v.active);
  if(active)$('interval').value=r.interval;
  $('record').disabled=busy||failed||(!active&&!state.scope.online&&!state.dmm.remote);
  $('exportNow').disabled=failed||(!state.scope.online&&!state.dmm.online);
  const msg=[state.dmm.measurement_notice,r.error,v.error].filter(Boolean).join(' · ');
  show('warning',!!msg);text('warning',msg);
}
function render(s){
  updateSchedule(s.auto_update);
  if(!$('themeDialog').open&&s.theme&&document.documentElement.dataset.theme!==s.theme)
    document.documentElement.dataset.theme=s.theme;
  const o=s.scope,d=s.dmm, online=o.online&&!failed, n=failed?0:Number(d.online)+Number(o.online);
  $('net').lastElementChild.textContent=n+' / 2 在线';
  $('net').classList.toggle('ok',n===2);
  if(o.host)$('scopeLink').href='http://'+o.host+'/lan-ch/device_simulate.html';
  else $('scopeLink').removeAttribute('href');
  if(d.host)$('dmmLink').href=$('openDMM').href='http://'+d.host+'/';
  else for(const id of ['dmmLink','openDMM'])$(id).removeAttribute('href');
  show('openDMM',!!d.host);
  statusBadge('scopeStatus',online,scopeLabel(s));
  $('scopeStatus').title=o.error||o.host;
  all('[data-run]').forEach(b=>{
    b.disabled=!online||busy;b.classList.toggle('on',b.dataset.run===o.run);
  });
  const ts=timebases.map(n=>[n,fmt(n,'s')+'/div']);
  if(online&&!timebases.includes(o.timebase)) ts.push([o.timebase,fmt(o.timebase,'s')+'/div']);
  options('base',online?ts:[['','—']],online?o.timebase:'');
  $('base').disabled=!online||busy;
  text('sampleRate',online?'采样率 '+fmt(o.sample_rate,'Sa/s'):'等待示波器连接');
  for(const [id,device,label] of [['footScope',o,'示波器'],['footDmm',d,'万用表']]){
    const ok=!failed&&device.online;
    text(id,label+'  '+(device.host||'未配置'));
    $(id).classList.toggle('connected',ok);
    $(id).title=ok?'已连接':device.error||'未连接';
  }
  for(const id of ['noScreen','meterScreenEmpty']){
    const device=id==='noScreen'?o:d;
    const button=$(id).querySelector('[data-connect]');
    button.hidden=failed||!!device.online;
    button.disabled=busy;
  }
  text('clock',stamp(s.now,true));
  renderRecord(s.record);renderDmm(d);renderChannels(o);
  renderScreen(s);draw();window.frontRefresh?.();window.cameraRefresh?.(s.camera);
}
function update(s){
  if(!s.now||s.now<uiTime||ended)return;
  uiTime=s.now;
  const key=[s.dmm.host,s.dmm.function,s.dmm.unit].join('/');
  if(key!==trendMode){historyData=[];trendMode=key}
  const last=historyData.at(-1)?.[0]||0;
  historyData=historyData.concat(s.trend.filter(p=>p[0]>last)).filter(p=>p[0]>=s.now-300);
  state=s;failed=false;show('serviceNotice',false);
  render(state);
}
async function poll(){
  if(ended)return;
  try{
    const s=await api('state?since='+(historyData.at(-1)?.[0]||0));
    update(s);
  }catch(e){
    if(!ended){failed=true;show('serviceNotice',true);if(state)render(state)}
  }
  if(!ended)setTimeout(poll,document.hidden?1800:!$('camera').hidden&&state?.camera?.frame?200:315);
}

function draw(){
  if(!state||$('live').hidden)return;
  const cv=$('trend'), w=cv.clientWidth,h=cv.clientHeight, ratio=window.devicePixelRatio||1;
  if(w<50||h<30)return;
  cv.width=w*ratio;cv.height=h*ratio;
  const g=cv.getContext('2d');g.scale(ratio,ratio);
  const start=state.now-period, points=historyData.filter(p=>p[0]>=start);
  const vals=points.map(p=>p[1]), u=state.dmm.unit;
  let lo=Math.min(...vals),hi=Math.max(...vals);
  text('low',points.length?fmt(lo,u):'—');
  text('high',points.length?fmt(hi,u):'—');
  text('mean',points.length?fmt(vals.reduce((a,b)=>a+b,0)/vals.length,u):'—');
  show('noPoints',!points.length);
  const pad=Math.max((hi-lo)*.13,Math.abs(hi)*.000003,1e-12);
  lo-=pad;hi+=pad;
  const left=points.length?79:1,top=10,bottom=h-20,right=w-5;
  const x=t=>left+(t-start)/period*(right-left);
  const y=v=>bottom-(v-lo)/(hi-lo)*(bottom-top);
  const palette=getComputedStyle(cv);
  g.font='11px Consolas,monospace';g.fillStyle=palette.getPropertyValue('--dim');g.lineWidth=1;
  for(let i=0;i<=4;i++){
    const px=left+(right-left)*i/4,py=top+(bottom-top)*i/4;
    g.strokeStyle=palette.getPropertyValue('--line');g.beginPath();g.moveTo(left,py+.5);g.lineTo(right,py+.5);
    g.moveTo(px+.5,top);g.lineTo(px+.5,bottom);g.stroke();
    if(points.length&&i%2===0){
      g.textAlign='right';g.fillText(fmt(hi-(hi-lo)*i/4,u,5),left-8,py+3,left-9);
    }
    if(i%2===0){
      g.textAlign=i===0?'left':i===4?'right':'center';
      g.fillText(i===4?'0 s':'−'+period*(4-i)/4+' s',px,h-3);
    }
  }
  if(!points.length) return;
  g.strokeStyle=palette.getPropertyValue('--signal');g.lineWidth=1.65;g.lineJoin='round';
  g.beginPath();let prev=-Infinity;
  for(const [t,v] of points) {
    if(t-prev>2)g.moveTo(x(t),y(v));else g.lineTo(x(t),y(v));
    prev=t;
  }
  g.stroke();g.fillStyle=g.strokeStyle;
  points.forEach(([t,v],i)=>{
    if(i===points.length-1||!i||t-points[i-1][0]>2){
      g.beginPath();g.arc(x(t),y(v),i===points.length-1?3.2:2,0,2*Math.PI);g.fill();
    }
  });
}
new ResizeObserver(draw).observe($('trend'));
all('[data-seconds]').forEach(el=>el.onclick=()=>{
  period=Number(el.dataset.seconds);all('[data-seconds]').forEach(b=>b.classList.toggle('on',el===b));draw()
});
for(let i=1;i<=4;i++){
  const row=document.createElement('tr');row.id='ch'+i;
  row.style.setProperty('--ch',chColors[i-1]);
  row.innerHTML='<td><label><input type="checkbox" id="chOn'+i+'" disabled>CH'+i+'</label></td>'+
    '<td><select id="scale'+i+'" aria-label="CH'+i+' 垂直档位" disabled></select></td>'+
    ['min','max','avg','vpp'].map(k=>'<td id="'+k+i+'">—</td>').join('');
  $('channels').append(row);
  $('chOn'+i).onchange=e=>{
    const enabled=e.target.checked;
    action(async()=>{await send('scope','channel',{id:i,enabled});toast('CH'+i+(enabled?' 已开启':' 已关闭'))})
  };
  $('scale'+i).onchange=e=>{
    const scale=Number(e.target.value);
    action(async()=>{await send('scope','scale',{id:i,scale});toast('CH'+i+' 档位已更新')});
  };
}
$('base').onchange=e=>{
  const v=Number(e.target.value);
  action(async()=>{await send('scope','timebase',v);toast('水平时基已更新')})
};
all('[data-run]').forEach(btn=>btn.onclick=()=>action(async()=>{
  await send('scope','run',btn.dataset.run);toast('已发送示波器'+btn.textContent+'指令');
}));
$('exportNow').onclick=()=>download('snapshot');
$('expand').onclick=async()=>{
  try{if(document.fullscreenElement)await document.exitFullscreen();else await $('scopeCard').requestFullscreen()}
  catch{toast('请使用浏览器全屏模式',true)}
};
document.addEventListener('fullscreenchange',()=>{$('expand').title=document.fullscreenElement?'退出全屏（Esc）':'放大波形'});
function changeMode(mode){
  action(async()=>{
    const hint=mode==='TEMP'?'请先在仪器上配置温度传感器。':['CONT','DIOD','RES','FRES','CAP'].includes(mode)?'请先断开被测电路供电并确认已放电。':'';
    if(await ask('切换万用表测量功能','将切换到「'+modes[mode]+'」。'+hint+'请确认表笔端子、接线和被测电路适合新功能。切换后需重新采样。','确认切换','',true)){
      await send('dmm','function',mode);toast('测量功能已更新')
    }
  })
};
$('mode').onchange=e=>changeMode(e.target.value);
function changeRange(val,label){
  action(async()=>{
    if(await ask('更改万用表量程','量程将切换到「'+label+'」。请确认新量程适合当前输入。','应用量程')){
      await send('dmm',val==='auto'?'auto':'range',val==='auto'?true:Number(val));toast('量程已更新');
    }
  })
};
$('range').onchange=e=>changeRange(e.target.value,e.target.selectedOptions[0].textContent);
function sampleText(){
  const d=state.dmm;
  return '当前为'+(d.terminals==='rear'?'后':'前')+'面板端子，'+modes[d.function]+'。请确认表笔和接线匹配。新读数将写入仪器缓冲区，缓冲区满时停止主动测量。';
}
$('single').onclick=()=>action(async()=>{
  if(await ask('单次测量',sampleText(),'测量一次')){
    await send('dmm','single',null);toast(state.dmm.value!=null?'已取得单次读数':state.dmm.status);
  }
});
$('continuous').onclick=()=>action(async()=>{
  const enable=!state.dmm.continuous;
  if(enable&&!await ask('开启连续测量',sampleText()+'\n连续测量约每秒采样 3 次，实际速率取决于仪器响应。','开启测量'))return;
  await send('dmm','continuous',enable);
  toast(enable?'连续测量已开启':'连续测量已停止');
});
$('login').onclick=()=>ask('登录万用表网页','测量远控通过 TSP 通信，无需网页登录。查看原屏或截图时，上位机会使用出厂账号读取万用表屏幕，无需启用远控。\n\n手动登录时，请打开万用表网页，在左侧选择 Virtual Front Panel。出厂用户名和密码均为 admin，修改过密码请使用当前密码。','知道了','loginBox');
function toggleRemote(){
  action(async()=>{
    const d=state.dmm, enabled=!d.remote;
    if(enabled&&!await ask('启用万用表远控','将通过 TCP 5025 读取当前档位和缓存。切换到远控可能中断面板连续测量或正在运行的触发任务。\n\n若要保留原机状态，请取消。启用后不会自动切档或发起测量。','启用远控'))return;
    const result=await post('dmm/remote',{host:d.host,enabled});
    if(enabled&&!result.dmm.remote)throw new Error('万用表远控未启用，请检查连接');
    toast(enabled?'已启用远控，当前仅查询状态和缓存':'已停止远程查询。需要恢复 CONT 时，请在实机面板选择连续测量');
  });
}
$('meterRemote').onclick=$('frontRemote').onclick=toggleRemote;
function displayVersion(info){
  text('appVersion','BenchView v'+info.version);
  $('releaseLink').href=info.url;
  show('releaseLink',true);
  text('versionTitle','BenchView v'+info.version);
  $('versionLink').href=info.url;
  show('versionLink',true);
}
let scheduleEnabled,updateTimer,checking=false,latest='';
function showVersionPanel(open){
  show('updatePanel',open);
  $('brandButton').setAttribute('aria-expanded',String(open));
}
function updateBadge(){
  const label=latest?'有新版本 '+latest+'，点击查看':'关于 BenchView';
  $('brandButton').title=label;
  $('brandButton').setAttribute('aria-label',latest?'BenchView，'+label:label);
  show('updateDot',!!latest);
  text('versionSummary',latest?'发现新版本 '+latest+'。可按需下载，当前版本仍可继续使用。':
    '可在右上角的设置中检查更新。');
}
$('brandButton').onclick=()=>{
  const open=$('updatePanel').hidden;
  showVersionPanel(open);
  if(open)api('version').then(displayVersion).catch(()=>{});
};
document.addEventListener('click',e=>{
  if(!e.target.closest('.brandArea'))showVersionPanel(false);
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!$('updatePanel').hidden){showVersionPanel(false);$('brandButton').focus()}
});
function updateSchedule(enabled){
  if(enabled===scheduleEnabled)return;
  scheduleEnabled=enabled;
  clearTimeout(updateTimer);
  if(enabled)updateTimer=setTimeout(()=>checkRelease(false),2000);
  else latest='';
  updateBadge();
}
async function checkRelease(manual){
  if(ended||checking||(!manual&&!scheduleEnabled))return;
  checking=true;
  clearTimeout(updateTimer);
  const button=$('checkUpdate'),result=$('updateResult');
  button.disabled=true;
  if(manual){
    show('updateResult',true);result.dataset.status='';
    result.textContent='正在检查 GitHub 正式版本…';
  }
  let retry=false;
  try{
    const info=await api('update/check',{});
    if(ended||(!manual&&!scheduleEnabled))return;
    displayVersion(info);
    retry=info.status==='error';
    if(!retry){
      latest=info.status==='available'?info.latest:'';
      updateBadge();
    }
    if(manual||!retry){
      result.dataset.status=info.status;result.textContent=info.message;
      show('updateResult',manual||!!latest);
    }
  }catch{
    retry=true;
    if(manual){result.dataset.status='error';result.textContent='检查更新失败，请稍后重试。'}
  }finally{
    button.disabled=false;checking=false;
    if(scheduleEnabled&&!ended)updateTimer=setTimeout(()=>checkRelease(false),(retry?1:6)*3600000);
  }
}
$('checkUpdate').onclick=()=>checkRelease(true);
{
  const picker=$('themeDialog'),root=document.documentElement;
  let initial,saving=false;
  function preview(name){
    root.dataset.theme=name;
    for(const opt of all('[data-palette]'))opt.setAttribute('aria-pressed',String(opt.dataset.palette===name));
    text('themeName',picker.querySelector('[aria-pressed=true]').textContent.trim());
    draw();
  }
  $('themeButton').onclick=()=>{
    initial=root.dataset.theme;
    show('themeError',false);preview(initial);picker.showModal();
    picker.querySelector('[aria-pressed=true]').focus();
  };
  for(const opt of all('[data-palette]'))opt.onclick=()=>preview(opt.dataset.palette);
  picker.oncancel=e=>{if(saving)e.preventDefault();else preview(state?.theme||initial)};
  $('themeCancel').onclick=$('themeClose').onclick=()=>{
    preview(state?.theme||initial);
    picker.close();
  };
  $('themeSave').onclick=async()=>{
    saving=true;
    for(const btn of picker.querySelectorAll('button'))btn.disabled=true;
    try{
      await post('display/theme',{theme:root.dataset.theme});
      picker.close();
    }catch(e){text('themeError',e.message);show('themeError',true)}
    finally{
      saving=false;
      for(const btn of picker.querySelectorAll('button'))btn.disabled=false;
    }
  };
}
for(const button of all('[data-connect]'))button.onclick=()=>$('settings').click();
$('openData').onclick=$('openDataRail').onclick=async()=>{
  try{await api('data/open',{})}catch(e){toast(e.message,true)}
};
$('settings').onclick=()=>action(async()=>{
  // Opening settings reads only the installed version from the local service.
  api('version').then(displayVersion).catch(()=>text('appVersion','版本暂不可用'));
  const s=state.scope,d=state.dmm;
  text('themeName',document.querySelector('[data-palette="'+document.documentElement.dataset.theme+'"]').textContent.trim());
  $('scopeIP').value=s.host;$('dmmIP').value=d.host;
  $('autoDmm').checked=state.auto_dmm;
  $('autoUpdate').checked=state.auto_update;
  text('scopeDetail',s.online?'已连接'+(s.firmware?' · 固件 '+s.firmware:'')+' · SCPI 5025':s.error);
  text('meterDetail',!d.online?d.error:d.remote?'远控中'+(d.firmware?' · 固件 '+d.firmware:'')+' · '+(d.language||'TCP')+' 5025'+
    (d.buffer_capacity!=null?'\n缓冲区 '+d.buffer_count+' / '+d.buffer_capacity:''):
    '仅识别设备'+(d.firmware?' · 固件 '+d.firmware:'')+'\n未启用远控，保留万用表当前设置。');
  if(await ask('设置','填写仪器的局域网地址，未使用的仪器可留空。','保存设置','settingsBox')){
    const scope=$('scopeIP').value.trim(), dmm=$('dmmIP').value.trim();
    const auto_dmm=$('autoDmm').checked;
    if($('autoUpdate').checked!==state.auto_update)
      await post('update/preference',{enabled:$('autoUpdate').checked});
    if(s.host===scope&&d.host===dmm&&auto_dmm===state.auto_dmm)return;
    await post('devices',{scope,dmm,auto_dmm});
    if(d.host!==dmm)historyData=[];
    if(s.host!==scope)lastFrame=0;
    toast('已保存连接设置');
  }
});
$('record').onclick=()=>action(async()=>{
  if(state.record.active){
    await post('record/stop',{});
    toast('记录已保存'+(state.dmm.continuous?'，万用表仍在连续测量':'')+(state.video.active?'，独立录像仍在进行':''));
  }else{
    const interval=Number($('interval').value),withVideo=$('syncVideo').checked&&!state.video.active;
    const d=state.dmm;
    let startDmm=false;
    if(!d.remote&&!await ask('仅记录示波器','当前未启用万用表远控，记录中的万用表读数将留空。若需同时记录，请先启用万用表远控。','仅记录示波器'))return;
    if(d.remote&&d.online&&!d.continuous&&modes[d.function]){
      $('withDMM').checked=false;
      if(!await ask('开始记录','每 '+interval+' 秒保存一行 CSV'+(withVideo?'，同步保存 MP4':'')+'。\n'+sampleText(),'开始记录','recordBox'))return;
      startDmm=$('withDMM').checked;
    }
    const details={interval,start_dmm:startDmm,host:d.host,mode:d.function};
    if(withVideo)await promptVideo(details);
    else{
      await post('record/start',details);
      toast('正在保存到本机 records 文件夹');
    }
  }
  if(!$('files').hidden)await listFiles();
});
async function listFiles(){
  listVideos();
  const list=$('fileList');
  try{
    const items=await api('files');
    list.replaceChildren();
    if(!items.length){
      list.innerHTML='<div class="empty"><i>'+icon('folder')+'</i><strong>暂无记录</strong>点击上方「开始记录」，数据会自动保存在本机。</div>';
    }
    for(const item of items){
      const row=document.createElement('div');row.className='fileRow';
      row.innerHTML='<i>'+icon('disk')+'</i><div><strong></strong><div class="sub"></div></div><div class="grow"></div>';
      const t=item.name.match(/^measurements_(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)(\d\d)/);
      row.querySelector('strong').textContent=t?t[1]+'-'+t[2]+'-'+t[3]+'  '+t[4]+':'+t[5]+':'+t[6]:item.name;
      row.querySelector('.sub').textContent='CSV · '+humanSize(item.bytes)+' · 更新于 '+stamp(item.modified)+(item.frames?' · 含波形截图':'')+(state.record.active&&state.record.name===item.name?' · 记录中':'');
      for(const type of (item.frames?['csv','zip']:['csv'])){
        const a=document.createElement('a');a.className='btn';a.download='';
        a.href='/api/'+type+'?name='+encodeURIComponent(item.name);
        a.innerHTML='<i>'+icon('download')+'</i>'+(type==='csv'?'导出 CSV':'打包 ZIP');
        row.append(a);
      }
      list.append(row);
    }
  }catch(e){toast(e.message,true)}
}
$('refresh').onclick=listFiles;
$('exit').onclick=()=>action(async()=>{
  if(!await ask('退出 BenchView','将结束本机服务，停止上位机发起的测量、记录和录像，已保存的数据会保留。示波器的运行状态不变。','退出','',true))return;
  await api('exit',{});
  ended=true;
  document.body.innerHTML='<main class="shell"><section class="empty"><img src="/icon.svg" width="42" alt=""><strong>BenchView 已退出</strong>可以关闭此窗口。再次使用时请双击启动程序。</section></main>';
});
window.addEventListener('beforeunload',e=>{
  if(!ended&&(state?.record.active||state?.video?.active||state?.dmm.continuous)){e.preventDefault();e.returnValue=true}
});
all('main button, main select, main input').forEach(x=>{
  if(['mode','range','base','continuous','single','record','exportNow','capture'].includes(x.id)||x.dataset.run)x.disabled=true;
});
poll();

