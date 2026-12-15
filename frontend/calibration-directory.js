'use strict';

window.CalibrationDirectory = (() => {
  const views = {
    tests: {label: '试验记录', placeholder: '样机、型号、试验项目或录入人', empty: '暂无试验记录。点击「录入试验」选择关联的计算记录。'},
    profiles: {label: '标定方案', placeholder: '方案、型号或创建人', empty: '暂无标定方案。可在试验记录中选择「用于标定」。'},
    applications: {label: '应用复核', placeholder: '方案、型号或操作人', empty: '暂无应用记录。已应用的标定方案会在这里显示复核结果。'},
    calculations: {label: '选择关联的计算记录', placeholder: '计算名称、型号或记录 ID', empty: '暂无可选计算记录。请先在设计工作台完成一次计算。'}
  };

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function action(label, click, className) {
    const button = element('button', label, className);
    button.type = 'button';
    button.addEventListener('click', click);
    return button;
  }

  function timestamp(value) {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date.toLocaleString('zh-CN', {year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false}) : value;
  }

  function lines(primary, secondary) {
    const block = element('div', null, 'cal-dir-lines');
    block.append(element('span', primary || '—'));
    if (secondary) block.append(element('small', secondary));
    return block;
  }

  function calculationReference(id, name, model, archived) {
    const reference = [archived ? '已归档' : '', model && name && name !== model ? name : '', id?.slice(0, 8)].filter(Boolean).join(' · ');
    const block = lines(model || name, reference);
    if (id) block.title = id;
    return block;
  }

  function mount(host, module) {
    const pageSize = 30;
    const filters = Object.fromEntries(Object.keys(views).map(key => [key, {q:'', offset:0}]));
    let kind = 'tests', returnTo = 'tests', targetProfile = null, sequence = 0, timer, composing = false;
    host.classList.add('cal-directory');
    const toolbar = element('div', null, 'cal-dir-toolbar');
    const tabs = element('div', null, 'cal-dir-tabs');
    tabs.setAttribute('role', 'group');
    tabs.setAttribute('aria-label', '记录类别');
    const tabKeys = ['tests', 'profiles', 'applications'];
    for (const key of tabKeys) {
      const tab = action(views[key].label, () => { if (key !== kind) switchTo(key); });
      tab.dataset.kind = key;
      tabs.append(tab);
    }
    const start = action('录入试验', () => pickCalculation(), 'cal-dir-primary');
    const title = element('h2', views.calculations.label);
    const back = action('返回目录', () => {
      switchTo(returnTo);
      if (targetProfile) tabs.querySelector('[data-kind=profiles]').focus();
      else start.focus();
      targetProfile = null;
    });
    toolbar.append(tabs, start, title, back);

    const form = element('form', null, 'cal-dir-search');
    form.setAttribute('role', 'search');
    const search = element('input');
    search.type = 'search'; search.maxLength = 120;
    const submit = element('button', '搜索');
    submit.type = 'submit';
    form.append(search, submit);
    form.addEventListener('submit', event => { event.preventDefault(); if (!composing) runSearch(); });
    search.addEventListener('compositionstart', () => { composing = true; clearTimeout(timer); });
    search.addEventListener('compositionend', () => { composing = false; scheduleSearch(); });
    search.addEventListener('input', () => { if (!composing) scheduleSearch(); });

    const status = element('p', null, 'cal-dir-status');
    status.setAttribute('role', 'status');
    const retry = action('重新读取', () => refresh(), 'cal-dir-retry');
    const scroll = element('div', null, 'cal-dir-scroll');
    const table = element('table');
    scroll.append(table);
    const pager = element('div', null, 'cal-dir-pager');
    const count = element('span');
    const prev = action('上一页', () => { filters[kind].offset = Math.max(0, filters[kind].offset - pageSize); refresh(); });
    const next = action('下一页', () => { filters[kind].offset += pageSize; refresh(); });
    pager.append(count, prev, next);
    host.replaceChildren(toolbar, form, status, retry, scroll, pager);

    function configure() {
      const picking = kind === 'calculations';
      tabs.hidden = start.hidden = picking;
      title.hidden = back.hidden = !picking;
      title.textContent = picking && targetProfile ? '选择目标计算 · ' + targetProfile.name : views.calculations.label;
      for (const tab of tabs.children) tab.setAttribute('aria-pressed', String(tab.dataset.kind === kind));
      search.value = filters[kind].q;
      search.placeholder = views[kind].placeholder;
      search.setAttribute('aria-label', '搜索' + (picking ? '计算记录' : views[kind].label));
      table.setAttribute('aria-label', views[kind].label);
    }

    function switchTo(key, reset = false) {
      clearTimeout(timer);
      if (search.value.trim() !== filters[kind].q) {
        filters[kind].q = search.value.trim(); filters[kind].offset = 0;
      }
      if (reset) filters[key] = {q:'', offset:0};
      kind = key; configure(); refresh();
    }

    function pickCalculation(profile = null) {
      returnTo = kind;
      targetProfile = profile;
      filters.calculations = {q:'', offset:0};
      switchTo('calculations');
      search.focus();
    }

    function scheduleSearch() {
      clearTimeout(timer);
      timer = setTimeout(runSearch, 250);
    }

    function runSearch() {
      clearTimeout(timer);
      filters[kind].q = search.value.trim(); filters[kind].offset = 0;
      refresh();
    }

    function openRecord(row, options) {
      const onSaved = savedKind => {
        if (!tabKeys.includes(savedKind)) return refresh();
        targetProfile = null;
        switchTo(savedKind, true);
        tabs.querySelector('[data-kind="' + savedKind + '"]').focus();
      };
      window.Calibration.open(module, row.calculation_id, row.calculation_name, {...options, onSaved});
    }

    function rowActions(row) {
      const group = element('div', null, 'cal-dir-actions');
      if (kind === 'tests') {
        const fit = action('用于标定', () => openRecord(row, {view:'profiles', testId:row.id}));
        if (row.can_fit === false) {
          fit.disabled = true;
          fit.title = '这条试验没有同工况的可比计算值';
        }
        group.append(action('打开', () => openRecord(row, {view:'tests', testId:row.id})), fit);
      } else if (kind === 'profiles') {
        group.append(action('打开', () => openRecord(row, {view:'apply', profileId:row.id})),
          action('选择目标计算', () => pickCalculation(row)));
      } else if (kind === 'applications') {
        group.append(action('打开', () => openRecord(row, {view:'apply', profileId:row.profile_id, applicationId:row.id})));
      } else if (targetProfile) {
        group.append(action('预览标定', () => openRecord(row, {view:'apply', profileId:targetProfile.id})));
      } else {
        group.append(action('录入', () => openRecord(row, {view:'tests'})));
      }
      return group;
    }

    function renderRows(items) {
      const isTest = kind === 'tests', isPick = kind === 'calculations', isApply = kind === 'applications';
      const labels = isPick ? ['型号 / 计算记录', '功率 / kW', '频率 / Hz', '计算时间', '操作'] :
        [isTest ? '样机编号' : '标定方案', isApply ? '目标计算' : '关联计算', ...(isApply ? ['来源计算'] : []),
          isTest ? '实测指标' : '标定摘要', isTest ? '试验日期' : isApply ? '应用时间' : '创建时间',
          isTest ? '录入人' : isApply ? '操作人' : '创建人', '操作'];
      const head = element('thead'), header = head.insertRow();
      for (const label of labels) { const th = element('th', label); th.scope = 'col'; header.append(th); }
      const body = element('tbody');
      for (const item of items) {
        const row = body.insertRow();
        row.dataset.entryId = item.id;
        const calc = calculationReference(item.calculation_id, item.calculation_name, item.model, item.archived);
        const cells = isPick ? [calc, item.power_kw, item.frequency_hz, timestamp(item.created_at)] :
          [isTest ? lines(item.name, item.notes) : item.name, calc,
            ...(isApply ? [calculationReference(item.source_calculation_id, item.source_calculation_name, '')] : []),
            item.summary, isTest ? item.tested_on : timestamp(item.created_at), item.author];
        cells.push(rowActions(item));
        cells.forEach((value, index) => {
          const cell = row.insertCell();
          cell.dataset.label = labels[index];
          if (value instanceof Node) cell.append(value);
          else cell.textContent = value ?? '—';
        });
      }
      table.replaceChildren(head, body);
    }

    async function refresh() {
      clearTimeout(timer);
      if (search.value.trim() !== filters[kind].q) {
        filters[kind].q = search.value.trim(); filters[kind].offset = 0;
      }
      const current = ++sequence, {q, offset} = filters[kind];
      status.textContent = '读取中…';
      status.classList.remove('cal-dir-error');
      scroll.hidden = pager.hidden = retry.hidden = true;
      prev.disabled = next.disabled = true;
      try {
        const query = new URLSearchParams({kind, q, limit:pageSize, offset});
        if (kind === 'calculations' && targetProfile) query.set('profile_id', targetProfile.id);
        const res = await fetch('/api/v1/calibration/' + module + '/records?' + query);
        if (!res.ok) throw new Error('读取失败（HTTP ' + res.status + '）');
        const data = await res.json();
        if (current !== sequence) return;
        if (offset > 0 && offset >= data.total) {
          filters[kind].offset = Math.floor(Math.max(data.total - 1, 0) / pageSize) * pageSize;
          return refresh();
        }
        renderRows(data.items);
        scroll.hidden = pager.hidden = !data.total;
        const empty = kind === 'calculations' && targetProfile ? '暂无适用此标定方案的计算记录。' : views[kind].empty;
        status.textContent = data.total ? '' : q ? '没有匹配记录。' : empty;
        count.textContent = '共 ' + data.total + ' 条 · 第 ' + (Math.floor(offset / pageSize) + 1) + ' / ' + Math.max(1, Math.ceil(data.total / pageSize)) + ' 页';
        prev.disabled = offset === 0;
        next.disabled = offset + data.items.length >= data.total;
      } catch (err) {
        if (current !== sequence) return;
        status.textContent = err.message || '无法读取记录。';
        status.classList.add('cal-dir-error');
        retry.hidden = false;
      }
    }

    configure();
    scroll.hidden = pager.hidden = retry.hidden = true;
    return {refresh};
  }

  return {mount};
})();
