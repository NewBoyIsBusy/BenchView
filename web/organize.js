'use strict';

// Keep the selection keyed by original file identity, never by a moving row index.
const mediaLibrary=(()=>{
  const dialog=$('manageDialog'),input=$('renameFile'),confirm=$('manageConfirm');
  const categories={photos:'照片','phone-videos':'手机录像',videos:'仪器录像'};
  const views={};
  function button(label,click,cls=''){
    const b=document.createElement('button');
    b.type='button';b.className=cls;b.textContent=label;b.onclick=click;
    return b;
  }
  function identity(item){return {id:item.identity||item.id,name:item.name}}
  async function refresh(kind,focus){
    if(kind==='videos')await listVideos();
    else await window.cameraMediaChanged(kind,focus);
  }
  async function undo(kind,items){
    show('toast',false);
    try{
      const result=await api('media/restore',{kind,items});
      await refresh(kind);
      toast('已恢复 '+result.items.length+' 个文件'+(result.errors.length?'，'+result.errors.length+' 个未恢复':''),!!result.errors.length);
    }catch(e){toast(e.message,true)}
  }
  async function manage(kind,operation,selection){
    if(!selection.length||dialog.open)return;
    const rename=operation==='rename',items=selection.map(identity),first=items[0].name;
    const label=categories[kind],amount=items.length;
    if(document.fullscreenElement)await document.exitFullscreen();
    text('manageTitle',rename?'重命名'+label:'确认删除 '+amount+' 个文件？');
    $('manageIcon').innerHTML=icon(rename?'edit':'trash');
    $('manageNames').replaceChildren(...items.map(item=>{
      const li=document.createElement('li');li.textContent=item.name;return li;
    }));
    input.disabled=!rename;
    input.value=first.slice(0,first.lastIndexOf('.'));
    text('renameExt',first.slice(first.lastIndexOf('.')));
    show('renameBox',rename);show('manageError',false);
    text('manageHint',rename?'保留原文件格式，同名文件不会被覆盖。':
      '以上'+label+'将移入「已删除」，可撤销。'+(kind==='videos'?'':'手机原件保留。'));
    confirm.className=rename?'primary':'danger';
    text('manageConfirm',rename?'保存名称':'确认删除');
    let sending=false;
    function lock(value){
      sending=value;input.disabled=value||!rename;
      for(const b of dialog.querySelectorAll('button'))b.disabled=value;
    }
    dialog.oncancel=e=>{if(sending)e.preventDefault()};
    $('manageCancel').onclick=$('manageClose').onclick=()=>dialog.close();
    $('manageForm').onsubmit=async e=>{
      e.preventDefault();
      if(sending)return;
      lock(true);
      let result;
      try{
        result=await api('media/'+operation,{kind,items,...(rename?{name:input.value.trim()}:{confirmed:true})});
      }catch(error){
        text('manageError',error.message);show('manageError',true);return;
      }finally{lock(false)}
      dialog.close();
      views[kind].reset();
      await refresh(kind,rename?result.items[0].id:'');
      if(rename){toast('已重命名为 '+result.items[0].name);return}
      const skipped=result.errors.length;
      const msg='已将 '+result.items.length+' 个文件移到「已删除」'+
        (skipped?'，'+skipped+' 个未删除。'+result.errors[0].error:'');
      toast(msg,!!skipped,()=>undo(kind,result.items));
    };
    dialog.showModal();
    if(rename){input.focus();input.select()}else $('manageCancel').focus();
  }
  function init(kind){
    const bar=$('organize-'+kind),selection=new Map(),nodes=new Map();
    let multi=false,available=[],page=0,size=0,turn;
    const count=document.createElement('span'),space=document.createElement('div');
    space.className='grow';
    const toggle=button('多选',()=>{multi=!multi;selection.clear();paint()},'selectMode');
    const pick=button('全选本页',()=>{
      const clear=available.every(x=>selection.has(identity(x).id));
      for(const x of available){const row=identity(x);if(clear)selection.delete(row.id);else selection.set(row.id,row)}
      paint();
    },'selectPage');
    const drop=button('批量删除',()=>manage(kind,'trash',Array.from(selection.values())),'danger batchTrash');
    const prev=button('上一页',()=>turn(page-12),'prevPage');
    const next=button('下一页',()=>turn(page+12),'nextPage');
    const index=document.createElement('span');
    bar.append(toggle,pick,drop,count,space,prev,index,next);
    function paint(){
      bar.hidden=!size&&!selection.size;
      bar.parentElement.classList.toggle('selectingMedia',multi);
      toggle.textContent=multi?'取消多选':'多选';
      toggle.setAttribute('aria-pressed',String(multi));
      pick.hidden=drop.hidden=count.hidden=!multi;
      count.textContent='已选 '+selection.size+' 项';
      drop.disabled=!selection.size;
      pick.disabled=!available.length;
      pick.textContent=available.length&&available.every(item=>selection.has(identity(item).id))?'取消全选':turn?'全选本页':'全选';
      prev.hidden=next.hidden=index.hidden=!turn||size<=12;
      prev.disabled=page===0;next.disabled=page+12>=size;
      index.textContent=(1+Math.floor(page/12))+' / '+Math.ceil(size/12);
      for(const [id,node] of nodes){
        node.classList.toggle('multiItem',multi);
        node.classList.toggle('chosenItem',multi&&selection.has(id));
        if(multi)node.setAttribute('aria-checked',String(selection.has(id)));
        else node.removeAttribute('aria-checked');
      }
      if(kind==='photos')$('photoActions').hidden=multi;
    }
    return {
      reset(){multi=false;selection.clear();paint()},
      render(rows,total=rows.length,offset=0,changePage=null){
        available=rows.filter(row=>!row.active);size=total;page=offset;turn=changePage;
        nodes.clear();paint();
      },
      attach(node,item,open){
        const row=identity(item);
        nodes.set(row.id,node);
        node.classList.add('selectableMedia');
        node.onclick=e=>{
          if(!multi){open();return}
          e.preventDefault();
          if(selection.has(row.id))selection.delete(row.id);
          else selection.set(row.id,row);
          paint();
        };
        node.classList.toggle('multiItem',multi);
        node.classList.toggle('chosenItem',multi&&selection.has(row.id));
      },
      actions(item,container=document.createElement('div')){
        container.className='itemTools';
        const edit=button('重命名',()=>manage(kind,'rename',[item]),'renameItem');
        const remove=button('删除',()=>manage(kind,'trash',[item]),'trashItem');
        edit.disabled=remove.disabled=!!item.active;
        edit.title='重命名 '+item.name;remove.title='删除 '+item.name;
        if(kind!=='photos'){
          for(const [b,glyph] of [[edit,'edit'],[remove,'trash']]){
            b.setAttribute('aria-label',b.title);b.innerHTML=icon(glyph);
          }
        }
        container.replaceChildren(edit,remove);
        return container;
      }
    };
  }
  for(const kind of Object.keys(categories))views[kind]=init(kind);
  return views;
})();
