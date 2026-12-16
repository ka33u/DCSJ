'use strict';
(() => {
  const byId = id => document.getElementById(id);
  const apiRoot = '/api/v1/yd';
  const pageSize = 30;
  const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 4, useGrouping:false});
  const state = {
    view: null, schema: null, resources: null, parameters: null, groups: [],
    activeGroup: 0, changed: false, busy: false, record: null, baseModelId: null, basePackageId:null,
    listRequest: 0, catalog: {q:'', offset:0}, history: {q:'', offset:0},
  };

  function node(tag, text, css) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (css) el.className = css;
    return el;
  }
  function display(value, scale = 1) {
    return typeof value === 'number' && Number.isFinite(value * scale) ? number.format(value * scale) : '—';
  }
  function time(value) {
    if (!value) return '';
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date.toLocaleString('zh-CN',{hour12:false}) : value;
  }
  function message(text = '', error = false) {
    const status = byId('yd-status');
    status.textContent = text; status.dataset.error = String(error); status.hidden = !text;
    if (error && text) status.scrollIntoView?.({block:'nearest'});
  }
  async function request(path, body, plain = false) {
    const response = await fetch(apiRoot + path, body === undefined ? {} : {
      method: 'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      const detail = error.detail;
      throw new Error(typeof detail === 'string' ? detail : (Array.isArray(detail)
        ? detail.map(item => item.msg).join('；') : '请求失败（HTTP ' + response.status + '）'));
    }
    return plain ? response.text() : response.json();
  }
  function syncControls() {
    byId('yd-editor').disabled = state.busy;
    byId('yd-example').disabled = state.busy || !state.schema || !state.resources?.available;
    byId('yd-import').disabled = state.busy || !state.schema;
    byId('yd-calculate').disabled = !canCalculate();
    byId('yd-export').disabled = !state.parameters;
    byId('yd-edit-state').textContent = state.changed ? '参数已修改' : '';
  }
  function canCalculate() {
    const p=state.parameters;
    return Boolean(state.resources?.engine_available && p?.bb.length === state.schema?.groups.bb.length && p?.aa[0] > 0);
  }
  async function run(action) {
    if (state.busy) return;
    state.busy = true; syncControls(); message();
    try { await action(); }
    catch (error) { message(error.message || '操作失败', true); }
    finally {
      state.busy = false; syncControls();
      if (state.view === 'workbench' && byId('yd-status').dataset.error === 'true') {
        byId('yd-form').querySelector('[aria-invalid=true]')?.focus();
      }
    }
  }
  function mayReplace() {
    return !state.changed || window.confirm('替换当前尚未保存的双速设计参数？');
  }
  function dirty() {
    state.changed = true;
    byId('yd-calculate').disabled = !canCalculate();
    byId('yd-edit-state').textContent = '参数已修改';
    if (state.record) byId('yd-result-info').textContent = '参数已修改，当前显示上次计算记录。';
  }
  function viewFromHash() {
    const hash = location.hash.slice(1);
    return ['catalog','history'].includes(hash) ? hash : 'workbench';
  }
  function navigate(view, updateHash = true) {
    if (state.view === view) return;
    if (updateHash && location.hash !== '#' + view) history.pushState(null,'','#'+view);
    state.view = view;
    ++state.listRequest;
    for (const link of document.querySelectorAll('[data-view]')) {
      if (link.dataset.view === view) link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    }
    const workbench = view === 'workbench';
    byId('yd-workbench').hidden = !workbench;
    byId('yd-list-view').hidden = workbench;
    message();
    if (!workbench) {
      const catalog = view === 'catalog';
      byId('yd-list-title').textContent = catalog ? '双速型号库' : '双速计算记录';
      byId('yd-query').value = state[view].q;
      byId('yd-query').placeholder = catalog ? '搜索型号或文件名' : '搜索设计名称';
      byId('yd-query').setAttribute('aria-label', catalog ? '搜索型号' : '搜索计算记录');
      loadList();
    }
  }

  function orderedSpeeds(parameters) {
    return parameters.windings.flatMap((winding, wi) => winding.speeds.map((speed, si) => ({
      wi, si, dd:speed.dd, poles:speed.dd[1],
    })));
  }
  function speedLabel(poles, stages) {
    const distinct = [...new Set(stages.map(s => s.poles).filter(p => Number.isFinite(p) && p > 0))].sort((a,b) => b-a);
    if (distinct.length < 2 || !distinct.includes(poles)) return '';
    if (poles === distinct[0]) return '低速';
    if (poles === distinct[distinct.length-1]) return '高速';
    return '中速';
  }
  function makeGroups(parameters) {
    const schema = state.schema.groups, groups = [];
    function add(title, values, specs) {
      if (!Array.isArray(values) || !Array.isArray(specs) || values.length !== specs.length) {
        throw new Error(title+' 的参数数量与当前输入格式不一致。');
      }
      groups.push({get title() {return typeof title === 'function' ? title() : title;}, values, specs, inputs:[]});
    }
    add('公共参数 AA', parameters.aa, schema.aa);
    add('铁心与槽型 BB', parameters.bb, parameters.bb.length === schema.bb?.length ? schema.bb : schema.bb_extended);
    const stages = orderedSpeeds(parameters);
    for (const [wi, winding] of parameters.windings.entries()) {
      const prefix = '绕组 '+ (wi+1);
      add(prefix+' CC', winding.cc, schema.cc);
      for (const stage of stages.filter(s => s.wi === wi)) {
        const title = () => {
          const poles=stage.dd[1], label=speedLabel(poles,orderedSpeeds(parameters));
          const poleText=Number.isFinite(poles) && poles>0 ? poles+' 极' : '工况 '+(stage.si+1);
          return [parameters.windings.length > 1 ? prefix : '', label, poleText, 'DD'].filter(Boolean).join(' ');
        };
        add(title, stage.dd, schema.dd);
      }
    }
    return groups;
  }
  function makeField(group, spec, index) {
    const holder = node('label');
    const key = spec.key, name = spec.label || key;
    const caption = name + (spec.unit ? ' / ' + spec.unit : '');
    holder.title = [key, name, spec.unit].filter(Boolean).join(' · ');
    const input = node('input');
    input.type = 'number'; input.step = 'any'; input.required = true;
    input.value = group.values[index] ?? '';
    input.setAttribute('aria-label', caption);
    input.addEventListener('input', () => {
      group.values[index] = input.value === '' ? null : input.valueAsNumber;
      input.removeAttribute('aria-invalid');
      if (group.specs === state.schema.groups.dd && index === 1) {
        byId('yd-groups').querySelectorAll('button').forEach((tab,i) => {tab.textContent=state.groups[i].title;});
      }
      dirty();
    });
    holder.append(node('span', caption), input);
    return {holder, input, searchText:[name, key, spec.unit].join(' ').toLowerCase()};
  }
  function renderFields() {
    const query = byId('yd-param-search').value.trim().toLowerCase();
    const host = byId('yd-fields');
    host.replaceChildren();
    byId('yd-groups').querySelectorAll('button').forEach((button,index) => {
      button.setAttribute('aria-pressed', String(!query && index === state.activeGroup));
    });
    for (const [index, group] of state.groups.entries()) {
      if (!query && index !== state.activeGroup) continue;
      const matches = group.inputs.filter(item => !query || group.title.toLowerCase().includes(query) || item.searchText.includes(query));
      if (!matches.length) continue;
      if (query) host.append(node('h3', group.title));
      const grid = node('div', undefined, 'yd-field-grid');
      grid.append(...matches.map(item => item.holder)); host.append(grid);
    }
    if (!host.childElementCount) host.append(node('p','没有匹配的参数。'));
  }
  function loadDesign(design, source, record = null) {
    const parameters = JSON.parse(JSON.stringify(design.parameters));
    const groups = makeGroups(parameters);
    state.parameters = parameters; state.groups = groups;
    state.record = record; state.changed = false; state.activeGroup = 0;
    state.baseModelId = record ? record.result?.source?.id : design.id || null;
    state.basePackageId = record ? record.result?.source?.package_id : design.package_id;
    byId('yd-name').value = parameters.name || design.name || '';
    parameters.name = byId('yd-name').value;
    byId('yd-source').textContent = source;
    byId('yd-param-search').value = '';
    const tabs = byId('yd-groups'); tabs.replaceChildren();
    for (const [index, group] of groups.entries()) {
      group.inputs = group.specs.map((spec, i) => makeField(group,spec,i));
      const tab = node('button', group.title); tab.type = 'button';
      tab.addEventListener('click', () => {
        state.activeGroup = index; byId('yd-param-search').value = ''; renderFields();
      });
      tabs.append(tab);
    }
    byId('yd-start').hidden = true; byId('yd-form').hidden = false;
    renderFields(); renderResult(record);
    navigate('workbench');
    if (design.issue || parameters.bb.length !== state.schema.groups.bb.length) {
      message(design.issue || '此参数文件采用扩展 BB 格式，可查看和导出。双速计算需要 24 项 BB 参数。', true);
    }
  }
  function validatedParameters() {
    const name = byId('yd-name');
    state.parameters.name = name.value.trim();
    if (!state.parameters.name) {
      name.setAttribute('aria-invalid','true'); throw new Error('请填写设计名称。');
    }
    for (const [index, group] of state.groups.entries()) {
      const entry = group.inputs.find(item => !Number.isFinite(item.input.valueAsNumber));
      if (entry) {
        state.activeGroup = index; byId('yd-param-search').value = ''; renderFields();
        entry.input.setAttribute('aria-invalid','true'); entry.input.focus();
        throw new Error('请填写 '+group.title+' 中的'+entry.input.getAttribute('aria-label')+'。');
      }
    }
    return state.parameters;
  }
  function table(labels) {
    const wrap = node('div', undefined,'yd-scroll'), grid = node('table');
    wrap.append(grid);
    const header = grid.createTHead().insertRow();
    for (const text of labels) {const th = node('th', text); th.scope = 'col'; header.append(th);}
    return {wrap, grid, rows:grid.createTBody()};
  }

  // Display units are confined to the table. The stored efficiency and slip remain ratios.
  const resultGroups = [
    ['额定工况','',[
      ['power_kw','额定功率 / kW'],['poles','极数'],['phase_voltage_v','相电压 / V'],['frequency_hz','频率 / Hz'],
    ]],
    ['性能','metrics',[
      ['efficiency','效率 / %',100,'min'],['power_factor','功率因数',1,'min'],
      ['maximum_torque_ratio','最大转矩倍数',1,'min'],['starting_torque_ratio','起动转矩倍数',1,'min'],
      ['starting_current_ratio','起动电流倍数',1,'max'],['speed_rpm','额定转速 / (r/min)'],
      ['synchronous_speed_rpm','同步转速 / (r/min)'],['slip','转差率 / %',100],['aj','热负荷 AJ'],
    ]],
    ['绕组与磁路','details',[
      ['slot_fill_ratio','槽满率 / %',100],['current_a','定子电流 / A'],['magnetizing_current_a','励磁电流 / A'],
      ['electric_loading_a_cm','线负荷 / (A/cm)'],['stator_current_density_a_mm2','定子电流密度 / (A/mm²)'],
      ['bar_current_density_a_mm2','导条电流密度 / (A/mm²)'],
      ['lower_bar_current_density_a_mm2','下笼导条电流密度 / (A/mm²)'],
      ['rotor_current_density_a_mm2','端环电流密度 / (A/mm²)'],
      ['airgap_flux_g','气隙磁密 / T',0.0001],
      ['stator_tooth_flux_g','定子齿磁密 / T',0.0001],['stator_yoke_flux_g','定子轭磁密 / T',0.0001],
      ['rotor_tooth_upper_flux_g','转子上齿磁密 / T',0.0001],['rotor_tooth_lower_flux_g','转子下齿磁密 / T',0.0001],
      ['rotor_yoke_flux_g','转子轭磁密 / T',0.0001],
    ]],
    ['损耗','details',[
      ['stator_copper_loss_w','定子铜耗 / W'],['rotor_conductor_loss_w','转子导体损耗 / W'],
      ['iron_loss_w','铁耗 / W'],['mechanical_loss_w','机械损耗 / W'],['stray_loss_w','杂散损耗 / W'],['total_loss_w','总损耗 / W'],
    ]],
  ];
  function renderResult(record) {
    const host = byId('yd-result'), info = byId('yd-result-info'), report = byId('yd-report');
    host.replaceChildren(); report.hidden = !record?.id;
    if (record?.id) report.href = '/yd/reports/'+encodeURIComponent(record.id);
    else report.removeAttribute('href');
    if (!record) {info.textContent='计算后可对照各转速的性能。'; return;}
    const engine = {'yd-python':'YD 原生 Python 核心','yd-dos-fortran':'原版 YD Fortran 核心'}[record.result?.engine];
    info.textContent = [record.name, time(record.created_at), record.author, engine].filter(Boolean).join(' · ');
    const variants=record.result?.variants || [];
    const comparison=node('div');
    if (variants.length>1) {
      const label=node('label','计算方案','yd-variant'), select=node('select');
      for (const [index, item] of variants.entries()) {
        const description='铁心长 '+display(item.length_mm)+' mm · 每槽导体数 '+display(item.conductors_per_slot);
        select.add(new Option(description,String(index)));
      }
      select.addEventListener('change',()=>renderSpeeds(comparison,variants[select.selectedIndex].speeds));
      label.append(select);host.append(label);
    }
    host.append(comparison);
    renderSpeeds(comparison,variants[0]?.speeds || record.result?.speeds);
    if (record.result?.warnings?.length) {
      const list=node('ul'); for(const warning of record.result.warnings) list.append(node('li',warning));
      host.append(list);
    }
  }
  function renderSpeeds(host,speeds) {
    host.replaceChildren();
    if (!Array.isArray(speeds) || !speeds.length) {host.append(node('p','此方案没有工况结果。')); return;}
    const {wrap, grid, rows} = table(['项目', ...speeds.map((s,i) => s.label || [speedLabel(s.poles,speeds), s.poles ? s.poles+' 极' : '工况 '+(i+1)].filter(Boolean).join(' '))]);
    grid.className='yd-results';
    for (const [section, scope, definitions] of resultGroups) {
      const available = definitions.filter(([key]) => speeds.some(s => Number.isFinite((scope?s[scope]:s)?.[key])));
      if (!available.length) continue;
      const heading = node('th', section,'yd-group-label');
      heading.colSpan=speeds.length+1; rows.insertRow().append(heading);
      for (const [key, label, scale=1, relation] of available) {
        const upperBar = key === 'bar_current_density_a_mm2' && speeds.some(s => s.details?.lower_bar_current_density_a_mm2 != null);
        const row = rows.insertRow(), labelCell=node('th', upperBar ? '上笼' + label : label);
        labelCell.scope='row'; row.append(labelCell);
        for (const speed of speeds) {
          const metric = (scope ? speed[scope] : speed)?.[key], cell = row.insertCell();
          cell.className='yd-result-value'; cell.textContent=display(metric,scale);
          const target=speed.targets?.[key];
          if (relation && Number.isFinite(target) && target > 0) {
            cell.append(node('small',(relation === 'min' ? '≥ ' : '≤ ')+display(target,scale)));
            if (Number.isFinite(metric) && (relation === 'min' ? metric<target : metric>target)) cell.classList.add('yd-fail');
          }
        }
      }
    }
    host.append(wrap);
  }

  function stagesText(speeds) {
    return (speeds || []).map(stage => [
      Number.isFinite(stage.poles) ? stage.poles+' 极' : '',
      Number.isFinite(stage.power_kw) ? display(stage.power_kw)+' kW' : '',
    ].filter(Boolean).join(' / ')).filter(Boolean).join('、');
  }
  async function loadList() {
    const view=state.view, catalog=view==='catalog', pager=state[view];
    if (!pager) return;
    const requestId=++state.listRequest, host=byId('yd-records'), status=byId('yd-list-status');
    host.replaceChildren(); byId('yd-paging').hidden=true; status.textContent='正在读取…';
    const route=catalog?'models':'calculations';
    try {
      const query=new URLSearchParams({q:pager.q,limit:pageSize,offset:pager.offset});
      const data=await request('/'+route+'?'+query);
      if (requestId!==state.listRequest) return;
      if (!data.items.length) {
        if (pager.offset && data.total) {pager.offset=0; await loadList(); return;}
        status.textContent=pager.q?'没有匹配记录。':catalog?'暂无双速型号。':'暂无计算记录。';
        return;
      }
      const {wrap, rows}=table(catalog ? ['型号','工况','操作'] : ['设计名称','计算时间','作者','操作']);
      for (const item of data.items) {
        const row=rows.insertRow();
        row.insertCell().textContent=item.name;
        if (catalog) {
          const stage=row.insertCell(); stage.textContent=stagesText(item.speeds) || '—';
          if (item.issue) stage.append(node('p',item.issue));
        } else {
          row.insertCell().textContent=time(item.created_at); row.insertCell().textContent=item.author||'—';
        }
        const choose=node('button',catalog?'载入':'打开'); choose.type='button';
        choose.addEventListener('click', () => run(async () => {
          if (!mayReplace()) return;
          const detail=await request('/'+route+'/'+encodeURIComponent(item.id));
          if (state.view===view) loadDesign(detail,catalog ? '型号库 · '+item.name : '计算记录',catalog ? null : detail);
        }));
        row.insertCell().append(choose);
      }
      host.append(wrap); status.textContent=''; byId('yd-paging').hidden=false;
      byId('yd-page-count').textContent='共 '+data.total+' 条 · 第 '+(Math.floor(pager.offset/pageSize)+1)+' 页';
      byId('yd-prev').disabled=!pager.offset; byId('yd-next').disabled=pager.offset+data.items.length>=data.total;
    } catch (error) {if(requestId===state.listRequest)status.textContent=error.message;}
  }

  byId('yd-example').addEventListener('click', () => run(async () => {
    if (mayReplace()) loadDesign(await request('/example'),'示例型号');
  }));
  byId('yd-name').addEventListener('input',event=>{event.target.removeAttribute('aria-invalid');dirty();});
  byId('yd-param-search').addEventListener('input',renderFields);
  byId('yd-form').addEventListener('submit', event => {
    event.preventDefault();
    if (!canCalculate()) return;
    run(async () => {
      const parameters=validatedParameters();
      message('正在计算各工况…');
      const payload={parameters};
      if (state.baseModelId) {
        payload.base_model_id=state.baseModelId;
        if (state.basePackageId) payload.base_package_id=state.basePackageId;
      }
      const record=await request('/calculate',payload);
      state.record=record; state.changed=false; renderResult(record); message('计算完成，已保存记录。');
    });
  });
  byId('yd-import').addEventListener('click',()=>byId('yd-file').click());
  byId('yd-file').addEventListener('change',event=>run(async()=>{
    const input=event.target, file=input.files[0]; input.value='';
    if (!file || !mayReplace()) return;
    if (file.size>64000) throw new Error('YD 参数文件不能超过 64 KB。');
    const name=file.name.replace(/\.[^./]+$/,'') || file.name;
    const design=await request('/import-input',{name,text:await file.text()});
    loadDesign(design,'导入 · '+file.name);
  }));
  byId('yd-export').addEventListener('click',()=>run(async()=>{
    const parameters=validatedParameters(), text=await request('/export-input',{parameters},true);
    const url=URL.createObjectURL(new Blob([text],{type:'text/plain'})), link=node('a');
    link.download=(parameters.name || '双速电机').replace(/\.in$/i,'').replace(/[<>:"/\\|?*]/g,'_')+'.IN';
    link.href=url; link.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
  }));
  byId('yd-list-search').addEventListener('submit',event=>{
    event.preventDefault(); const pager=state[state.view];
    pager.q=byId('yd-query').value.trim(); pager.offset=0; loadList();
  });
  byId('yd-prev').addEventListener('click',()=>{state[state.view].offset=Math.max(0,state[state.view].offset-pageSize);loadList();});
  byId('yd-next').addEventListener('click',()=>{state[state.view].offset+=pageSize;loadList();});
  window.addEventListener('hashchange',()=>navigate(viewFromHash(),false));
  window.addEventListener('beforeunload',event=>{if(state.changed){event.preventDefault();event.returnValue='';}});
  async function start() {
    await window.DCSJAuth.ready;
    window.DCSJAuth.beforeLogout=()=>{
      if (state.busy) {message('请等待当前操作完成后退出登录。'); return false;}
      if (state.changed && !window.confirm('当前设计参数尚未保存，退出登录？')) return false;
      state.changed=false;
      return true;
    };
    const resource=byId('yd-resource');
    try {
      [state.schema,state.resources]=await Promise.all([request('/schema'),request('/status')]);
      if (!state.resources.available || !state.resources.engine_available) {
        resource.hidden=false; resource.textContent=state.resources.message || '双速资源尚未就绪。';
      }
      navigate(viewFromHash(),false);
    } catch (error) {navigate(viewFromHash(),false);message(error.message,true);}
    syncControls();
  }
  start().catch(error=>message(error.message,true));
})();
