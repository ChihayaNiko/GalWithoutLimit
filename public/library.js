const $=id=>document.getElementById(id)
const titles={home:'我的游戏',detail:'游戏详情',side:'即时插曲',after:'结局后日谈',add:'添加游戏',saves:'我的存档',cast:'人物档案',info:'游戏资料',media:'素材管理',gwl:'GWL 管理',settings:'设置',dev:'开发者工具'}

// Legacy status omits scenes. Its initial catalog also contains the demo.
export function sceneCount(data,info){
 return Object.keys(data.scenes??info.scenes).filter(key=>key!==info.demo).length
}

// A registered title can have no script, or only lines captured during play.
export function scanResult(data){
 const rows=Object.entries(data.scenes||{}).filter(([,n])=>n>0)
 const scripts=rows.filter(([key])=>!key.startsWith('OCR · ')).length
 const lines=rows.reduce((sum,[,n])=>sum+n,0)
 const warnings=[]
 if(data.xp3_failed)warnings.push(data.xp3_failed+' 个 XP3 包读取失败')
 if(data.xp3_protected)warnings.push(data.xp3_protected+' 个包包含未支持的条目')
 if(data.skipped)warnings.push('跳过 '+data.skipped+' 项')
 const result=(state,title,hint)=>({state,title,hint,scripts,lines,warnings})
 if(data.stage==='扫描中')return result('working','正在解析剧情','可以返回游戏库。扫描完成后，这里会自动更新。')
 if(/^扫描失败|^扫描缺少/.test(data.stage))return result('error','扫描未完成',data.stage.replace(/。$/,'')+'。'+(lines?'下方保留了可用的场景。':''))
 if(scripts)return result(warnings.length?'partial':'ready',warnings.length?'已读到剧情，部分内容未读取':'剧情已就绪',
 '从下方选择即时插曲，或从结局开始后日谈。'+(data.stage?.startsWith('建库失败')?data.stage+'。':''))
 if(lines)return result('observed','已记录窗口对白','目前只有游玩时记录的对白。继续推进原作可补充内容。')
 if(data.live)return result('waiting',data.enabled?'未找到剧本，等待窗口对白':'未找到剧本，窗口识别已暂停',
 (data.enabled?'':'先恢复窗口识别。')+'启动原作，让对白框保持可见并推进几句。读到第一句后，页面会自动更新。')
 return result('empty','未找到可读剧情','文件夹模式只扫描本地剧本。请检查所选目录，或改选游戏 EXE，随游玩记录窗口对白。')
}

