function createPlayer(get) {
  let scene;
  let history = [];
  let assets = [];

  function setAssets(value) { assets = value; }

  function renderLine() {
    const [location, speaker, text, next] = scene.nodes[history.at(-1)];
    const asset = assets.find(item => item.id === location || item.location === location);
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
        String(index), [nextScene.asset?.id || '未指定场景', speaker, text, index + 1 < lines.length ? String(index + 1) : null],
      ])),
    };
    history = [scene.start];
    get('scene-title').textContent = scene.title;
    const source = get('source');
    if (source) source.hidden = isSource;
    renderLine();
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
  return {showScene, setAssets, playerScene: () => scene};
}

function mountPlayer(game) {
  const player = createPlayer(id => document.getElementById(id));
  player.setAssets(Object.entries(game.assets).map(([id, path]) => ({id, path, description: id})));
  player.showScene(game.scene);
  document.title = game.scene.title;
}
