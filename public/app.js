import {metricsText, setupStudio} from '/studio.js';

const get = id => document.getElementById(id);
const stages = ['intent', 'story', 'audit', 'cot'];
const stageNames = ['指令 Agent 正在整理玩家意图', '剧情 Agent 正在写作和匹配插画', '审核 Agent 正在检查剧情与文字'];
const issueNames = { logic: '逻辑', intent: '指令', asset: '插画', copy: '文字', format: '格式' };
let fixture;
let studio;
const {showScene, setAssets, playerScene} = createPlayer(get);

function showSource() {
  setAssets(fixture.assets);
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

get('source').addEventListener('click', showSource);
function displayDraft(scene, sampleAssets, backgrounds = {}) {
  const custom = Object.entries(backgrounds).map(([id, path]) => ({id, path, description: id}));
  setAssets([...custom, ...(sampleAssets ? fixture.assets : [])]);
  showScene(scene, false);
}

async function generate(retry) {
  if (!studio || get('submit').disabled || studio.isBusy()) return;
  let request;
  try {
    request = retry ? {job: studio.getJob()} : {
      instruction: get('instruction').value, branches: get('branches').checked, ...studio.generationOptions(),
    };
  } catch (error) {
    get('status').textContent = error.message;
    return;
  }
  get('submit').disabled = true;
  get('retry').hidden = true;
  studio.generationBusy(true);
  setStage(null);
  const status = get('status');
  status.textContent = retry ? '正在恢复任务…' : '正在启动续写…';
  get('usage').textContent = '';
  let result;
  let receivedJob = false;
  try {
    const response = await fetch(retry ? '/api/retry' : '/api/generate', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(request),
    });
    await consume(response, message => {
      if (message.type === 'error') throw new Error(message.message);
      if (message.type === 'job') {
        studio.setJob(message.job);
        receivedJob = true;
      }
      if (message.type === 'metrics') get('usage').textContent = metricsText(message.metrics);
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
      displayDraft(result.scene, result.sampleAssets ?? true);
      studio.setDraft(playerScene(), result.snapshot, result.sampleAssets ?? true);
      studio.setJob(null);
      stages.forEach(id => { get('step-' + id).dataset.state = 'done'; get('step-' + id).removeAttribute('aria-current'); });
      status.textContent = result.engine ? '续篇剧本已生成。' : '续篇已通过审核。';
      get('usage').textContent = metricsText(result.metrics);
    } else {
      setStage(null);
      status.textContent = '两轮后仍有待修订的问题。';
    }
  } catch (error) {
    setStage(null);
    status.textContent = error.message + (receivedJob ? ' 可继续该任务。' : '');
  } finally {
    get('submit').disabled = false;
    get('retry').hidden = fixture.demo || !studio.getJob();
    studio.generationBusy(false);
  }
}

get('generate').addEventListener('submit', event => {
  event.preventDefault();
  generate(false);
});
get('retry').addEventListener('click', () => generate(true));

try {
  const response = await fetch('/api/fixture');
  if (!response.ok) throw new Error('无法读取测试素材。');
  fixture = await response.json();
  setAssets(fixture.assets);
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
  studio = setupStudio(fixture, displayDraft);
  studio.restore();
  get('retry').hidden = fixture.demo || !studio.getJob();
} catch (error) {
  get('status').textContent = error.message;
  get('submit').disabled = true;
}
