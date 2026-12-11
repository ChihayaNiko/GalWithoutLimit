const get = id => document.getElementById(id);
const storageKey = 'galwithoutlimit.studio.v1';

function savedState() {
  try { return JSON.parse(localStorage.getItem(storageKey)) || {}; }
  catch { return {}; }
}

export function setupStudio(fixture, loadDraft) {
  const saved = savedState();
  const fields = {};
  let draft = saved.draft;
  if (draft) draft.backgrounds ??= {};
  let selected = new Set();
  let job = saved.job;
  let busy = false;
  let generating = false;

  function snapshot() {
    return Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, input.value.trim()]));
  }

  function save() {
    try {
      localStorage.setItem(storageKey, JSON.stringify({snapshot: snapshot(), useSnapshot: get('use-snapshot').checked, draft, job}));
    } catch {
      get('snapshot-status').textContent = '浏览器无法保存工作区，请在离开前导出。';
    }
  }

  function useSnapshot(value) {
    for (const [key, input] of Object.entries(fields)) input.value = value[key] ?? '';
    get('use-snapshot').checked = true;
    get('snapshot-panel').open = true;
  }

  for (const [key, [name, limit]] of Object.entries(fixture.snapshotFields)) {
    const label = document.createElement('label');
    label.textContent = name;
    const input = document.createElement(key === 'title' || key === 'route' ? 'input' : 'textarea');
    input.maxLength = limit;
    input.value = saved.snapshot?.[key] ?? '';
    input.addEventListener('input', save);
    if (input.tagName === 'TEXTAREA') input.rows = key === 'evidence' ? 4 : 3;
    label.append(input);
    get('snapshot-fields').append(label);
    fields[key] = input;
  }
  get('use-snapshot').checked = Boolean(saved.useSnapshot);
  get('use-snapshot').addEventListener('change', save);
  get('evidence-file').addEventListener('change', async event => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      if (file.size > 64000) throw new Error('请选用当前路线的短摘录。');
      const text = '〔' + file.name + '〕\n' + await file.text();
      if (text.length > fields.evidence.maxLength) throw new Error('摘录超过 16000 字，请先缩小范围。');
      fields.evidence.value = text;
      get('snapshot-status').textContent = '已填入摘录。请核对它只包含当前路线可用信息。';
      save();
    } catch (error) { get('snapshot-status').textContent = error.message; }
    finally { event.target.value = ''; }
  });

  function refreshControls() {
    get('audit-draft').disabled = busy || generating || fixture.demo || !draft?.snapshot;
    get('rewrite-draft').disabled = busy || generating || fixture.demo || !draft?.snapshot || !selected.size;
    get('export-draft').disabled = busy || generating;
  }

  function renderDraft() {
    get('review-studio').hidden = !draft;
    if (!draft) return;
    const locationSelect = get('background-location');
    const previousLocation = locationSelect.value;
    locationSelect.replaceChildren(...[...new Set(Object.values(draft.scene.nodes).map(row => row[0]))].map(location => {
      const option = document.createElement('option');
      option.value = option.textContent = location;
      return option;
    }));
    if ([...locationSelect.options].some(option => option.value === previousLocation)) locationSelect.value = previousLocation;
    const rows = get('draft-lines');
    rows.replaceChildren();
    get('review-route').textContent = draft.snapshot
      ? draft.snapshot.route + (fixture.demo ? ' · 离线可编辑，模型审稿需配置密钥' : '')
      : '此稿未绑定结局快照。可以手动编辑及导出。';
    for (const [id, row] of Object.entries(draft.scene.nodes)) {
      const field = document.createElement('div');
      field.className = 'draft-row';
      field.dataset.node = id;
      const name = document.createElement('span');
      name.textContent = row[1] + (row[0] ? ' · ' + row[0] : '');
      const line = document.createElement('textarea');
      line.rows = 2;
      line.maxLength = 2000;
      line.setAttribute('aria-label', row[1] + '的台词');
      line.value = row[2];
      line.disabled = draft.locked.includes(id);
      line.addEventListener('change', () => {
        if (!line.value.trim()) { line.value = row[2]; return; }
        row[2] = line.value.trim();
        get('audit-issues').replaceChildren();
        save();
      });
      const controls = document.createElement('div');
      controls.className = 'studio-actions';
      const selection = document.createElement('label');
      const select = document.createElement('input');
      select.type = 'checkbox';
      select.checked = selected.has(id);
      select.disabled = line.disabled;
      select.addEventListener('change', () => {
        select.checked ? selected.add(id) : selected.delete(id);
        refreshControls();
      });
      selection.append(select, ' 选中');
      const locking = document.createElement('label');
      const lock = document.createElement('input');
      lock.type = 'checkbox';
      lock.checked = line.disabled;
      lock.addEventListener('change', () => {
        draft.locked = draft.locked.filter(node => node !== id);
        if (lock.checked) {
          draft.locked.push(id);
          selected.delete(id);
        }
        line.disabled = select.disabled = lock.checked;
        select.checked = selected.has(id);
        refreshControls();
        save();
      });
      locking.append(lock, ' 锁定');
      controls.append(selection, locking);
      field.append(name, line, controls);
      rows.append(field);
    }
    refreshControls();
  }

  function setDraft(scene, value, sampleAssets) {
    draft = {scene: structuredClone(scene), snapshot: value ? structuredClone(value) : null, sampleAssets, locked: [], backgrounds: {}};
    selected.clear();
    get('audit-issues').replaceChildren();
    get('studio-status').textContent = '';
    renderDraft();
    save();
  }

  get('case-wish').textContent = fixture.routeCase.wish;
  for (const route of fixture.routeCase.routes) {
    const card = document.createElement('article');
    const title = document.createElement('h3');
    title.textContent = route.snapshot.route;
    const lead = document.createElement('p');
    lead.textContent = route.snapshot.relationship;
    const response = document.createElement('blockquote');
    response.textContent = route.scene.nodes.ask[2];
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = '试玩并载入稿件';
    button.addEventListener('click', () => {
      if (busy) return;
      if (draft && !window.confirm('载入样片会替换当前审稿台的稿件，确定继续？')) return;
      useSnapshot(route.snapshot);
      get('instruction').value = fixture.routeCase.wish;
      setDraft(route.scene, route.snapshot, true);
      loadDraft(draft.scene, true);
      get('reader').scrollIntoView({block: 'nearest'});
    });
    card.append(title, lead, response, button);
    get('case-routes').append(card);
  }

  function previewDraft() {
    loadDraft(draft.scene, draft.sampleAssets, draft.backgrounds);
    get('reader').scrollIntoView({block: 'nearest'});
  }

  async function operation(path, extras = {}) {
    if (busy || generating) return;
    busy = true;
    get('draft-lines').inert = true;
    refreshControls();
    const status = get('studio-status');
    status.textContent = '处理中…';
    try {
      const response = await fetch('/api/' + path, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(path === 'export'
          ? {scene: draft.scene, sampleAssets: draft.sampleAssets, backgrounds: draft.backgrounds}
          : {scene: draft.scene, snapshot: draft.snapshot, ...extras}),
      });
      if (!response.ok) throw new Error((await response.json()).error);
      if (path === 'export') {
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = url;
        link.download = 'galgame-web.zip';
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        const missing = Number(response.headers.get('X-Missing-Backgrounds'));
        status.textContent = '网页试玩包已导出。' + (missing ? missing + ' 个场景未绑定背景。' : '');
        return;
      }
      const result = await response.json();
      if (path === 'rewrite') {
        draft.scene = result.scene;
        selected.clear();
        get('audit-issues').replaceChildren();
        renderDraft();
        save();
        loadDraft(draft.scene, draft.sampleAssets, draft.backgrounds);
        status.textContent = '选区已重写。';
      } else {
        const list = get('audit-issues');
        list.replaceChildren();
        result.issues.forEach(issue => {
          const item = document.createElement('li');
          item.textContent = '「' + issue.quote + '」 · ' + issue.field + '「' + issue.source + '」 · ' + issue.fix + ' ';
          const jump = document.createElement('button');
          jump.type = 'button';
          jump.textContent = '定位台词';
          jump.addEventListener('click', () => {
            const row = [...get('draft-lines').children].find(line => line.dataset.node === issue.node);
            row?.scrollIntoView({block: 'center'});
            if (row) (row.querySelector('textarea:not(:disabled)') || row.querySelector('input:not(:disabled)'))?.focus({preventScroll: true});
          });
          item.append(jump);
          list.append(item);
        });
        status.textContent = result.issues.length ? '发现 ' + result.issues.length + ' 条有出处的审稿提示。' : '本轮未找到引用可核对的冲突。';
        if (result.unverified) status.textContent += ' 已过滤 ' + result.unverified + ' 条无法核对的提示。';
      }
      status.textContent += ' ' + metricsText(result.metrics);
    } catch (error) {
      status.textContent = error.message + ' 当前稿件已保留。';
    } finally {
      busy = false;
      get('draft-lines').inert = false;
      refreshControls();
    }
  }

  get('background-file').addEventListener('change', event => {
    const input = event.target;
    const file = input.files[0];
    if (!file || !draft) return;
    const target = draft;
    const location = get('background-location').value;
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 2_000_000) {
      get('studio-status').textContent = '请选择 2 MB 以内的 JPEG、PNG 或 WebP。';
      input.value = '';
      return;
    }
    const reader = new FileReader();
    reader.addEventListener('load', () => {
      if (target !== draft) return;
      const backgrounds = {...draft.backgrounds, [location]: reader.result};
      if (JSON.stringify(backgrounds).length > 10_000_000) {
        get('studio-status').textContent = '本稿背景总量已达上限，请压缩或移除部分图片。';
        return;
      }
      draft.backgrounds = backgrounds;
      save();
      get('studio-status').textContent = '背景已绑定，可试玩当前稿查看。';
    });
    reader.addEventListener('error', () => { get('studio-status').textContent = '读取背景失败。'; });
    reader.readAsDataURL(file);
    input.value = '';
  });
  get('remove-background').addEventListener('click', () => {
    delete draft.backgrounds[get('background-location').value];
    save();
    get('studio-status').textContent = '已移除自定义背景。';
  });
  get('preview-draft').addEventListener('click', previewDraft);
  get('audit-draft').addEventListener('click', () => operation('audit'));
  get('export-draft').addEventListener('click', () => operation('export'));
  get('rewrite-form').addEventListener('submit', event => {
    event.preventDefault();
    if (get('rewrite-draft').disabled) return;
    operation('rewrite', {selected: [...selected], locked: draft.locked, instruction: get('rewrite-instruction').value});
  });
  renderDraft();
  return {
    restore() { if (draft) loadDraft(draft.scene, draft.sampleAssets, draft.backgrounds); },
    setDraft,
    getJob: () => job,
    setJob(value) { job = value; save(); },
    isBusy: () => busy,
    generationBusy(value) {
      generating = value;
      refreshControls();
      for (const button of get('case-routes').querySelectorAll('button')) button.disabled = value;
    },
    generationOptions() {
      if (!get('use-snapshot').checked) return {};
      const value = snapshot();
      for (const [key, input] of Object.entries(fields)) {
        if (!value[key]) {
          get('snapshot-panel').open = true;
          input.focus();
          throw new Error('请补齐结局快照后再生成。');
        }
      }
      return {snapshot: value, sampleAssets: fixture.routeCase.routes.some(route =>
        Object.keys(value).every(key => route.snapshot[key] === value[key]))};
    },
  };
}

export function metricsText(metrics) {
  if (!metrics) return '';
  const parts = [metrics.seconds + ' 秒'];
  if (metrics.writing) parts.push('写作累计 ' + metrics.writing.input + ' 输入 / ' + metrics.writing.output + ' 输出 token');
  if (metrics.model) parts.push('本次文本处理 ' + metrics.model.input + ' 输入 / ' + metrics.model.output + ' 输出 token');
  if (!metrics.writing && !metrics.model) parts.push('模型未返回用量');
  return parts.join(' · ');
}
