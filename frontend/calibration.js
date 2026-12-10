'use strict';

window.Calibration = (() => {
  function element(tag, content, className) {
    const node = document.createElement(tag);
    if (content != null) node.textContent = content;
    if (className) node.className = className;
    return node;
  }

  function button(label, action) {
    const node = element('button', label);
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  }

  function field(label, input) {
    const node = element('label', null, 'cal-field');
    node.append(element('span', label), input);
    return node;
  }

  function number(value) {
    return Number.isFinite(value) ? value.toLocaleString('zh-CN', {maximumFractionDigits: 5}) : '—';
  }

  function metricName(metric) {
    return metric.label + (metric.unit && metric.unit !== '—' ? ' / ' + metric.unit : '');
  }

  function table(labels) {
    const wrap = element('div', null, 'cal-table-wrap');
    const grid = element('table'), head = grid.createTHead().insertRow(), body = grid.createTBody();
    for (const label of labels) head.append(element('th', label));
    wrap.append(grid);
    return {wrap, row(values) {
      const row = body.insertRow();
      for (const value of values) {
        const cell = row.insertCell();
        if (value instanceof Node) cell.append(value);
        else cell.textContent = value;
      }
    }};
  }

  function localDate() {
    const date = new Date();
    return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'), String(date.getDate()).padStart(2, '0')].join('-');
  }

  function details(label, contents) {
    const section = element('details', null, 'cal-record');
    section.append(element('summary', label), contents);
    return section;
  }

  function trialMaximum(key, conditions) {
    if (key === 'efficiency_pct') return 100;
    if (key === 'power_factor') return 1;
    if (key === 'speed_rpm' && conditions.poles > 0 && conditions.frequency_hz > 0) {
      return 120 * conditions.frequency_hz / conditions.poles;
    }
    return null;
  }

  function trialMeasurement(metric, predicted, conditions) {
    const input = element('input'), delta = element('span', '—', 'cal-entry-delta');
    input.type = 'number'; input.step = 'any'; input.name = metric.key;
    input.inputMode = 'decimal';
    input.min = '0'; input.disabled = !Number.isFinite(predicted);
    const max = trialMaximum(metric.key, conditions);
    if (max !== null) input.max = String(max);
    input.placeholder = input.disabled ? '无计算值' : ({efficiency_pct: '如 89.5', power_factor: '如 0.85'}[metric.key] || '选填');
    delta.dataset.deltaFor = metric.key;
    delta.id = 'cal-delta-' + metric.key;
    input.setAttribute('aria-label', '实测' + metricName(metric));
    input.setAttribute('aria-describedby', delta.id);
    function rangeError(value) {
      if (!Number.isFinite(value)) return '请输入有效数字';
      if (value > 0 && (max === null || value <= max)) return '';
      const unit = metric.unit === '%' ? '%' : (metric.unit && metric.unit !== '—' ? ' ' + metric.unit : '');
      return max === null ? '须大于 0' : '须大于 0 且不超过 ' + number(max) + unit;
    }
    function update() {
      const value = input.valueAsNumber;
      const error = input.validity.badInput ? '请输入有效数字' : (input.value === '' ? '' : rangeError(value));
      input.setCustomValidity(error);
      input.setAttribute('aria-invalid', String(Boolean(error)));
      delta.classList.toggle('cal-entry-invalid', Boolean(error));
      if (error || input.value === '') delta.textContent = error || '—';
      else {
        const diff = value - predicted;
        const unit = metric.delta_unit === '百分点' ? ' 个百分点' : (metric.delta_unit && metric.delta_unit !== '—' ? ' ' + metric.delta_unit : '');
        delta.textContent = (diff > 0 ? '+' : '') + number(diff) + unit;
      }
    }
    input.addEventListener('input', update);
    return {input, delta, update, rangeError, metric};
  }

  function pasteTrialMeasurements(text, entries) {
    if (text.length > 4096) throw new Error('粘贴内容过长，请只选取实测值。');
    // Excel may append a line terminator to a copied range. Interior empty cells keep their positions.
    const lines = text.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n');
    if (lines.length > 1 && lines.some(line => line.includes('\t'))) {
      throw new Error('请选择单行或单列实测值。');
    }
    const cells = lines.length === 1 ? lines[0].split('\t') : lines;
    if (cells.length > entries.length) throw new Error('粘贴数据超出当前行之后可填的指标数。');
    const changes = [];
    for (const [i, cell] of cells.entries()) {
      let valueText = cell.trim().normalize('NFKC');
      if (!valueText) continue;
      const {input, metric, rangeError} = entries[i];
      if (input.disabled) throw new Error(metric.label + '缺少计算值。');
      if (metric.unit && metric.unit !== '—' && valueText.endsWith(metric.unit)) {
        valueText = valueText.slice(0, -metric.unit.length).trimEnd();
      }
      if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(valueText)) {
        throw new Error(metric.label + '的数字或单位无效。');
      }
      const value = Number(valueText), error = rangeError(value);
      if (error) throw new Error(metric.label + '：' + error);
      changes.push([input, value]);
    }
    // Apply only after every destination cell passes validation.
    for (const [input, value] of changes) {
      input.value = String(value);
      input.dispatchEvent(new Event('input', {bubbles:true}));
    }
  }

  function setTrialNext(form, review) {
    const next = form.querySelector('[data-trial-next]');
    next.dataset.trialNext = review ? 'apply' : 'profiles';
    next.textContent = review ? '保存并查看复核' : '保存并生成标定';
  }

  function testPanel(data, save) {
    const panel = element('div', null, 'cal-entry');
    if (!data.metrics.length) {
      panel.append(element('p', '这条计算记录缺少可比的预测指标。', 'cal-empty'));
      return panel;
    }
    const form = element('form'), fields = element('div', null, 'cal-fields');
    const sample = element('input'), date = element('input'), conditions = element('input'), notes = element('input');
    sample.required = date.required = true; sample.maxLength = 120;
    conditions.maxLength = 500; notes.maxLength = 1000;
    sample.name = 'sample'; date.name = 'tested_on'; date.type = 'date'; date.value = localDate();
    sample.placeholder = '样机或试验件编号';
    conditions.name = 'conditions'; notes.name = 'notes';
    conditions.placeholder = '如温升、环境温度'; notes.placeholder = '报告号或说明';
    fields.append(field('样机编号', sample), field('试验日期', date));
    const recentSamples = [...new Set(data.tests.map(test => test.sample).filter(Boolean))];
    if (recentSamples.length) {
      const list = element('datalist'); list.id = 'cal-entry-samples';
      for (const value of recentSamples) list.append(new Option(value, value));
      sample.setAttribute('list', list.id);
      fields.append(list);
    }
    const optional = element('details', null, 'cal-entry-options'), extra = element('div', null, 'cal-fields');
    extra.append(field('试验条件', conditions), field('报告号 / 备注', notes));
    optional.append(element('summary', '试验条件与备注（选填）'), extra);

    const grid = table(['指标 / 单位', '原始计算', '实测值', '实测 − 计算']);
    grid.wrap.classList.add('cal-entry-grid');
    const entries = data.metrics.map(m => {
      const entry = trialMeasurement(m, data.predicted[m.key], data.conditions);
      grid.row([metricName(m), number(data.predicted[m.key]), entry.input, entry.delta]);
      return entry;
    });
    const confirm = element('input'); confirm.type = 'checkbox'; confirm.required = true;
    confirm.name = 'rated_conditions_confirmed';
    const acknowledgement = element('label', null, 'cal-choice');
    acknowledgement.append(confirm, '已核对额定电源及试验工况。效率、功率因数和转速取额定输出点，起动和最大转矩项目填额定基准的倍数。');
    const missing = element('p', '', 'cal-error cal-entry-missing');
    missing.setAttribute('aria-live', 'polite');
    grid.wrap.addEventListener('input', () => { missing.textContent = ''; });
    const pasteHint = element('p', '可从当前格粘贴 Excel 的一行或一列实测值，空白格保留原值。', 'cal-paste-hint');
    grid.wrap.addEventListener('paste', event => {
      const start = entries.findIndex(entry => entry.input === event.target);
      if (start < 0 || !event.clipboardData) return;
      event.preventDefault();
      try {
        pasteTrialMeasurements(event.clipboardData.getData('text/plain'), entries.slice(start));
        missing.textContent = '';
      } catch (error) {
        missing.textContent = error.message;
      }
    });
    const enabled = entries.filter(e => !e.input.disabled);
    enabled.forEach(({input, update}, i) => {
      input.addEventListener('keydown', event => {
        if (event.key !== 'Enter' || event.isComposing) return;
        event.preventDefault();
        update();
        if (!input.reportValidity()) return;
        const next = event.shiftKey ? enabled[i-1]?.input || date : enabled[i+1]?.input || confirm;
        next.focus();
        if (next.type === 'number') next.select();
      });
    });

    const actions = element('div', null, 'cal-entry-actions');
    const submit = element('button', '保存试验数据');
    const advance = element('button', '', 'cal-primary');
    advance.dataset.trialNext = '';
    submit.type = advance.type = 'submit';
    actions.append(submit, advance);
    form.append(fields, grid.wrap, missing, pasteHint, optional, acknowledgement, actions);
    setTrialNext(form, data.applications.length > 0);
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!sample.value.trim()) {
        sample.setCustomValidity('请填写样机编号'); sample.reportValidity(); return;
      }
      const measured = {};
      for (const entry of enabled) {
        entry.update();
        if (!entry.input.reportValidity()) return;
        if (entry.input.value !== '') measured[entry.input.name] = entry.input.valueAsNumber;
      }
      if (!Object.keys(measured).length) {
        missing.textContent = '请至少填写一项实测值。';
        enabled[0]?.input.focus();
        return;
      }
      const view = event.submitter === advance ? advance.dataset.trialNext : 'tests';
      save('/tests', () => ({
        sample: sample.value.trim(), rated_conditions_confirmed: confirm.checked, tested_on: date.value,
        conditions: conditions.value.trim(), notes: notes.value.trim(), measured,
      }), view, '试验已保存。');
    });
    sample.addEventListener('input', () => sample.setCustomValidity(''));
    panel.append(form, element('h3', '本次计算的试验记录（' + data.tests.length + '）'));
    for (const test of data.tests) {
      const content = element('div'), result = table(['指标 / 单位', '计算值', '实测值', '实测 − 计算']);
      for (const row of test.rows) {
        const m = row;
        result.row([metricName(m), number(row.predicted), number(row.measured), number(row.delta) + (m.delta_unit === '百分点' ? ' 个百分点' : '')]);
      }
      content.append(result.wrap);
      if (test.conditions || test.notes) content.append(element('p', [test.conditions,test.notes].filter(Boolean).join(' · ')));
      const entry = details([test.sample, test.tested_on, test.author].join(' · '), content);
      entry.open = test === data.tests[0];
      panel.append(entry);
    }
    return panel;
  }

  function offsetText(value, unit) {
    const sign = value > 0 && number(value) !== '0' ? '+' : '';
    return sign + number(value) + (unit && unit !== '—' ? ' ' + unit : '');
  }

  function fitPreview(trials) {
    const values = new Map();
    for (const trial of trials) {
      for (const row of trial.rows) {
        if (!Number.isFinite(row.delta)) continue;
        if (!values.has(row.key)) values.set(row.key, {metric:row, differences:[]});
        values.get(row.key).differences.push(row.delta);
      }
    }
    if (!values.size) return element('p', '选择试验后可预览各指标的修正量。', 'cal-empty');
    const grid = table(['指标', '原始计算', '平均修正量', '样本数']);
    for (const {metric, differences} of values.values()) {
      const mean = differences.reduce((sum, delta) => sum + delta / differences.length, 0);
      grid.row([metricName(metric), number(metric.predicted), offsetText(mean, metric.delta_unit), String(differences.length)]);
    }
    return grid.wrap;
  }

  function profilePanel(data, save, preferredTest, go) {
    const panel = element('div', null, 'cal-fit-panel');
    if (!data.tests.length) {
      panel.append(element('p', '当前计算还没有试验记录。', 'cal-empty'));
      if (go) panel.append(button('录入试验', () => go('tests')));
      return panel;
    }
    const form = element('form'), name = element('input'), list = element('div', null, 'cal-samples');
    name.name = 'name'; name.maxLength = 120;
    const count = element('strong'), preview = element('div', null, 'cal-fit-preview');
    count.setAttribute('role','status');
    const items = data.tests.map(test => {
      const input = element('input'); input.type = 'checkbox'; input.value = test.id; input.name = 'test_id';
      input.checked = test.id === preferredTest;
      const label = element('label', null, 'cal-choice cal-sample');
      const spec = element('span', test.sample);
      spec.append(element('small', [test.tested_on, test.author, test.rows.map(row => row.label).join('、')].filter(Boolean).join(' · ')));
      label.append(input, spec);
      const values = test.rows.map(row => row.label + ' ' + number(row.measured) + (row.unit !== '—' ? ' ' + row.unit : ''));
      label.title = [test.conditions, test.notes, ...values].filter(Boolean).join(' · ');
      list.append(label);
      return {test, input};
    });
    const chosen = () => items.filter(item => item.input.checked).map(item => item.test);
    const suggestedName = trials => {
      const suffix = trials.length > 1 ? ' 等 ' + trials.length + ' 条标定' : '标定';
      return trials[0].sample.slice(0, 120 - suffix.length) + suffix;
    };
    const limit = 100;
    const selectAll = button(items.length > limit ? '选最近 100 条' : '全选', () => {
      items.forEach(({input}, index) => { input.checked = index < limit; });
      items[0].input.dispatchEvent(new Event('change', {bubbles:true}));
    });
    const clear = button('清空选择', () => {
      items.forEach(({input}) => { input.checked = false; });
      items[0].input.dispatchEvent(new Event('change', {bubbles:true}));
    });
    function update() {
      const trials = chosen();
      for (const {input} of items) input.disabled = !input.checked && trials.length >= limit;
      selectAll.disabled = items.every(({input}, index) => input.checked === (index < limit));
      clear.disabled = !trials.length;
      count.textContent = '已选 ' + trials.length + ' / ' + items.length + ' 条';
      name.placeholder = trials.length ? suggestedName(trials) : '输入方案名称';
      preview.replaceChildren(fitPreview(trials));
    }
    list.addEventListener('change', update);
    const bar = element('div', null, 'cal-fit-bar');
    bar.append(count, selectAll, clear);
    const submit = element('button', '生成标定方案', 'cal-primary'); submit.type = 'submit';
    const footer = element('div', null, 'cal-fit-actions');
    footer.append(field('方案名称（可改）', name), submit);
    form.append(bar, list, element('h3','标定预览'), preview,
      element('p','修正量取各项“实测 − 原始计算”的平均值。'), footer);
    form.addEventListener('submit', event => {
      event.preventDefault();
      save('/profiles', () => {
        const trials = chosen();
        if (!trials.length) throw new Error('请至少选择一条来源试验。');
        if (trials.length > limit) throw new Error('每个标定方案最多选择 100 条试验。');
        return {name:name.value.trim() || suggestedName(trials), test_ids:trials.map(test => test.id)};
      }, 'apply', '标定方案已生成。');
    });
    update();
    panel.append(form);
    return panel;
  }

  function targetTable(rows) {
    const grid = table(['指标 / 单位', '原始计算', '修正量', '标定预测', '样本数']);
    for (const row of rows) {
      const statusText = {missing_prediction:'缺少预测值', out_of_range:'超出有效范围'};
      const prediction = Number.isFinite(row.corrected) ? number(row.corrected) : statusText[row.status] || '—';
      grid.row([metricName(row), number(row.predicted), offsetText(row.offset, row.delta_unit), prediction, number(row.count)]);
    }
    return grid.wrap;
  }

  function errorVerdict(before, after) {
    if (!Number.isFinite(before) || !Number.isFinite(after)) return element('span', '无法比较', 'cal-verdict');
    const raw = Math.abs(before), corrected = Math.abs(after);
    const change = number(raw) === number(corrected) ? '持平' : corrected < raw ? '改善' : '变差';
    const verdict = element('span', change, 'cal-verdict');
    if (change === '改善') verdict.classList.add('cal-improved');
    if (change === '变差') verdict.classList.add('cal-worsened');
    return verdict;
  }

  function checkTable(check) {
    if (!check.rows.length) return element('p', '此次试验与标定方案没有共同指标。');
    const columns = ['指标 / 单位', '实测值', '原始误差', '标定后误差'];
    if (!check.training) columns.push('误差变化');
    const comparison = table(columns);
    for (const row of check.rows) {
      const cells = [metricName(row), number(row.measured), number(row.delta), number(row.corrected_delta)];
      if (!check.training) cells.push(errorVerdict(row.delta, row.corrected_delta));
      comparison.row(cells);
    }
    return comparison.wrap;
  }

  function applicationRecord(data, application) {
    const content = element('div');
    content.append(element('p', '来源计算 ' + application.source_calculation_id.slice(0,8) + ' · ' + application.test_ids.length + ' 条试验'),
      targetTable(application.rows));
    const retests = application.checks.filter(check => !check.training);
    if (!retests.length) content.append(element('p', '待录入复测数据。', 'cal-empty'));
    for (const [index, check] of retests.entries()) {
      const record = details([check.sample, check.tested_on, '复测试验'].filter(Boolean).join(' · '), checkTable(check));
      record.open = index === 0;
      content.append(record);
    }
    const fitted = application.checks.filter(check => check.training);
    if (fitted.length) {
      const samples = element('div');
      for (const check of fitted) {
        samples.append(element('h4', [check.sample, check.tested_on].filter(Boolean).join(' · ')), checkTable(check));
      }
      content.append(details('参与拟合的试验（' + fitted.length + '）', samples));
    }
    if (application.checks.length) content.append(element('p', '误差 = 实测 − 预测，效率误差用百分点。改善与变差按绝对误差比较。'));
    const section = details([application.profile_name, application.author, application.fitted_to_target ? '来源计算' : '跨快照应用'].join(' · '), content);
    section.dataset.profileId = application.profile_id;
    section.open = application === data.applications[0];
    return section;
  }

  function applicationPanel(data, save, preferredProfile, go) {
    const panel = element('div', null, 'cal-apply-panel');
    if (data.profiles.length) {
      const form = element('form'), select = element('select'), submit = element('button', '应用到当前快照', 'cal-primary');
      select.name = 'profile_id'; select.required = true;
      select.append(new Option('选择标定方案', ''));
      for (const profile of data.profiles) {
        const source = profile.calculation_id === data.calculation_id ? '本快照' : '来源 ' + profile.calculation_id.slice(0, 8);
        select.append(new Option([profile.name, source, profile.author, profile.id.slice(0, 8)].join(' · '), profile.id));
      }
      select.value = preferredProfile || data.applications[0]?.profile_id || (data.profiles.length === 1 ? data.profiles[0].id : '');
      const description = element('p'), preview = element('div', null, 'cal-target-preview');
      const used = new Set(data.applications.map(item => item.profile_id));
      const selectProfile = () => {
        const profile = data.profiles.find(item => item.id === select.value);
        preview.replaceChildren();
        submit.disabled = !profile || used.has(select.value);
        submit.hidden = used.has(select.value);
        if (!profile) { description.textContent = ''; return; }
        const rows = profile.preview_rows || Object.entries(profile.coefficients).map(([key, term]) => {
          const metric = data.metrics.find(item => item.key === key) || {key, label:key};
          return {...metric, ...term, predicted:data.predicted[key]};
        });
        const canApply = profile.preview_rows ? rows.some(row => Number.isFinite(row.corrected)) : rows.some(row => Number.isFinite(row.predicted));
        if (!canApply) submit.disabled = true;
        const state = used.has(profile.id) ? '已应用到本快照' : !canApply ? '当前快照没有有效的标定预测' : '应用前预览';
        description.textContent = state + ' · 来源试验 ' + profile.test_ids.length + ' 条';
        if (used.has(profile.id)) {
          preview.append(button('查看标定结果', () => {
            const record = [...panel.querySelectorAll('details[data-profile-id]')].find(node => node.dataset.profileId === profile.id);
            if (record) {
              record.open = true;
              record.querySelector('summary').focus();
              record.scrollIntoView?.({block:'nearest'});
            }
          }));
        } else preview.append(targetTable(rows));
      };
      select.onchange = selectProfile; selectProfile();
      submit.type = 'submit';
      form.append(field('可用标定方案', select), description, preview, submit);
      form.addEventListener('submit', event => {
        event.preventDefault();
        if (!submit.disabled) save('/applications', () => ({profile_id: select.value}), 'apply', '已保存标定预测。');
      });
      panel.append(form);
    } else {
      panel.append(element('p', '当前型号和额定工况还没有标定方案。', 'cal-empty'));
      if (go) panel.append(button(data.tests.length ? '选择试验生成方案' : '录入试验', () => go(data.tests.length ? 'profiles' : 'tests')));
    }
    if (data.applications.length) {
      const heading = element('div', null, 'cal-fit-bar');
      heading.append(element('h3', '本次计算的标定结果（' + data.applications.length + '）'));
      if (go) heading.append(button('录入复测', () => go('tests')));
      panel.append(heading);
      const selected = data.applications.find(application => application.profile_id === preferredProfile) || data.applications[0];
      for (const application of data.applications) {
        const record = applicationRecord(data, application);
        record.open = application === selected;
        panel.append(record);
      }
    }
    return panel;
  }

  async function request(path, payload) {
    const options = payload ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)} : {};
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) {
      const detail = result.detail;
      const validation = Array.isArray(detail) ? detail.map(item => [item.field || item.loc?.slice(1).join('.'), item.message || item.msg].filter(Boolean).join(' ')).join('\n') : '';
      throw new Error(typeof detail === 'string' ? detail : validation || '试验标定请求失败。');
    }
    return result;
  }

  // Snapshot form state including unchecked boxes. Prefilled dates and proposed samples
  // are the baseline, so opening the dialog alone never creates an unsaved draft.
  function formState(form) {
    return Array.from(form?.querySelectorAll('input[name]') || [], input =>
      [input.name, input.type === 'checkbox' ? input.checked : input.value, input.validity.badInput]);
  }

  function open(module, id, designName) {
    if (!id || document.querySelector('#calibration-dialog')) return;
    const path = '/api/v1/calibration/' + encodeURIComponent(module) + '/calculations/' + encodeURIComponent(id);
    const dialog = element('dialog', null, 'cal-dialog'), header = element('header'), title = element('h2', '试验标定');
    dialog.id = 'calibration-dialog'; title.id = 'calibration-title';
    dialog.setAttribute('aria-labelledby', title.id);
    const close = button('关闭', () => { if (mayClose()) dialog.close(); });
    header.append(title, close);
    const caption = element('p', [designName, '计算记录 ' + id.slice(0, 8)].filter(Boolean).join(' · '));
    const status = element('p', '', 'cal-status');
    status.setAttribute('role', 'status');
    const controls = element('fieldset'), body = element('div');
    controls.append(body);
    const retry = button('重新读取', () => load());
    retry.hidden = true;
    dialog.append(header, caption, status, retry, controls);
    document.body.append(dialog);

    let saving = false, loading = false, nextView, savedAction = '', savedMessage = '', savedId;
    const forms = new Map(), baseline = new Map();

    function dirty(key) {
      return forms.has(key) && savedAction !== '/' + key &&
        JSON.stringify(formState(forms.get(key))) !== baseline.get(key);
    }
    function hasDraft() { return dirty('tests') || dirty('profiles'); }
    function mayClose() {
      return !saving && (!hasDraft() || window.confirm('放弃尚未保存的试验录入或标定选择，并关闭窗口？'));
    }
    function beforeUnload(event) {
      if (saving || hasDraft()) { event.preventDefault(); event.returnValue = ''; }
    }
    window.addEventListener('beforeunload', beforeUnload);
    dialog.addEventListener('cancel', event => { if (!mayClose()) event.preventDefault(); });
    dialog.addEventListener('close', () => {
      window.removeEventListener('beforeunload', beforeUnload);
      dialog.remove();
    });
    function message(text, error = false) {
      status.textContent = text;
      status.classList.toggle('cal-error', error);
    }
    async function save(suffix, payload, view, success) {
      if (saving || loading || savedAction) return;
      saving = controls.disabled = close.disabled = true;
      try {
        const draft = payload();
        message('正在保存…');
        const saved = await request(path + suffix, draft);
        nextView = view; savedAction = suffix; savedId = saved.id; savedMessage = success;
        await load();
      } catch (e) { message(e.message, true); }
      finally { saving = close.disabled = false; controls.disabled = Boolean(savedAction); }
    }
    function render(data) {
      const c = data.conditions;
      const ratings = element('p', [c.model, Number.isFinite(c.power_kw) && number(c.power_kw)+' kW',
        Number.isFinite(c.line_voltage_v) && '线电压 '+number(c.line_voltage_v)+' V',
        Number.isFinite(c.frequency_hz) && number(c.frequency_hz)+' Hz', Number.isFinite(c.poles) && c.poles+' 极', c.connection].filter(Boolean).join(' · '), 'cal-ratings');
      const nav = element('div', null, 'cal-nav');
      nav.setAttribute('role','group'); nav.setAttribute('aria-label','试验标定步骤');

      // A successful write refreshes the other steps too. Keep the actual trial
      // form so a half-typed numeric input, keyboard order and pasted notes survive.
      const trial = testPanel(data, save);
      const freshTrial = trial.querySelector('form');
      if (freshTrial && dirty('tests')) {
        const previous = forms.get('tests');
        setTrialNext(previous, data.applications.length > 0);
        freshTrial.replaceWith(previous);
      } else {
        forms.set('tests', freshTrial);
        baseline.set('tests', JSON.stringify(formState(freshTrial)));
      }
      const newTrialId = savedAction === '/tests' && nextView === 'profiles' ? savedId : undefined;
      const fit = profilePanel(data, save, newTrialId, activate);
      const fitForm = fit.querySelector('form');
      const fitBaseline = JSON.stringify(formState(fitForm));
      if (fitForm && dirty('profiles')) {
        const old = forms.get('profiles');
        fitForm.elements.namedItem('name').value = old.elements.namedItem('name').value;
        const selected = new Set(Array.from(old.querySelectorAll('[name=test_id]:checked'), input => input.value));
        if (newTrialId && selected.size < 100) selected.add(newTrialId);
        const boxes = fitForm.querySelectorAll('[name=test_id]');
        for (const box of boxes) box.checked = selected.has(box.value);
        boxes[0]?.dispatchEvent(new Event('change', {bubbles:true}));
      }
      forms.set('profiles', fitForm); baseline.set('profiles', fitBaseline);

      const preferredProfile = savedAction === '/profiles' ? savedId :
        (savedAction === '/applications' ? data.applications.find(a => a.id === savedId)?.profile_id :
         body.querySelector('[name=profile_id]')?.value);
      const pages = [
        ['tests', '试验数据', trial],
        ['profiles', '生成标定', fit],
        ['apply', '应用与复核', applicationPanel(data, save, preferredProfile, activate)],
      ];
      function activate(key, focus = true) {
        for (const [page,,panel] of pages) {
          panel.hidden = page !== key;
          nav.querySelector('[data-page="'+page+'"]').setAttribute('aria-pressed', String(page === key));
        }
        controls.scrollTop = 0;
        if (focus) nav.querySelector('[data-page="'+key+'"]').focus({preventScroll:true});
      }
      for (const [key, label] of pages) {
        const tab = button(label, () => activate(key));
        tab.dataset.page = key; nav.append(tab);
      }
      body.replaceChildren(ratings, nav, ...pages.map(item => item[2]));
      const used = data.applications.length > 0;
      const available = data.profiles.some(p => !p.preview_rows || p.preview_rows.some(row => Number.isFinite(row.corrected)));
      activate(nextView || (used || (!data.tests.length && available) ? 'apply' : 'tests'), false);
    }
    async function load() {
      if (loading) return;
      loading = true; retry.hidden = true; controls.hidden = true;
      message(savedMessage || '正在读取试验记录…');
      try {
        const data = await request(path);
        if (!dialog.isConnected) return;
        render(data);
        message(savedMessage);
        savedMessage = savedAction = ''; savedId = undefined;
        controls.hidden = controls.disabled = false;
        if (nextView) {
          controls.scrollTop = 0;
          const first = body.querySelector(nextView === 'tests' ? '[name=sample]' : '[data-page][aria-pressed=true]');
          first?.focus({preventScroll:true});
        }
      } catch (e) {
        if (!dialog.isConnected) return;
        message([savedMessage, '读取标定记录失败。', e.message].filter(Boolean).join(' '), true);
        retry.hidden = false;
      } finally { loading = false; }
    }
    dialog.showModal();
    load();
  }

  return {open};
})();
