const get = id => document.getElementById(id);
const stages = ['intent', 'story', 'audit', 'cot'];
const stageNames = ['指令 Agent 正在整理玩家意图', '剧情 Agent 正在写作和匹配插画', '审核 Agent 正在检查剧情与文字'];
const issueNames = { logic: '逻辑', intent: '指令', asset: '插画', copy: '文字', format: '格式' };
let fixture;
let scene;
let history = [];

function renderLine() {
  const [location, speaker, text, next] = scene.nodes[history.at(-1)];
  const asset = fixture.assets.find(item => item.id === location || item.location === location);
  const art = get('art');
  if (asset) {
    if (art.getAttribute('src') !== asset.path) {
      art.hidden = false;
      art.src = asset.path;
    }
    art.alt = asset.description;
  } else {
    art.hidden = true;
    art.removeAttribute('src');
    art.alt = '';
  }
  get('location').textContent = asset?.location || location;
  get('location').hidden = !location;
  get('speaker').textContent = speaker;
  get('line').textContent = text;
  const options = scene.choices?.[history.at(-1)] ?? [];
  const choices = get('choices');
  choices.replaceChildren();
  choices.hidden = options.length === 0;
  for (const {label, target} of options) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.addEventListener('click', () => {
      history.push(target);
      renderLine();
      get('dialogue-line').focus({preventScroll: true});
    });
    choices.append(button);
  }
  get('counter').textContent = scene.choices
    ? '第 ' + history.length + ' 段'
    : history.length + ' / ' + Object.keys(scene.nodes).length;
  get('prev').disabled = history.length === 1;
  get('next').disabled = next === null || options.length > 0;
}

function showScene(nextScene, isSource) {
  scene = nextScene.nodes ? nextScene : {
    title: nextScene.title,
    start: '0',
    nodes: Object.fromEntries(nextScene.lines.map(({speaker, text}, index, lines) => [
      String(index), [nextScene.asset?.id || '', speaker, text, index + 1 < lines.length ? String(index + 1) : null],
    ])),
  };
  history = [scene.start];
  get('scene-title').textContent = scene.title;
  get('source').hidden = isSource;
  renderLine();
}

function showSource() {
  showScene({
    title: '原剧情',
    lines: fixture.sourceScene.lines,
    asset: fixture.assets.find(asset => asset.id === fixture.sourceScene.assetId)
  }, true);
}

function setStage(stage) {
  const current = stages.indexOf(stage);
  stages.forEach((id, index) => {
    const element = get('step-' + id);
    element.dataset.state = current < 0 ? '' : index < current ? 'done' : index === current ? 'active' : '';
    if (index === current) element.setAttribute('aria-current', 'step');
    else element.removeAttribute('aria-current');
  });
}

function showReport(result) {
  const body = get('report-body');
  body.replaceChildren();
  function add(text, tag = 'p') {
    const node = document.createElement(tag);
    node.textContent = text;
    body.append(node);
  }
  if (result.engine === 'ainovel-cli') {
    add('已提交 ' + result.chapterCount + ' 章 · ' + result.workspace);
    if (!result.reviews.length) add('此轮未生成单独的评审记录。');
    result.reviews.forEach(review => {
      add(review.file + (review.verdict ? ' · ' + review.verdict : ''), 'h3');
      if (typeof review.summary === 'string') add(review.summary);
    });
    get('report').hidden = false;
    get('report').open = false;
    return;
  }
  add('本场目标 · ' + result.intent.goal);
  result.intent.conflicts.forEach(conflict => add('设定冲突 · ' + conflict));
  result.attempts.forEach(({ attempt, issues }) => {
    add('第 ' + attempt + ' 轮 · ' + (issues.length ? '待修订' : '通过'), 'h3');
    issues.forEach(({ type, evidence, fix }) => add((issueNames[type] ?? type) + ' · ' + evidence + ' → ' + fix));
  });
  get('report').hidden = false;
  get('report').open = result.status === 'rejected';
}

async function consume(response, handler) {
  if (!response.ok) throw new Error((await response.json()).error);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const lines = buffer.split('\n');
    buffer = lines.pop();
    for (const line of lines) handler(JSON.parse(line));
  }
  if (buffer) handler(JSON.parse(buffer));
}

get('art').addEventListener('error', () => { get('art').hidden = true; });
get('prev').addEventListener('click', () => {
  if (history.length > 1) { history.pop(); renderLine(); }
});
get('next').addEventListener('click', () => {
  if (get('next').disabled) return;
  const next = scene?.nodes[history.at(-1)]?.[3];
  if (next != null) { history.push(next); renderLine(); }
});
get('source').addEventListener('click', showSource);
get('generate').addEventListener('submit', async event => {
  event.preventDefault();
  if (!fixture || get('submit').disabled) return;
  get('submit').disabled = true;
  get('report').hidden = true;
  setStage(null);
  const status = get('status');
  status.textContent = '正在启动续写…';
  let result;
  try {
    const response = await fetch('/api/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ instruction: get('instruction').value, branches: get('branches').checked })
    });
    await consume(response, message => {
      if (message.type === 'error') throw new Error(message.message);
      if (message.type === 'stage') {
        setStage(message.stage);
        status.textContent = fixture.demo
          ? (message.attempt > 1 ? '修订轮 · ' : '') + stageNames[stages.indexOf(message.stage)] + '…'
          : ({
            intent: '正在准备续写设定…',
            story: 'ainovel-cli 正在规划、写作与评审…',
            cot: 'CoT Agent 正在编排可播放的台词…',
          })[message.stage];
      }
      if (message.type === 'result') result = message.result;
    });
    if (!result) throw new Error('连接中断，没有收到完整的生成结果。');
    showReport(result);
    if (result.scene) {
      showScene(result.scene, false);
      stages.forEach(id => { get('step-' + id).dataset.state = 'done'; get('step-' + id).removeAttribute('aria-current'); });
      status.textContent = result.engine
        ? '续篇剧本已生成。'
        : '续篇已通过审核。';
    } else {
      setStage(null);
      status.textContent = '两轮后仍有待修订的问题。';
    }
  } catch (error) {
    setStage(null);
    status.textContent = error.message;
  } finally {
    get('submit').disabled = false;
  }
});

try {
  const response = await fetch('/api/fixture');
  if (!response.ok) throw new Error('无法读取测试素材。');
  fixture = await response.json();
  get('game-title').textContent = fixture.title;
  get('summary').textContent = fixture.summary;
  get('mode').textContent = fixture.demo ? '离线演示' : 'ainovel-cli · DeepSeek V4.1 Flash';
  get('step-cot').hidden = fixture.demo;
  get('branch-option').hidden = fixture.demo;
  if (fixture.demo) get('hint').textContent = '选择一条示例，体验三种预设走向。';
  fixture.examples.forEach(({ label, instruction }) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.addEventListener('click', () => { get('instruction').value = instruction; get('instruction').focus(); });
    get('examples').append(button);
  });
  showSource();
} catch (error) {
  get('status').textContent = error.message;
  get('submit').disabled = true;
}
