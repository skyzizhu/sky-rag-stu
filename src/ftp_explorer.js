export default function ({parentElement, data: d, setTriggerValue}) {
  const root = parentElement.querySelector('.explorer');
  if (!root || !d) return;
  const snapshot=JSON.stringify([d.badges,d.favorites,d.recent]);
  if (root.current===d.token && root.lang===d.language && root.snapshot===snapshot && root.querySelector('.tools')) return;
  root.snapshot=snapshot;
  const previousPicks = root.current===d.token ? root.picks : null;
  root.current = d.token;
  root.lang = d.language;
  const L = d.labels;
  const fmt = (template, vars) => template.replace(/\{(\w+)\}/g, (_, key) => vars[key]);
  const listScroll = root.querySelector('.list')?.scrollTop || 0;
  const treeScroll = root.querySelector('.nodes')?.scrollTop || 0;
  const prev = root.view || {};
  const same = prev.path === d.path;
  const view = root.view = {
    path: d.path, sort: prev.sort || 'name', sign: prev.sign || 1,
    search: same ? prev.search : '', page: same ? prev.page || 0 : 0,
    collapsed: prev.collapsed || new Set(), wide: prev.wide,
    treeLimit: prev.treeLimit || {}, basket: d.ready && !prev.ready ? true : prev.basket !== false,
    ready:d.ready, kind:same?prev.kind||'':'', status:same?prev.status||'':'',
    pins:prev.pins, recents:prev.recents
  };
  const picked = root.picks = previousPicks || new Map(d.selected.map(item => [item.path, item.size]));
  const children = new Map(Object.entries(d.branches));
  const collator = new Intl.Collator(d.language, {numeric:true, sensitivity:'base'});
  const join = (base, name) => (base === '/' ? '' : base) + '/' + name;
  const parent = path => path.slice(0, path.lastIndexOf('/')) || '/';
  const contains = path => path === '/' || path === d.path || d.path.startsWith(path + '/');
  const paths = {
    star:'M12 2l3.1 6.5 7.1 1-5.1 5 .9 7.2-6-3.4-6 3.4.9-7.2-5.1-5 7.1-1Z',
    clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
    copy:'M9 8h11v13H9zM15 5V3H4v13h2',
    maximize:'M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6',
    minimize:'M10 4v6H4m10-6v6h6M4 14h6v6m10-6h-6v6',
    locate:'M19 12a7 7 0 1 1-14 0 7 7 0 1 1 14 0M12 2v5m0 10v5M2 12h5m10 0h5',
    info:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5m0-9v.2',
    left:'M15 5l-7 7 7 7', right:'M9 5l7 7-7 7', up:'M5 11l7-7 7 7M12 4v16',
    reload:'M20 10a8 8 0 1 0 0 5M20 4v6h-6', down:'M5 9l7 7 7-7',
    tree:'M3 4h18v16H3zM10 4v16M6 8h1m-1 4h1m-1 4h1',
    server:'M3 4h18v6H3zM3 14h18v6H3zM6 7h.1M6 17h.1',
    search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
    edit:'M4 16L17 3l4 4L8 20l-5 1zM14 6l4 4',
    x:'M6 6l12 12M18 6L6 18', go:'M3 12h17m-6-6 6 6-6 6',
    check:'M4 12l5 5L20 6', sort:'M7 19V5l-4 4m4-4 4 4m6-4v14l-4-4m4 4 4-4',
    file:'M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h6',
    download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5'
  };
  function icon(name) {
    const el = document.createElement('span');
    el.className = 'ico';
    el.setAttribute('aria-hidden','true');
    el.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="' + paths[name] + '"/></svg>';
    return el;
  }
  function node(tag, cls, text) {
    const el = document.createElement(tag);
    el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }
  function button(label, symbol, action, cls='icon-btn', disabled=false) {
    const el = node('button',cls);
    el.type='button';
    el.title=label;
    el.setAttribute('aria-label',label);
    if (symbol) el.append(icon(symbol));
    el.disabled=disabled;
    el.onclick=action;
    return el;
  }
  function folder() {
    const el = node('span','folder');
    el.setAttribute('aria-hidden','true');
    return el;
  }
  function fileIcon(row) {
    if (row.type === 'dir') return folder();
    const ext = row.name.split('.').pop().toLowerCase();
    const type = /^(docx?|rtf)$/.test(ext) ? 'W' : /^(xlsx?|csv)$/.test(ext) ? 'X' :
      /^pptx?$/.test(ext) ? 'P' : ext === 'pdf' ? 'PDF' : ext === 'md' ? 'M' : '';
    return type ? node('span','document ext-'+type,type) : icon('file');
  }
  function size(n) {
    if (n == null) return '—';
    if (n < 1024) return n + ' B';
    const u = Math.min(3, Math.floor(Math.log(n)/Math.log(1024)));
    return +(n / Math.pow(1024,u)).toFixed(1)+' '+['B','KB','MB','GB'][u];
  }
  function date(s) {
    if (!/^\d{14}/.test(s || '')) return '—';
    const dt = new Date(Date.UTC(+s.slice(0,4), +s.slice(4,6)-1, +s.slice(6,8), +s.slice(8,10), +s.slice(10,12)));
    const pad = n => String(n).padStart(2,'0');
    return dt.getFullYear()+'-'+pad(dt.getMonth()+1)+'-'+pad(dt.getDate())+' '+pad(dt.getHours())+':'+pad(dt.getMinutes());
  }
  root.innerHTML = '<div class="tools"><div class="arrows"></div><nav></nav><label class="filter"></label></div>'+
    '<div class="notice" role="status" hidden></div><div class="copy-box" hidden></div><div class="body"><aside><div class="quick-links"></div><div class="tree-title"></div><div class="nodes"></div></aside>'+
    '<section><div class="filters"></div><div class="head grid"></div><div class="list"></div><div class="pager"></div></section></div>'+
    '<footer><div class="summary"></div><div class="actions"></div></footer><div class="basket-list" hidden></div><div class="busy" hidden role="status"></div>';
  const $ = sel => root.querySelector(sel);
  $('nav').setAttribute('aria-label', L.current);
  $('.tree-title').textContent=L.tree;
  const tell = message => { $('.notice').hidden=!message; $('.notice').textContent=message || ''; };
  tell(d.error);
  let busy=false;
  function send(action, path, step=0) {
    if (busy) return;
    busy=true;
    if (root.clientWidth <= 670) view.wide=undefined;
    $('.busy').hidden=false;
    $('.busy').textContent=action==='open'?L.opening:action==='change'?L.changing:action==='fetch'?L.checking_files:L.saving;
    if(action==='fetch'){
      if(root.matches(':fullscreen'))document.exitFullscreen().catch(()=>{});
      root.classList.remove('large');
    }
    setTriggerValue('action', {action,token:d.token,path,step,selected:[...picked.keys()]});
  }
  const go = (path,step=0) => send('open',path,step);
  const menu=button(L.menu,'tree',()=>{
    view.wide=!isTree();
    root.classList.toggle('no-tree', !view.wide);
    root.classList.toggle('show-tree',view.wide);
  });
  const isTree=()=>getComputedStyle($('aside')).display!=='none';
  root.classList.toggle('no-tree',view.wide===false);
  root.classList.toggle('show-tree',view.wide===true);
  $('.arrows').append(menu,button(L.back,'left',()=>go('',-1),'icon-btn',!d.back),
    button(L.forward,'right',()=>go('',1),'icon-btn',!d.forward),
    button(L.up,'up',()=>go(parent(d.path)),'icon-btn',d.path==='/'),
    button(L.refresh,'reload',()=>go(d.path)));
  const favorites=d.favorites||[], recent=d.recent||[];
  function favorite() {
    const pinned=favorites.includes(d.path);
    const b=button(pinned?L.unpin:L.pin,'star',()=>send(pinned?'unpin':'pin',d.path),'icon-btn star',!d.loaded);
    b.setAttribute('aria-pressed',String(pinned));
    return b;
  }
  function shortcuts(paths,caption,symbol,group,empty) {
    const block=node('details','quick');
    block.open=prev[group] ?? (group==='pins');
    block.ontoggle=()=>{view[group]=block.open;};
    const title=node('summary','quick-title');
    title.append(icon(symbol),node('span','ellipsis',caption),node('span','quick-count',paths.length),icon('down'));
    const items=node('div','quick-list');
    if(!paths.length)items.append(node('div','hint',empty));
    for(const path of paths){
      const row=node('div','shortcut'+(path===d.path?' here':''));
      const link=button(path,null,()=>go(path),'tree-name');
      const name=path==='/'?d.alias:path.split('/').pop();
      link.append(folder(),node('span','ellipsis',paths.some(p=>p!==path && p.split('/').pop()===name)?path:name));
      row.append(link);
      if(group==='pins') row.append(button(L.unpin+' '+path,'x',()=>send('unpin',path),'icon-btn'));
      items.append(row);
    }
    block.append(title,items);
    $('.quick-links').append(block);
  }
  shortcuts(favorites,L.favorites,'star','pins',L.noPins);
  shortcuts(recent,L.recent,'clock','recents',L.noRecent);
  function copyPath(path){
    const b=button(L.copy+' '+path,'copy',async()=>{
      try {
        await navigator.clipboard.writeText(path);
        b.replaceChildren(icon('check')); b.title=L.copied;
        setTimeout(()=>{b.replaceChildren(icon('copy'));b.title=L.copy+' '+path;},1500);
      } catch {
        const box=$('.copy-box'), field=node('input','address');
        field.readOnly=true;field.value=path;field.setAttribute('aria-label',L.manual);
        box.hidden=false;
        box.replaceChildren(node('span','',L.manual),field,button(L.cancel,'x',()=>{box.hidden=true;}));
        field.select();
      }
    },'icon-btn copy');
    return b;
  }
  const zoom=button(L.expandView,'maximize',async()=>{
    if(root.matches(':fullscreen')) await document.exitFullscreen();
    else if(root.classList.contains('large'))root.classList.remove('large');
    else {
      try {await root.requestFullscreen();}
      catch {root.classList.add('large');}
    }
    zoomState();
  });
  function zoomState(){
    const large=root.matches(':fullscreen')||root.classList.contains('large');
    zoom.title=large?L.shrinkView:L.expandView;
    zoom.setAttribute('aria-label',zoom.title);
    zoom.replaceChildren(icon(large?'minimize':'maximize'));
  }
  root.onfullscreenchange=zoomState;
  zoomState();
  function dropdown(label,options,key){
    const select=node('select','choice '+key);
    select.setAttribute('aria-label',label);
    for(const [value,text] of options)select.add(new Option(text,value));
    select.value=view[key];
    select.onchange=()=>{view[key]=select.value;view.page=0;renderList();};
    return select;
  }
  const extGroup=name=>{
    const ext=name.split('.').pop().toLowerCase();
    return /^(docx?|rtf)$/.test(ext)?'word':/^(xlsx?|csv)$/.test(ext)?'excel':
      /^pptx?$/.test(ext)?'ppt':/^(pdf|md|txt)$/.test(ext)?ext:'other';
  };
  const states={indexed:L.indexed,verified:L.verified,changed:L.changed,missing:L.missing,
    legacy:L.legacy,running:L.running,unknown:L.offline};
  const status=r=>r.allowed && r.type==='file'?(d.badges?.[r.name]||'unknown'):'';
  const types=dropdown(L.allTypes,[['',L.allTypes],['word','Word'],['excel','Excel / CSV'],['ppt','PowerPoint'],
    ['pdf','PDF'],['md','Markdown'],['txt','TXT'],['other',L.otherTypes]],'kind');
  const badges=dropdown(L.allStates,[['',L.allStates],...Object.entries(states)],'status');
  badges.title=L.hint;
  const reset=button(L.reset,'x',()=>{resetFilters();renderList();});
  const info=node('span','hint status-help',L.hint);info.title=L.hint;
  const toggleInfo=button(L.hint,'info',()=>{info.hidden=!info.hidden;},'icon-btn info');
  info.hidden=true;
  $('.filters').append(types,badges,toggleInfo,reset,zoom);
  $('.filters').after(info);
  function resetFilters(){
    search.value=view.search=types.value=view.kind=badges.value=view.status='';
    view.page=0;
  }
  function locate(path){
    const target=parent(path);
    if(target!==d.path){view.locate=path;go(target);return;}
    resetFilters();
    renderList();
    reveal(path);
  }
  function reveal(path){
    const index=visible.findIndex(r=>full(r)===path);
    if(index<0){tell(L.pathMissing);return;}
    view.page=Math.floor(index/perPage);
    renderList();
    const b=$('.list').querySelectorAll('.filename')[index%perPage];
    b.focus({preventScroll:true});
    b.scrollIntoView({block:'nearest'});
  }
  function breadcrumbs() {
    const nav=$('nav');
    const trail=node('div','trail');
    const crumb=(name,path,sym)=>{
      const b=button(name,sym,()=>go(path),'crumb');
      b.append(node('span','',name)); b.title=path;
      if(path===d.path) b.setAttribute('aria-current','page');
      trail.append(b);
    };
    crumb(d.alias,'/','server');
    let path='/';
    for (const part of d.path.split('/').filter(Boolean)) {
      path=join(path,part);
      trail.append(icon('right')); crumb(part,path);
    }
    const edit=()=>{
      const field=node('input','address');
      field.value=d.path; field.placeholder=L.sample; field.setAttribute('aria-label',L.path);
      const submit=()=>go(field.value.trim() || '/');
      field.onkeydown=e=>{ if(e.key==='Enter' && !e.isComposing) submit(); if(e.key==='Escape') breadcrumbs(); };
      nav.replaceChildren(field,button(L.go,'go',submit),button(L.cancel,'x',breadcrumbs));
      field.select();
    };
    nav.replaceChildren(trail,favorite(),copyPath(d.path),button(L.edit,'edit',edit));
    trail.onclick=e=>{if(e.target===trail)edit();};
    requestAnimationFrame(()=>{trail.scrollLeft=trail.scrollWidth;});
  }
  breadcrumbs();
  const search=node('input','query'); search.type='search';
  search.placeholder=L.search; search.setAttribute('aria-label', search.placeholder);
  search.value=view.search||'';
  search.oninput=()=>{view.search=search.value; view.page=0; renderList();};
  $('.filter').append(icon('search'), search);
  function drawTree() {
    const nodes=$('.nodes');
    const scroll=nodes.scrollTop;
    nodes.replaceChildren();
    function branch(path, name, depth) {
      const items=children.get(path);
      const expanded=!!items && !view.collapsed.has(path);
      const line=node('div','tree-item'+(d.path===path?' current':''));
      line.style.paddingLeft= (depth*15+4)+'px';
      const toggle=button(expanded?L.collapse+' '+name:L.expand+' '+name,expanded?'down':'right',()=>{
        if(!items) {go(path);return;}
        if(expanded) view.collapsed.add(path); else view.collapsed.delete(path);
        drawTree();
      },'twisty');
      if(items && !items.length) toggle.style.visibility='hidden';
      const b=button(name,null,()=>{view.collapsed.delete(path); go(path);},'tree-name');
      b.append(depth?folder():icon('server'),node('span','ellipsis',name)); b.title=path;
      line.append(toggle,b); nodes.append(line);
      if (!expanded) return;
      const sorted=items.slice().sort(collator.compare);
      const limit=view.treeLimit[path]||120;
      for (let i=0; i<sorted.length; i++) {
        const child=join(path,sorted[i]);
        if(i<limit || contains(child)) branch(child,sorted[i],depth+1);
      }
      if(sorted.length>limit){
        const more=button(L.more,null,()=>{view.treeLimit[path]=limit+120;drawTree();},'more');
        more.textContent=L.more+'…'; nodes.append(more);
      }
    }
    branch('/',d.alias,0);
    nodes.scrollTop=scroll;
  }
  if(!same) for (const path of view.collapsed) if (contains(path)) view.collapsed.delete(path);
  drawTree();
  const total=()=>[...picked.values()].reduce((n,v)=>n+(v||0),0);
  const canPick=r=>r.type==='file' && r.allowed && (r.size==null || r.size<=d.maxBytes);
  const full=r=>join(d.path,r.name);
  const limits = fmt(L.limit,{n:d.maxFiles,size:size(d.maxBytes)});
  function selectionChanged() {
    if(d.ready && (picked.size!==d.selected.length || d.selected.some(item=>!picked.has(item.path)))) {
      send('change',d.path);
    }
  }
  function choose(rows, include) {
    let capped=false;
    tell('');
    for (const row of rows) {
      const path=full(row);
      if(!include) picked.delete(path);
      else if(canPick(row) && !picked.has(path)){
        if(picked.size>=d.maxFiles || total()+(row.size||0)>d.maxBytes) {capped=true;continue;}
        picked.set(path,row.size);
      }
    }
    if(capped) tell(limits+' '+L.capped);
    selectionChanged();
    updateSelected();
  }
  const perPage=100;
  let pageRows=[], visible=[], controls=[], master, last=-1;
  function checkBox(label, checked) {
    const c=node('input','tick'); c.type='checkbox'; c.checked=checked;
    c.setAttribute('aria-label',label); return c;
  }
  function drawBasket() {
    const basket=$('.basket-list');
    basket.hidden=!view.basket || !picked.size;
    basket.replaceChildren();
    if(basket.hidden)return;
    basket.append(node('div','hint',d.ready?L.downloaded:L.review));
    for(const [path,bytes] of picked){
      const row=node('div','row basket');
      const link=button(L.locate+' '+path,null,()=>locate(path),'path-link');
      link.append(node('span','path-text',path));
      row.append(fileIcon({name:path}),link,node('span','meta',size(bytes)),
        button(L.locate+' '+path,'locate',()=>locate(path)),copyPath(path),
        button(L.remove+' '+path,'x',()=>{
          picked.delete(path);selectionChanged();updateSelected();
        }));
      basket.append(row);
    }
  }
  function updateSelected() {
    controls.forEach(({box,line,row})=>{
      box.checked=picked.has(full(row));
      line.classList.toggle('selected',box.checked);
    });
    const eligible=pageRows.filter(canPick);
    const n=eligible.filter(r=>picked.has(full(r))).length;
    if(master){
      master.checked=n>0 && n===eligible.length;
      master.indeterminate=n>0 && n<eligible.length;
      master.disabled=!eligible.length;
    }
    const count=picked.size;
    const summary=$('.summary');
    summary.replaceChildren();
    if(count){
      const selected=button(view.basket?L.hideList:L.view,view.basket?'down':'up',()=>{
        view.basket=!view.basket;updateSelected();
      },'picked');
      selected.append(node('span','',fmt(L.selected,{n:count})));
      const bytes=[...picked.values()].includes(null)?L.unknown:size(total());
      summary.append(selected,node('span','total',bytes));
    }else summary.textContent=limits;
    const clear=button(L.clear_all,null,()=>{
      picked.clear();selectionChanged();tell('');updateSelected();
    },'clear',!count); clear.textContent=L.clear;
    const action=d.ready ? node('span','downloaded',L.downloaded) :
      button(L.download,'download',()=>send('fetch',d.path),'primary',!count);
    if(d.ready) action.prepend(icon('check'));
    else action.append(node('span','',L.download));
    $('.actions').replaceChildren(clear,action);
    drawBasket();
  }
  function renderList() {
    const head=$('.head'), list=$('.list'), pager=$('.pager');
    head.replaceChildren(); list.replaceChildren(); pager.replaceChildren();
    list.scrollTop=0; controls=[];pageRows=[];master=null;last=-1;
    const q=search.value.trim().toLowerCase();
    reset.hidden=!q&&!view.kind&&!view.status;
    visible=d.entries.filter(r=>(!q||r.name.toLowerCase().includes(q)) &&
      (r.type==='dir'||((!view.kind||extGroup(r.name)===view.kind)&&(!view.status||status(r)===view.status))));
    visible.sort((a,b)=>{
      if(a.type!==b.type) return a.type==='dir'?-1:1;
      const x=a[view.sort],y=b[view.sort];
      const val=view.sort==='size'?(x||0)-(y||0):collator.compare(x||'',y||'');
      return (val||collator.compare(a.name,b.name))*view.sign;
    });
    const pages=Math.max(1,Math.ceil(visible.length/perPage));
    view.page=Math.min(view.page,pages-1);
    pageRows=visible.slice(view.page*perPage,(view.page+1)*perPage);
    master=checkBox(L.all,false);
    master.onchange=()=>choose(pageRows.filter(canPick),master.checked);
    head.append(master);
    for(const [key,label] of [['name',L.name],['modified',L.modified],['size',L.size]]){
      const b=button(fmt(L.sort,{field:label}),null,()=>{
        view.sign=view.sort===key?-view.sign:(key==='name'?1:-1);
        view.sort=key;view.page=0;renderList();
      },'heading '+key);
      b.append(node('span','',label));
      if(view.sort===key)b.append(icon(view.sign===1?'up':'down'));
      head.append(b);
    }
    const stateHeading=node('span','status-label',L.state);
    stateHeading.title=L.hint;
    head.append(stateHeading,node('span','spacer'));
    pageRows.forEach((r,i)=>{
      const dir=r.type==='dir', usable=dir||canPick(r);
      const line=node('div','row grid'+(!usable?' muted':''));
      const path=full(r);
      const label=button(r.name,null,e=>{
        if(dir)go(path); else toggle(e);
      },'filename',!usable);
      label.append(fileIcon(r),node('span','ellipsis',r.name)); label.title=path;
      function toggle(e) {
        const add=!picked.has(path);
        if(e.shiftKey && last>=0)choose(pageRows.slice(Math.min(last,i),Math.max(last,i)+1).filter(canPick),add);
        else choose([r],add);
        last=i;
      }
      if(!dir && usable){
        const box=checkBox(L.choose+' '+r.name,picked.has(path));
        box.onclick=toggle;
        controls.push({box,line,row:r});line.append(box);
      }else line.append(node('span','spacer'));
      if(!usable) {
        const note=r.allowed?L.oversize:L.unsupported;
        label.append(node('span','tag',note));label.title=path+' · '+note;
      }
      line.append(label,node('span','meta modified',date(r.modified)),node('span','meta size',dir?'—':size(r.size)));
      const code=status(r);
      const badge=node('span','badge '+code,states[code]||'');
      if(code)badge.title=states[code]+' · '+L.hint;
      line.append(badge,copyPath(path));
      if(usable)line.onclick=e=>{if(!e.target.closest('button,input')){if(dir)go(path);else toggle(e);}};
      list.append(line);
    });
    if(!pageRows.length){
      const empty=node('div','empty');
      empty.append(!reset.hidden?icon('search'):folder(),node('span','',!reset.hidden?L.no_match:d.loaded?L.empty:d.error?L.unavailable:L.connecting));
      if(!d.loaded && d.error){
        const retry=button(L.retry,'reload',()=>go(d.path),'more');retry.append(node('span','',L.retry));empty.append(retry);
      }
      list.append(empty);
    }
    const folders=visible.filter(r=>r.type==='dir').length;
    const files=visible.length-folders;
    const count=visible.filter(canPick).length;
    const stats=(q?L.matches+' ':'')+fmt(L.counts,{folders,files})+(count!==files?fmt(L.eligible,{n:count}):'');
    const summary=node('span','count',stats);
    summary.title=stats;
    pager.append(summary);
    if(pages>1) pager.append(button(L.prev,'left',()=>{view.page--;renderList();},'icon-btn',!view.page),
      node('span','', (view.page+1)+' / '+pages),button(L.next,'right',()=>{view.page++;renderList();},'icon-btn',view.page+1>=pages));
    updateSelected();
  }
  renderList();
  const active=$('.current');
  if (same) {
    $('.list').scrollTop=listScroll;
    $('.nodes').scrollTop=treeScroll;
  }
  if(!same && active && active.offsetTop+active.offsetHeight > $('.nodes').clientHeight)
    $('.nodes').scrollTop=Math.max(0,active.offsetTop-125);
  if(prev.locate && parent(prev.locate)===d.path) {
    resetFilters();renderList();reveal(prev.locate);
  }
  if(!d.loaded && !d.error) {
    // Streamlit renders inactive tabs too. Connect only once the picker becomes visible.
    const observer=new IntersectionObserver(entries=>{
      if(entries.some(e=>e.isIntersecting) && root.current===d.token){
        observer.disconnect();go(d.restore||'/');
      }
    });
    observer.observe(root);
    return ()=>{
      observer.disconnect();
      if (!busy && root.current===d.token) root.current=null;
    };
  }
}