export function libraryUI(selectGame,call){
 const badges=new Map()
 function badge(id,data){
  const tag=badges.get(id)
  if(!tag)return
  if(!id){
   tag.textContent=sceneCount({},data)+' 个场景 · 本地剧本'
   return
  }
  const r=scanResult(data)
  tag.textContent=r.state==='ready'?r.scripts+' 个场景 · 剧情已就绪':r.title
  tag.dataset.state=r.state
 }
 function checkShelf(activeOnly=false){
  for(const [id,tag] of badges){
   if(id===current||tag.pending||(activeOnly&&!['working','waiting'].includes(tag.dataset.state)))continue
   tag.pending=true
   call(id?{action:'status',game:id}:{game:id}).then(data=>{
    if(badges.get(id)===tag&&current!==id)badge(id,data)
   }).catch(()=>{tag.textContent='状态暂不可用'}).finally(()=>{tag.pending=false})
  }
 }
 function renderScan(data){
  const box=$('scanResult')
  box.hidden=!current
  $('witchSource').hidden=!data.witch||data.stage==='扫描中'
  if($('witchSource').dataset.game!==current){
   $('witchSource').dataset.game=current
   $('witchMessage').textContent=''
   $('witchFile').value=''
  }
  $('storyModes').hidden=false
  if(!current)return
  badge(current,data)
  const r=scanResult(data),working=r.state==='working',empty=!r.lines
  box.dataset.state=r.state
  $('storyModes').hidden=working||empty
  $('scanIcon').textContent=working?'…':empty||r.state==='error'?'!':'✓'
  if($('scanHeadline').textContent!==r.title)$('scanHeadline').textContent=r.title
  $('scanHint').textContent=r.hint
  $('scanStats').textContent=working?'':[
   r.scripts+' 个剧本场景',r.lines.toLocaleString('zh-CN')+' 行文本',
   (data.packed||0)+' 个资源包',...r.warnings
  ].join('　·　')
  const k=data.knowledge,tasks=[]
  if(!working&&r.lines){
   tasks.push('场景索引 '+(data.count||0)+' / '+(data.total||r.scripts||1)+' · '+(data.stage||'准备中'))
   if(k)tasks.push('资料分析 '+k.done+' / '+k.total+' · '+(k.paused?'已暂停':k.stage))
   const failed=(k?.failed||0)+(k?.profile_failed||0)+(k?.consolidation?.failed||0)
   if(failed)tasks.push(failed+' 项分析失败，请查看读取详情')
   if(!data.cloud)tasks.push('生成新剧情前请先在设置中配置 DeepSeek')
  }
  if(!working&&data.live)tasks.push('窗口识别 · '+(data.enabled?data.phase:'已暂停'))
  $('scanTasks').textContent=tasks.join('　｜　')
  $('scanObserve').hidden=working||!data.live||data.enabled
  $('scanSetup').hidden=working||!data.live||!data.ocr
  $('scanAgain').hidden=working
  $('scanOther').hidden=working||(!empty&&r.state!=='error')
 }

 let current,games={}
 const key='gal.recent.v1'
 function show(view){
  document.body.dataset.view=view
  if(view==='home')checkShelf()
  for(const panel of document.querySelectorAll('[data-panel]'))
   panel.hidden=!panel.dataset.panel.split(' ').includes(view)
  $('heading').textContent=titles[view]
  document.title=titles[view]+' · GalWithoutLimit'
  if(view==='cast')$('dossier').open=true
  if(view==='info')$('facts').open=true
  window.scrollTo(0,0)
  const title=Array.from(document.querySelectorAll('h1')).find(el=>el.offsetWidth)
  if(title){title.tabIndex=-1;title.focus({preventScroll:true})}
 }
 for(const button of document.querySelectorAll('[data-go]'))
  button.onclick=()=>show(button.dataset.go)

 function history(){
  try{return JSON.parse(localStorage.getItem(key)||'[]').filter(r=>games[r.id]===r.name)}
  catch{return []}
 }
 function drawRecent(){
  const root=$('recent')
  root.replaceChildren()
  for(const row of history()){
   const b=document.createElement('button')
   const date=document.createElement('small')
   date.textContent=new Date(row.time).toLocaleDateString('zh-CN')+'　→'
   b.append((row.name==='原创示例'?'潮汐电台':row.name)+'　·　'+titles[row.mode],date)
   b.onclick=()=>selectGame(row.id,row.mode==='after'?'saves':'side',row.mode==='after'?row.world:null)
   root.append(b)
  }
  if(!root.children.length)root.textContent='还没有游玩记录。打开一段剧情后，它会出现在这里。'
 }
 function record(mode,world){
  const entry={id:current,name:games[current],time:Date.now(),mode,world}
  const rows=history().filter(r=>r.id!==current||r.mode!==mode)
  try{localStorage.setItem(key,JSON.stringify([entry,...rows].slice(0,5)))}catch{return}
  drawRecent()
 }
 function populate(catalog,id){
  if(current!==id){$('mediaFiles').value='';$('mediaReport').textContent=''}
  current=id;games=catalog
  badges.clear()
  $('shelf').replaceChildren()
  for(const [i,[value,name]] of Object.entries(catalog).entries()){
   const demo=!value&&name==='原创示例'
   const button=document.createElement('button')
   button.className='cover'
   const tag=document.createElement('small'),title=document.createElement('b')
   tag.textContent=demo?'原创示例':'本地游戏'
   title.textContent=demo?'潮汐电台':name
   button.style.setProperty('--tone',i*52+'deg')
   cover(button,value)
   button.append(tag,title)
   if(!demo){
    const state=document.createElement('span')
    state.className='shelfState'
    state.textContent='正在检查剧情…'
    badges.set(value,state)
    button.append(state)
   }
   button.append('进入游戏　→')
   button.onclick=()=>selectGame(value)
   $('shelf').append(button)
   if(value===id){
    $('gameTitle').textContent=title.textContent
    $('gameLabel').textContent=tag.textContent
    $('banner').style.setProperty('--tone',i*52+'deg')
   }
  }
  checkShelf()
  cover($('banner'),id)
  $('resetCover').hidden=!localStorage.getItem(artKey(id))
  $('filterGames').hidden=Object.keys(catalog).length<2
  $('filterGames').value=''
  $('filterGames').oninput()
  drawRecent()
 }
 function update(data,info){
  if(!current)badge('',info)
  if(document.body.dataset.view==='home')checkShelf(true)
  renderScan({...data,cloud:info.cloud})
  const n=sceneCount(data,info),k=data.knowledge
  $('gameState').textContent=data.stage==='扫描中'?'正在读取本地文件…':games[current]==='原创示例'&&!current?'内置试玩　·　即时插曲与后日谈':(n?n+' 个可读场景':'暂无可读场景')+'　·　'+(k?.done?k.done+' 个资料片段':'暂无剧情资料')
  $('noKnowledge').hidden=!!k
  $('modelState').textContent=info.cloud?'DeepSeek 已配置':'未配置 DeepSeek，仍可查看本地资料和回放。'
 }
 for(const id of ['fontSize','volume']){
  const input=$(id),pref='gal.player.'+id
  input.value=localStorage.getItem(pref)||input.value
  const apply=()=>{
   if(id==='fontSize')$('stageText').style.fontSize=input.value+'px'
   else $('stageMusic').volume=Number(input.value)/100
  }
  apply()
  input.oninput=()=>{apply();localStorage.setItem(pref,input.value)}
 }
 function cast(){
  const list=$('playCast'),root=$('castChips')
  root.replaceChildren()
  function update(){
   $('castCount').textContent=list.selectedOptions.length+' / 3'
   for(const [i,button] of Array.from(root.children).entries())
    button.setAttribute('aria-pressed',String(list.options[i].selected))
  }
  for(const opt of list.options){
   const b=document.createElement('button')
   b.textContent=opt.text
   b.onclick=()=>{
    if(!opt.selected&&list.selectedOptions.length>=3){$('castCount').textContent='最多选择三人，请先取消一位';return}
    opt.selected=!opt.selected;update()
   }
   root.append(b)
  }
  update()
 }
 const artKey=id=>'gal.cover.v1.'+id
 function cover(el,id){
  const image=localStorage.getItem(artKey(id))
  el.style.setProperty('--cover',image?'url("'+image+'")':'url("/coast.svg")')
  if(image)el.style.setProperty('--tone','0deg')
 }
 $('coverFile').onchange=async e=>{
  const file=e.target.files[0],id=current
  if(!file)return
  e.target.value=''
  try{
   const img=await createImageBitmap(file)
   const canvas=document.createElement('canvas')
   canvas.width=Math.min(1200,img.width)
   canvas.height=Math.max(1,Math.min(900,Math.round(img.height*canvas.width/img.width)))
   const scale=Math.max(canvas.width/img.width,canvas.height/img.height)
   canvas.getContext('2d').drawImage(img,(canvas.width-img.width*scale)/2,(canvas.height-img.height*scale)/2,img.width*scale,img.height*scale)
   img.close()
   localStorage.setItem(artKey(id),canvas.toDataURL('image/jpeg',.78))
   populate(games,current)
  }catch{$('status').textContent='无法保存封面，请检查图片格式或浏览器存储空间。'}
 }
 $('resetCover').onclick=()=>{localStorage.removeItem(artKey(current));populate(games,current)}
 $('filterGames').oninput=()=>{
  const query=$('filterGames').value.trim().toLowerCase()
  for(const b of $('shelf').children)b.hidden=!b.textContent.toLowerCase().includes(query)
  $('noResults').hidden=!!$('shelf').querySelector('button:not([hidden])')
 }
 $('renameCancel').onclick=()=>$('renameDialog').close()
 function saves(rows,selected,act){
  const grid=$('saveGrid')
  const stale=history().filter(r=>r.id!==current||r.mode!=='after'||!r.world||rows.some(w=>w.id===r.world))
  if(stale.length!==history().length){
   try{localStorage.setItem(key,JSON.stringify(stale))}catch{}
   drawRecent()
  }
  grid.replaceChildren()
  $('saveCount').textContent=rows.length?'共 '+rows.length+' 个存档':'还没有存档。选择一个结局，开启第一段后日谈。'
  const active=rows.find(r=>r.id===selected)||rows[0]
  $('quickContinue').hidden=!active
  if(active){
   $('quickContinue').textContent='继续游玩 · '+active.name
   $('quickContinue').onclick=()=>act('resume',active)
  }
  for(const row of rows){
   const card=document.createElement('section')
   card.className='saveCard'
   const art=document.createElement('div'),title=document.createElement('h2'),meta=document.createElement('small'),buttons=document.createElement('div')
   art.className='saveArt'
   cover(art,current)
   art.textContent=(row.afterStory?'后日谈':'世界线')+(row.id===selected?'　·　当前':'')
   title.textContent=row.name
   meta.textContent=row.turns+' 轮剧情'+(row.cursor!=null?' · 第 '+(row.cursor+1)+' 句':'')+' · '+(row.stamp?new Date(row.stamp*1000).toLocaleString('zh-CN'):'编号 '+row.id.slice(0,6))
   const seconds=Math.floor(Number(localStorage.getItem('gal.duration.'+row.id)||0)/1000)
   if(seconds)meta.textContent+=' · 本机 '+Math.floor(seconds/60)+' 分 '+seconds%60+' 秒'
   card.append(art,title,meta,buttons)
   for(const [action,label] of [['resume',row.afterStory?'继续游玩':'读取进度'],['rename','改名'],['export','导出'],['remove','删除']]){
    if(action==='export'&&(!row.afterStory||!row.turns))continue
    const button=document.createElement('button')
    button.textContent=label
    button.className=action
    button.onclick=()=>{
     if(action!=='rename')return act(action,row)
     $('saveName').value=row.name
     $('renameDialog').showModal()
     $('saveName').select()
     $('renameForm').onsubmit=e=>{
      e.preventDefault()
      const name=$('saveName').value.trim()
      if(!name)return
      $('renameDialog').close()
      act('rename',row,name)
     }
    }
    buttons.append(button)
   }
   grid.append(card)
  }
 }
 return {populate,update,show,record,cast,saves}
}
