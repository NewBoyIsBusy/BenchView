'use strict';
(() => {
  function initialize(){
    const frame=window.pywebview?.state;
    if(!frame?.desktopFrame||!$('windowButtons').hidden)return;
    const root=document.documentElement,head=document.querySelector('header .head');
    const maximize=$('windowMax');
    function reflectState(){
      const full=frame.maximized;
      root.classList.toggle('windowMaximized',full);
      maximize.title=full?'向下还原':'最大化';
      maximize.setAttribute('aria-label',maximize.title);
      maximize.querySelector('path').setAttribute('d',full?
        'M1.5 3.5h7v7h-7zM3.5 3.5v-2h7v7h-2':'M1.5 1.5h9v9h-9z');
    }
    // A distinct value is required for repeated commands on pywebview.state.
    function send(name){frame.windowCommand={name,when:Date.now()}}
    root.classList.add('desktopFrame');
    $('windowButtons').hidden=false;
    $('windowMin').onclick=()=>send('minimize');
    maximize.onclick=()=>send('toggle');
    // Keep the original click handler, including its single exit confirmation.
    $('exit').innerHTML='<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M1.5 1.5l9 9m-9 0 9-9"/></svg>';
    const blank=e=>e.button===0&&!e.target.closest('button,select,input,a,nav,#updatePanel');
    head.addEventListener('mousedown',e=>{
      if(blank(e)){e.preventDefault();send('move')}
    });
    head.addEventListener('dblclick',e=>{if(blank(e))send('toggle')});
    const edges=document.createElement('div');
    edges.id='windowEdges';
    for(const edge of ['n','s','e','w','nw','ne','sw','se']){
      const grip=document.createElement('div');
      grip.dataset.edge=edge;
      grip.style.cursor=edge+'-resize';
      grip.onmousedown=e=>{if(e.button===0){e.preventDefault();send(edge)}};
      edges.append(grip);
    }
    document.body.append(edges);
    frame.addEventListener('change',e=>{if(e.detail.key==='maximized')reflectState()});
    reflectState();
  }
  window.addEventListener('pywebviewready',initialize);
  initialize();
})();
