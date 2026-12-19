'use strict';
(() => {
  const $=id=>document.getElementById(id);
  const state={schema:null,parameters:null,base:null,design:null,revision:null,changed:false,result:null,offset:0,total:0,query:'',searchSequence:0,resource:null,busy:false,group:'额定参数',fieldViews:[],groups:[],invalidField:null,view:null,designItems:[],designSequence:0,designOffset:0,designTotal:0,designServerFiltered:false,series:[]};
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num=(v,d=3)=>Number.isFinite(v)?v.toLocaleString('zh-CN',{maximumFractionDigits:d}):'—';
  function notice(text,error=false){$('notice').textContent=text;$('notice').classList.toggle('error',error);$('notice').hidden=!text;}
  async function api(path,body,method){const response=await fetch('/api/v1/tx'+path,{method:method||(body?'POST':'GET'),headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});const data=await response.json();if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail||data));return data;}
  function busy(value){
    state.busy=value;seriesPicker.disable(value||!state.parameters);
    for(const id of ['calculate','save-design','save-copy','export-input'])$(id).disabled=value||!state.parameters;
    for(const id of ['import-input','empty-import'])$(id).disabled=value||!state.schema;
    $('load-example').disabled=value||!state.resource?.available;
    $('tx-mean-turns').disabled=value;
    $('history-open').disabled=value;
    $('save-design').disabled=value||!state.parameters||(!!state.design&&!DesignVersions.editable(state.saved));
    for(const el of $('parameters').querySelectorAll('input'))el.disabled=value;
    if(!value&&state.invalidField){state.invalidField.focus();state.invalidField=null;}
  }
  let calibrationDirectory;
  async function navigate(view,force=false){
    if(!['workbench','catalog','designs','calibration'].includes(view))view='workbench';
    if(!force&&state.view===view)return;
    state.view=view;
    for(const node of document.querySelectorAll('.tx-page'))node.hidden=node.id!=='tx-view-'+view;
    for(const link of document.querySelectorAll('[data-view]')){if(link.dataset.view===view)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');}
    if((location.hash||view!=='workbench')&&location.hash!=='#'+view)history.pushState(null,'','#'+view);
    if(view==='calibration'){
      calibrationDirectory ??= window.CalibrationDirectory.mount($('tx-calibration-directory'),'tx');
      await calibrationDirectory.refresh();
    }
    if(view==='catalog')await search();
    if(view==='designs')await loadDesigns();
  }
  function go(view){navigate(view).catch(e=>notice(e.message,true));}
  async function task(fn){if(state.busy)return;busy(true);try{await fn();}catch(e){notice(e.message,true);}finally{busy(false);}}
  function changed(){state.changed=true;slotPicker?.update();if(state.result)$('result-status').textContent='参数已修改 · 当前显示上次计算快照，请重新计算。';}
  function discard(){return !state.changed||confirm('当前参数尚未保存为设计版本，确定载入其他方案吗？');}
  function fieldLabel(field){
    const coil=/^(NDXP|YDXP)\((\d+)\)$/.exec(field.key);
    return coil?`第 ${coil[2]} 组${coil[1]==='NDXP'?'匝数':'节距'}`:field.label||field.key;
  }
  // TX 低谐波绕组匝数选择表中的理论比，按外圈到内圈排列。
  // 两组时外圈为半权重的整距线圈，比例为 (sin 60° / 2) : sin 30°。
  const sineRatios={
    1:[1],
    2:[Math.sqrt(3)/2,1],
    3:[1.27,1.88,1],
    4:[1.67,2.73,1.93,1],
    5:[2.08,3.57,2.83,1.95,1],
    6:[2.49,4.41,3.70,2.88,1.97,1],
  };
  function updateTurnGuide(){
    const mean=$('tx-mean-turns'),note=$('tx-turn-note');
    const value=key=>$('parameters').elements.namedItem(key)?.valueAsNumber;
    const slots=value('Q1'),poles=value('P'),q=slots/(3*poles);
    const ratios=sineRatios[q];
    const validMean=mean.valueAsNumber>0&&mean.valueAsNumber<=10000;
    const invalid=mean.validity.badInput||(mean.value!==''&&!validMean);
    mean.setAttribute('aria-invalid',String(invalid));
    let suggestions=[];
    if(invalid)note.textContent='平均匝数须大于 0 且不超过 10000';
    else if(!Number.isInteger(slots)||slots<1||slots>360||!Number.isInteger(poles)||poles<2||poles>20||poles%2)
      note.textContent='请核对定子槽数 Q1 和极数 P';
    else if(!ratios)note.textContent='正弦建议仅适用于 Q1 ÷ (3P) 为 1–6 的整数';
    else {
      const pitches=ratios.map((_,i)=>3*q-2*i);
      const standard=Array.from({length:6},(_,i)=>value(`YDXP(${i+1})`)).every((pitch,i)=>pitch===(pitches[i]??0));
      note.textContent=standard?`${q} 组 · 实际匝数手填`:`${q} 组 · 按标准节距 ${pitches.join('/')} 参考`;
      if(validMean){
        const sum=ratios.reduce((a,b)=>a+b,0);
        suggestions=ratios.map(r=>mean.valueAsNumber*q*r/sum);
        if(suggestions.some(n=>n>10000)){
          suggestions=[];note.textContent='建议匝数超过 10000，请调低平均匝数';
        }
      }
    }
    for(let i=0;i<6;i++){
      const hint=$('tx-turn-hint-'+(i+1));
      const turns=suggestions[i];
      // Round once, compensating for floating-point error at half-tenths.
      if(hint)hint.textContent=turns===undefined?'—':(Math.round(turns*10*(1+2*Number.EPSILON))/10).toFixed(1);
    }
  }
  $('tx-mean-turns').addEventListener('input',updateTurnGuide);
  function input(field,index){
    const label=document.createElement('label');label.className='parameter-field';label.dataset.key=field.key;
    if(field.type==='text')label.classList.add('wide');
    label.title=[fieldLabel(field),field.key,field.unit].filter(Boolean).join(' · ');
    const title=document.createElement('span');title.className='field-caption';
    const compactLabels={E4:'效率参考',E6:'功率因数参考',TMN:'最大转矩参考',TQN:'启动转矩参考',ISN:'启动电流参考',GGP:'冲片材料',D4:'转子内径',M1:'定子绕组类型',M2:'转子槽型',Y:'统一节距',Z1:'平均槽导体数',N6:'第一线规根数',N7:'第二线规根数',D6:'第一线规直径',D7:'第二线规直径'};
    const text=document.createElement('strong');text.textContent=compactLabels[field.key]||fieldLabel(field);
    const small=document.createElement('small');small.textContent=[text.textContent===field.key?'':field.key,field.unit==='V（线电压）'?'V（线）':field.unit].filter(Boolean).join(' ');
    title.append(text,small);
    const el=document.createElement('input');el.id='tx-parameter-'+index;label.htmlFor=el.id;el.name=field.key;
    el.type=field.type==='number'?'number':'text';el.setAttribute('aria-label',fieldLabel(field));
    if(el.type==='number')el.step=field.key.startsWith('NDXP')?'0.5':field.key.startsWith('YDXP')?'1':'any';
    else el.maxLength=field.key==='TYP'?120:2000;
    if(field.group==='线圈组')el.min='0';
    el.addEventListener('input',()=>{
      el.removeAttribute('aria-invalid');changed();
      if(field.key==='Q1'||field.key==='P'||field.key.startsWith('YDXP'))updateTurnGuide();
    });
    label.append(title,el);return {field,label,input:el,home:null};
  }
  function selectGroup(name,focus=false){
    state.group=name;$('parameter-search').value='';renderParameters();
    if(focus)state.groups.find(group=>group.name===name)?.tab.focus();
  }
  function buildForm(){
    const host=$('parameters'),tabs=$('parameter-tabs');host.replaceChildren();tabs.replaceChildren();
    state.fieldViews=state.schema.fields.map(input);state.groups=[];
    const order=['额定参数','线圈组','导线与绕组','铁心与槽型','计算系数'];
    for(const field of state.schema.fields)if(!order.includes(field.group))order.push(field.group);
    for(const name of order){
      const views=state.fieldViews.filter(view=>view.field.group===name);if(!views.length)continue;
      const index=state.groups.length,tab=document.createElement('button'),panel=document.createElement('section');
      tab.type='button';tab.className='parameter-tab';tab.id='tx-tab-'+index;tab.setAttribute('role','tab');
      tab.setAttribute('aria-controls','tx-panel-'+index);tab.append(document.createTextNode(name));
      tab.addEventListener('click',()=>selectGroup(name));tabs.append(tab);
      panel.id='tx-panel-'+index;panel.className='parameter-panel';panel.setAttribute('role','tabpanel');
      panel.setAttribute('aria-labelledby',tab.id);panel.tabIndex=0;
      const grid=document.createElement('div');grid.className=name==='线圈组'?'coils-input':'fields';
      if(name==='线圈组'){
        grid.title='从第 1 组连续填写，不用的组填 0。匝数支持半匝，节距单位为槽。';
        const headings=[['线圈组',1,1],...Array.from({length:6},(_,i)=>[String(i+1),1,i+2]),['匝数',2,1],['节距 / 槽',3,1]];
        for(const [text,row,column] of headings){
          const node=document.createElement('strong');node.textContent=text;node.style.gridRow=row;node.style.gridColumn=column;
          if(row===2){
            node.className='turns-heading';
            const caption=document.createElement('span');caption.id='tx-turn-caption';caption.textContent='正弦建议';node.prepend(caption);
          }
          grid.append(node);
        }
        for(const view of views){
          const match=/^(NDXP|YDXP)\((\d+)\)$/.exec(view.field.key);if(!match)continue;
          const turns=match[1]==='NDXP';
          view.label.classList.add(turns?'coil-turns':'coil-pitch');
          view.label.style.setProperty('--coil-column',Number(match[2])+1);
          if(turns){
            const hint=document.createElement('span');
            hint.className='turn-hint';hint.id='tx-turn-hint-'+match[2];
            view.input.setAttribute('aria-describedby','tx-turn-caption '+hint.id);
            view.input.before(hint);
          }
        }
      }
      for(const view of views){view.home=grid;grid.append(view.label);}
      panel.append(grid);
      host.append(panel);state.groups.push({name,tab,panel,views});
    }
    const searchTab=document.createElement('button');searchTab.id='parameter-search-tab';searchTab.type='button';
    searchTab.className='parameter-tab';searchTab.setAttribute('role','tab');searchTab.setAttribute('aria-controls','parameter-search-results');
    tabs.append(searchTab);
    const results=document.createElement('section');results.id='parameter-search-results';results.className='parameter-panel';
    results.setAttribute('role','tabpanel');results.setAttribute('aria-labelledby',searchTab.id);results.tabIndex=0;host.append(results);
    tabs.addEventListener('keydown',event=>{
      if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
      const buttons=[...tabs.querySelectorAll('[role="tab"]')].filter(tab=>!tab.hidden);
      const current=buttons.indexOf(document.activeElement);if(current<0)return;event.preventDefault();
      const next=event.key==='Home'?0:event.key==='End'?buttons.length-1:(current+(event.key==='ArrowRight'?1:-1)+buttons.length)%buttons.length;
      buttons[next].click();buttons[next].focus();
    });
    if(!state.groups.some(group=>group.name===state.group))state.group=state.groups[0]?.name;
    renderParameters();
  }
  function renderParameters(){
    const query=$('parameter-search').value.trim().normalize('NFKC').toLocaleLowerCase();
    const tokens=query.split(/\s+/).filter(Boolean),results=$('parameter-search-results');
    // Move existing controls, never clone or recreate them: edits and validity survive tab/search changes.
    for(const view of state.fieldViews)view.home.append(view.label);
    results.replaceChildren();
    const matches=state.fieldViews.filter(({field})=>{
      const guide=field.key.startsWith('NDXP')?'平均匝数 正弦建议匝数 参考匝数':'';
      const text=[fieldLabel(field),field.key,field.unit,field.group,guide].join(' ').normalize('NFKC').toLocaleLowerCase();
      return tokens.every(token=>text.includes(token));
    });
    $('tx-turn-guide').hidden=query?!matches.some(v=>v.field.key.startsWith('NDXP')):state.group!=='线圈组';
    for(const group of state.groups){
      const active=!query&&group.name===state.group;
      group.tab.setAttribute('aria-selected',String(active));group.tab.tabIndex=active?0:-1;group.panel.hidden=!active;
      if(query){
        const views=matches.filter(view=>view.field.group===group.name);if(!views.length)continue;
        const section=document.createElement('section'),heading=document.createElement('h3'),grid=document.createElement('div');
        section.className='search-group';heading.className='group-heading';heading.textContent=group.name+' · '+views.length+' 项';grid.className='fields';
        for(const view of views)grid.append(view.label);section.append(heading,grid);results.append(section);
      }
    }
    const searchTab=$('parameter-search-tab');searchTab.hidden=!query;searchTab.textContent='搜索结果 · '+matches.length;
    searchTab.setAttribute('aria-selected',String(!!query));searchTab.tabIndex=query?0:-1;results.hidden=!query;
    $('clear-parameter-search').hidden=!$('parameter-search').value;
    $('parameter-count').textContent=query?`跨组搜索 · 找到 ${matches.length} / ${state.fieldViews.length} 项`:
      `${state.group} · ${state.groups.find(group=>group.name===state.group)?.views.length||0} 项 / 共 ${state.fieldViews.length} 项`;
    if(query&&!matches.length){
      const empty=document.createElement('p');empty.className='parameter-empty';empty.textContent='没有匹配的参数。可尝试中文名称、参数符号或单位，或清除搜索。';results.append(empty);
    }
  }
  function invalidParameter(field,message){
    selectGroup(field.group);const input=$('parameters').elements.namedItem(field.key);
    input.setAttribute('aria-invalid','true');state.invalidField=input;
    throw new Error(message);
  }
  function read(){const p={};for(const f of state.schema.fields){const el=$('parameters').elements.namedItem(f.key);if(f.type==='text')p[f.key]=el.value.trim();else{if(el.value.trim()==='')invalidParameter(f,'请填写 '+fieldLabel(f)+'（'+f.key+'）');p[f.key]=Number(el.value);if(!Number.isFinite(p[f.key]))invalidParameter(f,f.key+' 数值无效');}}return p;}
  function fill(p,{base=null,design=null,revision=null,author='',series='',source='手工输入',changed:edited=false}={}){series=window.SeriesPicker.validate(series);for(const f of state.schema.fields)$('parameters').elements.namedItem(f.key).value=p[f.key]??'';
    $('tx-mean-turns').value='';updateTurnGuide();
    $('design-author').value=window.DCSJAuth.username();seriesPicker.set(series);state.parameters=p;slotPicker?.update();state.base=base;state.saved=null;$('version-details').replaceChildren();$('save-design').textContent='保存设计';state.design=design;state.revision=revision;state.changed=edited;$('workbench-empty').hidden=true;$('parameter-workspace').hidden=false;$('design-title').textContent=p.TYP||'设计参数';$('source').textContent=source;$('revision').textContent=revision?'用户设计 · v'+revision:'独立方案';state.result=null;$('results').hidden=true;for(const view of state.fieldViews)view.input.removeAttribute('aria-invalid');selectGroup('额定参数');for(const el of $('models').querySelectorAll('button'))el.classList.toggle('active',el.dataset.id===base);}
  async function loadModel(id,ask=true){if(ask&&!discard())return;const m=await api('/models/'+encodeURIComponent(id));if(m.kind==='saved_design'){applyDesign(m.design);await navigate('workbench');notice('');return;}fill(m.parameters,{base:m.id,series:m.series,source:`基础库 · ${m.source.sheet} / 第 ${m.source.row} 行 · 资源 ${m.resource_version}`});await navigate('workbench');notice(m.verified_execution?'':'这条原始记录在批量试算中未完成计算，修改参数后再试算。',!m.verified_execution);}
  async function loadSeries(){
    try{
      const [data,original]=await Promise.all([api('/series'),api('/series?source=original')]);
      state.series=data.items;seriesPicker.options(data.items);
      const filter=$('series-filter'),value=filter.value;
      filter.replaceChildren(new Option('全部系列',''),...original.items.map(s=>new Option(s,s)));filter.value=original.items.includes(value)?value:'';
    }catch(e){notice('系列列表读取失败，仍可选择未分类或新增系列：'+e.message,true);}
  }
  $('series-filter').onchange=()=>{state.offset=0;task(search);};
  async function search(){
    const sequence=++state.searchSequence;
    if(!state.resource?.available){$('models').textContent='TX 原始资源未安装。可先导入资源，或到“我的设计”打开已保存的方案。';$('model-count').textContent='';$('paging-label').textContent='0';$('previous').disabled=$('next').disabled=true;return;}
    $('model-count').textContent='正在读取…';
    const data=await api(`/models?q=${encodeURIComponent(state.query)}&source=original&series=${encodeURIComponent($('series-filter').value)}&limit=60&offset=${state.offset}`);
    if(sequence!==state.searchSequence)return;state.total=data.total;$('model-count').textContent=data.total+' 个版本';$('models').replaceChildren();
    for(const m of data.items){const button=document.createElement('button');button.type='button';button.className='model';button.dataset.id=m.id;button.classList.toggle('active',m.id===state.base);button.innerHTML=`<strong>${esc(m.name)}</strong><span>${esc(m.series||'未分类')} · ${num(m.power_kw)} kW · ${m.poles} 极<br>${esc(m.source.sheet)}:${esc(m.source.row)}${m.verified_execution?'':' · 待检查'}</span>`;button.addEventListener('click',()=>task(()=>loadModel(m.id)));$('models').append(button);}
    if(!data.items.length)$('models').textContent='没有匹配的原始型号。';
    $('paging-label').textContent=data.total?`${state.offset+1}–${Math.min(state.offset+60,data.total)} / ${data.total}`:'0';$('previous').disabled=state.offset===0;$('next').disabled=state.offset+60>=data.total;
  }
  let designTimer;
  async function loadDesigns(){
    clearTimeout(designTimer);$('designs-paging').hidden=true;$('designs-count').textContent='';
    const sequence=++state.designSequence;designSelection.set([]);$('designs-list').replaceChildren();$('designs-feedback').textContent='正在读取已保存设计…';
    try{const params=new URLSearchParams({q:$('design-search').value.trim(),series:$('design-series-filter').value,owned_only:$('design-owned-only').checked,limit:100,offset:state.designOffset});const data=await api('/designs?'+params);if(sequence!==state.designSequence)return;
      if(!Array.isArray(data.items))throw new Error('设计接口没有返回 items 数组');
      state.designItems=data.items;state.designServerFiltered=Number.isInteger(data.total);state.designTotal=data.total??data.items.length;state.designOffset=data.offset??state.designOffset;const filter=$('design-series-filter'),value=filter.value;
      const series=(data.series||[...new Set(data.items.map(item=>item.series).filter(Boolean))]).sort((a,b)=>a.localeCompare(b,'zh-CN'));
      filter.replaceChildren(new Option('全部系列',''),...[...new Set([...series,value].filter(Boolean))].map(s=>new Option(s,s)));filter.value=value;renderDesigns();
    }catch(e){if(sequence===state.designSequence)$('designs-feedback').textContent='读取失败：'+e.message;}
  }
  const designRatingFields=[['power_kw','P2','kW'],['voltage_v','U1','V（线）'],['frequency_hz','HZ','Hz']];
  function designRatingNumber(value){
    // Match the list API's decimal-string compatibility for historical snapshots.
    if(typeof value==='string'){
      value=value.trim();
      if(!/^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/.test(value))return null;
      value=Number(value);
    }
    return Number.isFinite(value)?value:null;
  }
  function showDesignRatings(cells,values,revision){
    designRatingFields.forEach(([key,,unit],i)=>{const value=designRatingNumber(values[key]);cells[i].textContent=num(value,5);cells[i].title=Number.isFinite(value)?`${value} ${unit} · v${revision}`:'此保存版本未记录有效数值';});
  }
  function renderDesigns(){
    const query=$('design-search').value.trim().normalize('NFKC').toLocaleLowerCase().split(/\s+/).filter(Boolean),series=$('design-series-filter').value;
    const items=state.designServerFiltered?state.designItems:state.designItems.filter(item=>(!$('design-owned-only').checked||DesignVersions.owned(item))&&(!series||item.series===series)&&query.every(word=>[item.name,item.series,item.author,item.id].join(' ').normalize('NFKC').toLocaleLowerCase().includes(word)));
    designSelection.set(items);$('designs-list').replaceChildren();$('designs-feedback').textContent=items.length?'':'暂无匹配的设计，请调整搜索或在工作台保存方案。';
    $('designs-count').textContent=state.designTotal?`${state.designOffset+1}–${state.designOffset+items.length} / ${state.designTotal} 项`:'0 项';$('designs-previous').disabled=state.designOffset===0;$('designs-next').disabled=state.designOffset+100>=state.designTotal;$('designs-paging').hidden=state.designTotal<=100;
    for(const item of items){
      const row=document.createElement('tr'),check=document.createElement('td');check.append(designSelection.checkbox(item));row.append(check);
      const date=new Date(item.updated_at),stamp=Number.isNaN(date.getTime())?'—':date.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
      for(const [i,value] of [item.name,item.series||'未分类',item.author||'未署名',stamp].entries()){const cell=document.createElement('td');cell.textContent=value;cell.title=i===0?item.name+' · v'+item.revision+'\n'+item.id:i===3&&!Number.isNaN(date.getTime())?date.toLocaleString('zh-CN'):value;if(i===0){const line=document.createElement('div'),label=document.createElement('span');line.className='design-name-line';label.textContent=value;line.append(label);cell.replaceChildren(line);}if(i===1){cell.className='project-series';const label=document.createElement('span');label.textContent=value;cell.replaceChildren(label);}row.append(cell);}
      const authorCell=row.children[3],ratingCells=designRatingFields.map(([key])=>{const cell=document.createElement('td');cell.className='design-rating';cell.dataset.rating=key;row.insertBefore(cell,authorCell);return cell;});
      showDesignRatings(ratingCells,item,item.revision);
      const cell=document.createElement('td');
      const version=document.createElement('select');version.setAttribute('aria-label',item.name+' 的设计版本');
      for(let i=item.revision;i>=1;i--)version.append(new Option('v'+i,i));
      const open=document.createElement('button');open.textContent='打开设计';open.onclick=()=>task(()=>openDesign(item.id,Number(version.value)));
      let ratingRequest=0;
      version.onchange=async()=>{
        const request=++ratingRequest,revision=Number(version.value);open.disabled=true;
        showDesignRatings(ratingCells,{},revision);
        try{
          const values=revision===item.revision?item:await api('/designs/'+encodeURIComponent(item.id)+'?revision='+revision).then(design=>Object.fromEntries(designRatingFields.map(([key,input])=>[key,design.parameters?.[input]])));
          if(request!==ratingRequest||!row.isConnected)return;
          showDesignRatings(ratingCells,values,revision);open.disabled=false;
        }catch(e){if(request===ratingRequest&&row.isConnected){for(const cell of ratingCells)cell.title='版本参数读取失败，请重新选择版本';notice('版本参数读取失败：'+e.message,true);}}
      };
      const edit=document.createElement('button');edit.textContent='修改系列名';edit.className='text-button';edit.disabled=!DesignVersions.editable(item);edit.title=DesignVersions.editReason(item)||'修改此设计的系列名并保留版本差异';edit.onclick=()=>editDesignSeries([item]);row.querySelector('.project-series').append(edit);
      row.children[1].firstChild.append(version);cell.append(open);cell.className='design-actions';row.append(cell);$('designs-list').append(row);
    }
  }
  function editDesignSeries(items){
    if(state.busy)return notice('请等待当前操作完成。');
    DesignSeries.open({items,endpoint:'/api/v1/tx/designs/series',series:state.series,onSaved:async data=>{
      for(const item of data.items){
        if(item.changed&&state.saved?.id===item.id&&state.revision===item.previous_revision&&DesignVersions.editable(state.saved)){
          let draftSeries;try{draftSeries=seriesPicker.value();}catch{}
          if(draftSeries===item.previous_series)seriesPicker.set(item.series);
          savedVersion({...state.saved,...item,latest_revision:item.revision});
        }
      }
      await loadSeries();await loadDesigns();notice(`已修改 ${data.changed_count} 个设计的系列名${data.unchanged_count?`，${data.unchanged_count} 个保持原系列`:''}。`);
    }});
  }
  const table=(headers,rows)=>'<table><thead><tr>'+headers.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(v=>'<td>'+esc(v)+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
  function engineering(record){
    const p=record.parameters,r=record.result,d=r.details||{},m=r.metrics||{},w=r.winding||{};
    const wires=w.wires||[1,2].map((group,i)=>({group,parallel_wires:p[i?'N7':'N6'],diameter_mm:p[i?'D7':'D6'],used:Number.isFinite(p[i?'N7':'N6'])?p[i?'N7':'N6']>0:null}));
    const wireTable=table(['线规','并绕根数','线径 / mm','使用状态'],wires.map(wire=>[
      '第 '+wire.group+' 线规',num(wire.parallel_wires,0),wire.used===false?'—':num(wire.diameter_mm,4),wire.used===true?'使用':wire.used===false?'未使用':'未记录']));
    const material=w.material??(Number.isFinite(p.GGP)?'DW'+p.GGP:'—');
    const fills=(w.slot_fills||[]).map(item=>`<div><dt>${esc(item.label)}</dt><dd>${num(Number.isFinite(item.value)?item.value*100:null,2)}<small>%</small></dd></div>`).join('');
    const values=items=>'<dl class="engineering-values">'+items.map(([label,value,unit,digits=4])=>`<div><dt>${esc(label)}</dt><dd>${num(value,digits)}${unit&&Number.isFinite(value)?'<small>'+esc(unit)+'</small>':''}</dd></div>`).join('')+'</dl>';
    const loads=[['热负荷 AJ',m.aj,''],['电流密度 J',d.current_density_a_mm2,'A/mm²'],['定子电流 i1',d.current_a,'A'],
      ['励磁电流 im',d.magnetizing_current_a,'A'],['相电阻 R1',d.resistance_ohm,'Ω'],['转差率 Sn',m.slip,'']];
    const flux=[['定子齿 Bst',d.stator_tooth_flux_g,'G',0],['定子轭 Bsc',d.stator_yoke_flux_g,'G',0],['气隙 Bg',d.airgap_flux_g,'G',0],
      ['转子齿 Brt1',d.rotor_tooth1_flux_g,'G',0],['转子齿 Brt2',d.rotor_tooth2_flux_g,'G',0],['转子轭 Brc',d.rotor_yoke_flux_g,'G',0]];
    return `<div class="result-grid engineering-grid"><section class="engineering-panel"><h3>线规与槽满率</h3><div class="engineering-meta"><span>硅钢片 <b>${esc(material)}</b></span><span>并联路数 <b>${num(w.parallel_paths??p.A1,0)}</b></span></div>${wireTable}<h4>槽满率</h4><dl class="engineering-values slot-fill-values">${fills||'<div><dt>SF</dt><dd>未记录</dd></div>'}</dl><p class="engineering-area">定子单槽面积 Se <b>${num(d.stator_slot_area_mm2)}</b> mm²</p></section><section class="engineering-panel"><h3>电磁负荷</h3>${values(loads)}</section><section class="engineering-panel flux-panel"><h3>磁密</h3>${values(flux)}</section></div>`;
  }
  function coilDiagram(harmonics){const active=harmonics.filter(h=>h.turns>0),max=Math.max(...active.map(h=>h.pitch));const colors=['#126b7a','#4254bb','#a55f25','#884d98','#27774d','#a44455'];let out='<svg viewBox="0 0 540 210" role="img" aria-label="同心线圈节距示意">';active.forEach((h,i)=>{const span=h.pitch/max*300,left=(540-span)/2,top=20+i*13,bottom=180-i*9,color=colors[i];out+=`<path d="M ${left} 100 V ${top+16} Q ${left} ${top} ${left+16} ${top} H ${left+span-16} Q ${left+span} ${top} ${left+span} ${top+16} V ${bottom-16} Q ${left+span} ${bottom} ${left+span-16} ${bottom} H ${left+16} Q ${left} ${bottom} ${left} ${bottom-16} Z" fill="none" stroke="${color}" stroke-width="2"/><text x="5" y="${25+i*26}" fill="${color}" font-size="12">${i+1}组 · ${h.turns}匝</text>`;});return out+'</svg>';}
  function harmonicChart(harmonics){const rows=harmonics.slice(1),limit=Math.max(.1,...rows.map(h=>Math.abs(h.relative_mmf_percent)));let svg='<svg viewBox="0 0 500 210" role="img" aria-label="各次谐波相对磁势柱图"><path d="M 35 102 H 480" stroke="#bccfd5"/>';rows.forEach((h,i)=>{const x=65+i*85,height=Math.abs(h.relative_mmf_percent)/limit*63,y=h.relative_mmf_percent>=0?102-height:102;svg+=`<rect x="${x}" y="${y}" width="34" height="${Math.max(height,.5)}" rx="2" fill="#357e94"/><text x="${x+17}" y="${h.relative_mmf_percent>=0?y-8:y+height+17}" text-anchor="middle" fill="#315b68" font-size="12">${num(h.relative_mmf_percent,4)}%</text><text x="${x+17}" y="198" text-anchor="middle" fill="#708a94" font-size="12">${h.order} 次</text>`;});return svg+'</svg>';}
  function metricCards(record){
    const m=record.result.metrics||{},p=record.parameters||{};
    const definitions=[['efficiency','效率','%','E4',100],['power_factor','功率因数','','E6',1],['maximum_torque_ratio','最大转矩','倍','TMN',1],['starting_torque_ratio','启动转矩','倍','TQN',1],['starting_current_ratio','启动电流','倍','ISN',1],['speed_rpm','转速','r/min',null,1]];
    return definitions.map(([key,label,unit,source,factor])=>{
      const actual=Number.isFinite(m[key])?m[key]:null,target=source&&Number.isFinite(p[source])?p[source]:null;
      const maximum=key==='starting_current_ratio',known=actual!==null&&target!==null,failed=known&&(maximum?actual>target:actual<target);
      const reference=target===null?'参考：未设置':`参考 ${maximum?'≤':'≥'} ${num(target*factor,5)}${unit?' '+unit:''}`;
      const value=num(actual===null?null:actual*factor,key==='power_factor'?4:2),status=known?(failed?'未达标':'达标'):'未比较';
      return `<div class="metric${known?(failed?' metric-out-of-standard':' metric-within-standard'):''}" data-metric="${key}" title="${esc(`${status}；计算值 ${actual??'未记录'}；参考 ${target??'未设置'}${source?' ('+source+')':''}`)}" aria-label="${esc(`${label}：${value}${unit}，${reference}，${status}`)}"><small>${label}</small><strong>${value}<em>${unit}</em></strong><div class="metric-standard">${reference}</div></div>`;
    }).join('');
  }
  $('tx-calibration-open').onclick = () => {
    const record = state.result;
    if (record?.id) window.Calibration.open('tx', record.id, record.name);
  };
  function render(record){$('tx-calibration-open').hidden=!record.id;state.result=record;$('workbench-empty').hidden=true;if(window.SlotPicker)$('slot-result').replaceChildren(window.SlotPicker.summary(record.result.slots));const r=record.result,m=r.metrics;$('results').hidden=false;$('result-name').textContent=record.name;$('result-status').textContent=`${new Date(record.created_at).toLocaleString('zh-CN')} · 资源 ${r.resource_version} · 计算快照`;$('report-link').href='/tx/reports/'+encodeURIComponent(record.id);$('legacy-report-link').href='/tx/reports/'+encodeURIComponent(record.id)+'?layout=legacy';$('metric-cards').innerHTML=metricCards(record);$('engineering-results').innerHTML=engineering(record);$('coil-diagram').innerHTML=coilDiagram(r.harmonics);$('harmonic-chart').innerHTML=harmonicChart(r.harmonics);$('harmonic-table').innerHTML=table(['次数','KDP','FV / %'],r.harmonics.map(h=>[h.order,num(h.winding_factor,6),num(h.relative_mmf_percent,6)]));$('coil-table').innerHTML=table(['组','匝数','节距 / 槽','TY / cm','R / cm','端角 / rad','H / cm'],r.coils.map(c=>[c.index,record.parameters['NDXP('+c.index+')']??'—',record.parameters['YDXP('+c.index+')']??'—',c.span_cm,c.radius_cm,c.end_angle_rad,c.height_cm]));const lossKeys=[['iron_loss_w','铁损','W'],['stator_copper_loss_w','定子铜损','W'],['rotor_copper_loss_w','转子铜损','W'],['mechanical_loss_w','机械损耗','W'],['stray_loss_w','杂散损耗','W'],['total_loss_w','总损耗','W'],['copper_mass_kg','铜重','kg'],['iron_mass_kg','铁重','kg'],['rotor_conductor_mass_kg','转子导体重','kg'],['mean_turn_length_mm','平均匝长','mm'],['slot_conductors','每槽导体数',''],['phase_conductors','每相导体数','']];$('losses').innerHTML=lossKeys.map(([key,label,unit])=>`<div><small>${label}</small>${num(r.details[key])} ${unit}</div>`).join('');}
  function savedVersion(d){
    state.design=d.id; state.revision=d.revision; state.saved=d;
    const editable=DesignVersions.editable(d);
    $('revision').textContent='用户设计 · v'+d.revision+(editable?'':' · 只能另存');
    $('save-design').textContent='保存新版本';
    $('version-details').replaceChildren(DesignVersions.describe(d,state.schema.fields));
  }
  async function save(copy=false){
    const parameters=read(), body={parameters,series:seriesPicker.value(),
      author:window.DCSJAuth.username(),base_model_id:state.base};
    const updating=state.design&&!copy&&DesignVersions.editable(state.saved);
    if(updating) body.expected_revision=state.revision;
    else if(state.design) body.copied_from=DesignVersions.copyReference(state.saved);
    const d=await api('/designs'+(updating?'/'+encodeURIComponent(state.design):''),body,updating?'PUT':'POST');
    savedVersion(d); state.changed=false;
    $('design-author').value=window.DCSJAuth.username();
    $('source').textContent='用户设计 · '+d.author;
    notice('已保存「'+d.name+'」第 '+d.revision+' 版，可在“我的设计”中查看。');
    await loadSeries();
  }
  function applyDesign(d){
    fill(d.parameters,{series:d.series,design:d.id,revision:d.revision,
      base:d.source.resource_version===state.resource?.resource_version?d.source.model_id:null,
      source:'用户设计 · 第 '+d.revision+' 版 · '+(d.author||'未署名')+(d.source.name?' · 源自 '+d.source.name:'')});
    savedVersion(d);
  }
  async function openDesign(id,revision){if(!discard())return;const d=await api('/designs/'+encodeURIComponent(id)+(revision?'?revision='+revision:''));applyDesign(d);await navigate('workbench');notice('');}
  async function records(){
    const data=await api('/calculations');$('records-title').textContent='TX 计算记录';$('records-list').replaceChildren();
    for(const item of data.items){
      const row=document.createElement('div');row.className='record';const label=document.createElement('span');label.innerHTML=esc(item.name)+`<small>${esc(new Date(item.created_at).toLocaleString('zh-CN'))}</small>`;row.append(label);
      const open=document.createElement('button');open.textContent='查看快照';open.onclick=()=>task(async()=>{const r=await api('/calculations/'+encodeURIComponent(item.id));render(r);if(state.changed||!state.parameters||JSON.stringify(read())!==JSON.stringify(r.parameters))$('result-status').textContent='历史计算快照 · '+new Date(r.created_at).toLocaleString('zh-CN')+' · 当前参数未被替换';$('records-dialog').close();await navigate('workbench');$('results').scrollIntoView({behavior:'smooth',block:'start'});});
      const calibration = document.createElement('button');
      calibration.type = 'button'; calibration.textContent = '试验标定';
      calibration.onclick = () => window.Calibration.open('tx', item.id, item.name);
      const link=document.createElement('a');link.className='button';link.textContent='新版打印';link.target='_blank';link.rel='noopener';link.href='/tx/reports/'+encodeURIComponent(item.id);const legacy=link.cloneNode();legacy.textContent='旧版打印';legacy.href=link.href+'?layout=legacy';row.append(open,calibration,link,legacy);$('records-list').append(row);
    }
    if(!data.items.length)$('records-list').textContent='暂无记录。';$('records-dialog').showModal();
  }
  $('parameter-search').addEventListener('input',renderParameters);
  $('parameter-search').addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();selectGroup(state.group);}});
  $('clear-parameter-search').addEventListener('click',()=>{selectGroup(state.group);$('parameter-search').focus();});
  for(const link of document.querySelectorAll('[data-view]'))link.onclick=event=>{event.preventDefault();go(link.dataset.view);};
  window.addEventListener('hashchange',()=>go(location.hash.slice(1)));
  $('choose-model').onclick=()=>go('catalog');
  $('load-example').onclick=()=>task(()=>loadModel(state.resource.default_id));
  $('refresh-designs').onclick=()=>loadDesigns();
  function filterDesigns(delay=0){clearTimeout(designTimer);++state.designSequence;state.designOffset=0;$('designs-paging').hidden=true;$('designs-count').textContent='';designSelection.set([]);$('designs-list').replaceChildren();$('designs-feedback').textContent='正在搜索…';designTimer=setTimeout(loadDesigns,delay);}
  $('design-search').oninput=()=>filterDesigns(180);$('design-series-filter').onchange=()=>filterDesigns();$('design-owned-only').onchange=()=>filterDesigns();
  $('designs-previous').onclick=()=>task(()=>{state.designOffset=Math.max(0,state.designOffset-100);return loadDesigns();});$('designs-next').onclick=()=>task(()=>{state.designOffset+=100;return loadDesigns();});
  $('empty-import').onclick=()=>$('import-file').click();
  $('search-form').onsubmit=e=>{e.preventDefault();state.query=$('search').value.trim();state.offset=0;task(search);};$('previous').onclick=()=>task(async()=>{state.offset=Math.max(0,state.offset-60);await search();});$('next').onclick=()=>task(async()=>{state.offset+=60;await search();});$('parameters').onsubmit=e=>e.preventDefault();$('calculate').onclick=()=>task(async()=>{notice('正在计算绕组与电磁性能…');const record=await api('/calculate',{parameters:read(),base_model_id:state.base,persist:true});render(record);notice('计算完成，报告已保存为独立快照。');$('results').scrollIntoView({behavior:'smooth',block:'start'});});$('save-design').onclick=()=>task(()=>save());$('save-copy').onclick=()=>task(()=>save(true));$('history-open').onclick=()=>task(records);$('records-close').onclick=()=>$('records-dialog').close();$('import-input').onclick=()=>$('import-file').click();$('import-file').onchange=()=>task(async()=>{try{const file=$('import-file').files[0];if(!file)return;if(file.size>200000)throw new Error('参数文件不能超过 200 KB');const data=JSON.parse(await file.text());if(data.module&&data.module!=='tx')throw new Error('请选择 TX 模块参数文件');if(data.author!==undefined&&(typeof data.author!=='string'||data.author.length>120))throw new Error('作者署名须为不超过 120 字的文本');const p=data.parameters||data;await api('/validate',{parameters:p});if(!discard())return;fill(p,{series:data.series,author:data.author||'',source:'导入文件 · '+file.name,changed:true});await navigate('workbench');notice('参数已导入，可继续修改或计算。');}finally{$('import-file').value='';}});$('export-input').onclick=()=>task(async()=>{const parameters=read();const blob=new Blob([JSON.stringify({module:'tx',schema_version:1,series:seriesPicker.value(),author:window.DCSJAuth.username(),parameters},null,2)],{type:'application/json'});const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=(parameters.TYP||'TX').replace(/[<>:"/\\|?*]/g,'_')+'-TX.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});window.addEventListener('beforeunload',e=>{if(state.changed){e.preventDefault();e.returnValue='';}});
  const designSelection=DesignSeries.selection({all:$('designs-select-all'),button:$('designs-series-edit'),count:$('designs-selection-count'),onEdit:editDesignSeries});
  const seriesPicker=window.SeriesPicker.mount($('design-series-control'),{onChange:()=>{state.changed=true;}});
  const slotPicker=window.SlotPicker?.mount($('slot-workbench'),{
    module:'tx',saveOnly:true,read:()=>state.parameters?read():{},busy:()=>state.busy,
  });
  task(async()=>{
    await window.DCSJAuth.ready;window.DCSJAuth.beforeLogout=()=>{if(state.busy){notice('请等待当前操作完成后退出登录。');return false;}if(state.changed&&!confirm('当前设计尚未保存，确定退出登录？'))return false;state.changed=false;return true;};
    if(location.hash==='#calibration')await navigate('calibration');
    await loadSeries();state.schema=await api('/schema');buildForm();state.resource=await api('/status');
    $('resource-badge').textContent=state.resource.available?'资源 '+state.resource.resource_version:'TX 资源未安装';
    if(!state.resource.available)notice(state.resource.message,true);
    await navigate(location.hash.slice(1)||'workbench');
  });
})();
