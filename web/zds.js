/* Physical ZDS panel. Only frontControl is allowed to talk to an instrument. */
(() => {
  'use strict';
  let face, data = {}, locked = true, resize, timeKnob, rows = [], dialTimer = 0;
  const $ = s => face.querySelector(s);
  const colors = ['#e5ba1b','#62ba45','#3764bb','#803d94'];
  const bases = Array.from({length:33},(_,i)=>Number([1,2,5][i%3]+'e'+(Math.floor(i/3)-9)));
  function transmit(type, value) {
    if(!locked && data.online && typeof window.frontControl==='function') window.frontControl(type,value);
  }
  function key(code){transmit('key',code)}
  function button(parent,label,task,title,style=''){
    const el = document.createElement('button');
    el.type='button';el.textContent=label;
    el.className='z-key '+style+(task?'':' z-passive');
    el.disabled=true;
    el.title = title+(task?'':'（仅装饰，请在仪器上操作）');
    el.setAttribute('aria-label',title);
    if(typeof task==='number') el.dataset.zcode=task;
    if(task)el.addEventListener('click',typeof task==='function'?task:()=>key(task));
    parent.append(el);
    return el;
  }
  function step(array, val, direction){
    const values = (array||[]).filter(v=>direction===1?v<val*(1-1e-7):v>val*(1+1e-7));
    return values.length?(direction===1?Math.max(...values):Math.min(...values)):null;
  }
  function dial(parent, caption, title, size, codes, turn) {
    const root=document.createElement('div');
    root.className='z-dial';
    root.style.setProperty('--size',size+'px');
    root.innerHTML='<div class="z-dialface"><div class="z-knob"></div></div><small></small>';
    const cap=root.lastElementChild, control=root.firstElementChild;
    cap.textContent=caption;parent.append(root);
    let angle=-38;
    const spin=dir=>{
      if(locked||root.querySelector('button').disabled)return;
      if(!dir && !codes[2])return;
      if(!dir) key(codes[2]);
      else if(turn){if(turn(dir)===false)return}
      else key(codes[dir===1?1:0]);
      angle+=dir*28;root.style.setProperty('--angle',angle+'deg');
    };
    for(const dir of (codes[2]?[-1,0,1]:[-1,1])){
      const btn=document.createElement('button');
      btn.disabled=true;btn.type='button';btn.className='z-turn';btn.dataset.dir=dir;
      btn.title=title+[' · 左转',' · 按下',' · 右转'][dir+1]+(codes[0]===47?'（滚轮平移，Shift + 滚轮缩放）':'（滚轮调节）');
      btn.setAttribute('aria-label',btn.title);
      btn.textContent=dir<0?'‹':dir>0?'›':'';
      btn.addEventListener('click',()=>spin(dir));
      btn.addEventListener('keydown',e=>{
        if(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)){
          e.preventDefault();spin(e.key==='ArrowLeft'||e.key==='ArrowDown'?-1:1)
        }
      });
      control.append(btn)
    }
    control.addEventListener('wheel',e=>{
      const delta=e.deltaY||(e.shiftKey?e.deltaX:0);
      if(!delta||e.ctrlKey||root.querySelector('button').disabled)return;
      e.preventDefault();
      const now=performance.now();if(now-dialTimer<200)return;
      dialTimer=now;
      if(codes[0]===47&&e.shiftKey){key(delta<0?50:49);return}
      spin(delta<0?1:-1);
    },{passive:false});
    return root;
  }
  function mount() {
    const host=document.getElementById('zdsFace');
    if (!host || host===face) return;
    resize?.disconnect();face=host;rows=[];
    const shell=$('.z-case');
    const fit=()=>{if(face.clientWidth>0)shell.style.transform='scale('+(face.getBoundingClientRect().width/1800)+')'};
    resize=new ResizeObserver(fit);resize.observe(face);fit();
    const add=(container,list)=>list.forEach(item=>button($(container),...item));
    const soft=$('.z-soft');
    button(soft,'Back',32,'返回上一级');
    for(let i=1;i<=6;i++)button(soft,'',17+i,'屏幕菜单 '+i,'z-menu');
    button(soft,'▲',16,'菜单向上');button(soft,'▼',17,'菜单向下');
    const pair=$('.z-pair');
    dial(pair,'Push to Select','多功能 A 微调',92,[33,34,35]);
    button(pair,'Select',39,'选择');
    dial(pair,'Push to Select','多功能 B 粗调',92,[36,37,38]);
    ['Persist','Cursor','Intensity'].forEach((label,i)=>{
      const wrap=document.createElement('div');$('.z-flags').append(wrap);
      button(wrap,'',40+i,['余辉','光标','亮度'][i]);wrap.append(label)
    });
    add('.z-quick .z-grid',[
      ['Clear',null,'清除'],['Trace',44,'轨迹'],['Filter',45,'滤波'],
      ['Print Screen',()=>document.getElementById('capture')?.click(),'截图保存到 PC','z-print']
    ]);
    add('.z-run .z-grid',[
      ['Auto Setup',null,'自动设置'],
      ['Run\nStop',()=>transmit('run',data.run==='Stop'?'Run':'Stop'),'运行或停止','z-start'],
      ['Default Setup',null,'默认设置'],['Single',()=>transmit('run','Single'),'单次触发','z-single']
    ]);
    add('.z-find',[
      ['Measure',51,'测量'],['Search',52,'搜索'],['Seg',53,'分段采集'],['Mark / Clr',null,'标记与清除'],
      ['Acquire',86,'采集菜单'],['⚲',55,'缩放'],['▣',56,'主时基与缩放窗口切换']
    ]);
    const zd=$('.z-horiz');
    timeKnob=dial(zd,'','水平时基',78,[0,0,82],dir=>{
      const next=step(bases,data.timebase,dir);if(next===null)return false;
      transmit('timebase',next)
    });
    dial(zd,'Push to Center/Left','水平位置',57,[83,84,85]);
    dial($('.z-move'),'Move','平移波形',151,[47,48,0]);
    add('.z-pan',[['◀◀',58,'上一帧'],['▶ ▪',57,'播放或停止回放'],['▶▶',59,'下一帧']]);
    add('.z-func .z-grid',[
      ['Math',144,'数学运算'],['Decode',145,'协议解码'],['FFT',146,'频谱分析'],['Ref',147,'参考波形'],
      ['Save / Recall',null,'保存或调取'],['Digital',149,'数字通道'],['Utility',null,'系统菜单'],['Analyze',151,'分析']
    ]);
    add('.z-trigkeys',[['Trigger',131,'触发菜单'],['Auto / Norm',132,'自动或普通触发'],['Force Trig',null,'强制触发']]);
    dial($('.z-trigkeys'),'Push for 50%','触发电平',60,[128,129,130]);
    const channel=id=>data.channels?.find(c=>c.id===id);
    colors.forEach((col,i)=>{
      const id=i+1;
      const strip=document.createElement('div');
      strip.className='z-track';strip.style.setProperty('--led',col);$('.z-tracks').append(strip);
      const v=dial(strip,'V   ↶     ↷   mV','CH'+id+' 垂直档位',75,[0,0,99+7*i],dir=>{
        const ch=channel(id);if(!ch?.enabled)return false;
        const scale=step(ch.scales,ch.scale,dir);if(scale===null)return false;
        transmit('scale',{id,scale})
      });
      const b=button(strip,String(id),()=>transmit('channel',{id,enabled:!channel(id)?.enabled}),'开关 CH'+id);
      dial(strip,'↕','CH'+id+' 垂直位置',57,[100+7*i,101+7*i,102+7*i]);
      rows.push({strip,v,b,id})
    });
  }
  window.zdsUpdate=(scopeData,controlsDisabled)=>{
    mount();if(!face)return;
    data=scopeData||{};locked=!!controlsDisabled||!data.online;
    face.classList.toggle('z-online',!!data.online);
    const screen=document.getElementById('screen');
    const picture=!!screen&&!screen.hidden&&screen.naturalWidth>0;
    face.querySelectorAll('button').forEach(el=>{
      const needsScreen=!!el.dataset.zcode||!!el.closest('.z-soft,.z-dial')||el.classList.contains('z-print');
      el.disabled=locked||el.classList.contains('z-passive')||(needsScreen&&!picture)
    });
    const run=$('.z-start');
    run.style.setProperty('--led',data.run==='Stop'?'#ff7d67':'#78dc6c');
    const confirmed=data.run==='Stop'||data.run==='Run'||data.run==='Single';
    run.disabled=locked||!confirmed;
    run.title=confirmed?'运行或停止':'等待示波器确认运行状态';
    run.classList.toggle('z-lit',!!data.online&&confirmed&&data.run!=='Single');
    const single=$('.z-single');
    single.style.setProperty('--led','#ffe570');single.classList.toggle('z-lit',data.run==='Single');
    for(const row of rows){
      const ch=data.channels?.find(c=>c.id===row.id);
      row.b.classList.toggle('z-lit',!!ch?.enabled);
      row.b.setAttribute('aria-pressed',String(!!ch?.enabled));
      row.b.disabled=locked||!ch;
      row.v.lastElementChild.textContent=ch?.unit==='A'?'A  ↶      ↷  mA':'V  ↶      ↷  mV';
      if(!ch?.enabled)row.strip.querySelectorAll('.z-turn').forEach(btn=>btn.disabled=true)
    }
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount);else mount();
})();
