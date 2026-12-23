import {stageArt,effects} from './stage-art.js'
import {localStage,localVoice} from './stage-media.js'
// The server owns the path, actor permissions and all committed scene data.
export function theatre(call,afterClose){
 const $=id=>document.getElementById(id)
 const dialog=$('theatre'), form=$('stageForm'), music=$('stageMusic')
 const urls=new Map()
 let turnNumber=0
 const art=stageArt(call,renderMedia,$)
 const local=localStage(call,renderMedia,$('mediaStatus'))
 const voice=localVoice(call,$('stageVoice'),$('voiceStatus'))
 $('voiceLanguage').onchange=renderMedia
 $('autoMedia').onchange=renderMedia
 let readonly,rescue,ref,mode,scene,roster,brief,frames=[],at=0,pending=false,timer
 let lastPosition,queued=Promise.resolve(),ticket
 let startedAt
 function countTime(){
  if(startedAt!=null&&mode==='after'&&!readonly&&ref?.world){
   const key='gal.duration.'+ref.world
   try{localStorage.setItem(key,Number(localStorage.getItem(key)||0)+performance.now()-startedAt)}catch{}
  }
  startedAt=null
 }
 document.addEventListener('visibilitychange',()=>{
  if(document.hidden)countTime()
  else if(dialog.open)startedAt=performance.now()
 })
 const current=()=>frames[at]
 function remember(){
  if(readonly||mode!=='after'||!current()||pending)return
  const key=ref.revision+'/'+at
  if(key===lastPosition)return
  lastPosition=key
  const payload={...ref,action:'reading-position',cursor:at}
  queued=queued.then(()=>call(payload)).catch(e=>{
   lastPosition=null
   $('stageNotice').textContent='阅读位置保存失败 · '+e.message
  })
 }
 function release(){
  art.reset()
  voice.reset()
  local.reset()
  music.pause();music.removeAttribute('src')
  for(const url of urls.values())URL.revokeObjectURL(url)
  $('mediaFiles').value=''
  urls.clear();$('stageFiles').value=''
 }
 function asset(img,url){
  img.hidden=!url
  if(url)img.src=url
  else img.removeAttribute('src')
 }
 function add(turn){
  const p=turn.presentation
  if(!p||!turn.lines)return
  turnNumber++
  for(const [i,line] of turn.lines.entries())frames.push({...line,...p.cues[i],line:i+1,time:p.time,weather:p.weather,lighting:p.lighting,scene:p.scene,mood:p.mood,turn:turnNumber,cast:turn.actors})
  scene=turn
 }
 const ensemble=$('ensemble'),stage=$('stage'),log=$('backlog')
 const glass=stage.querySelector('.glass')
 function characters(frame){
  const names=Array.from(new Set([...(frame?.cast||roster||[]),frame?.speaker])).filter(n=>n&&n!=='旁白')
  const sprite=name=>(name===frame?.speaker&&urls.get(name+'-'+frame.expression))||urls.get(name)||(name===frame?.speaker&&art.get('sprite'))||local.sprite(name,frame)
  const visible=names.filter(sprite)
  if(visible.length>3&&visible.indexOf(frame?.speaker)>=3)visible[2]=frame.speaker
  const actors=visible.slice(0,3)
  for(const [i,name] of actors.entries()){
   const img=ensemble.children[i]||document.createElement('img')
   const speaking=name===frame?.speaker
   const url=sprite(name)
   if(img.src!==url)img.src=url
   img.alt=name
   img.classList.toggle('quiet',actors.includes(frame?.speaker)&&!speaking)
   if(!img.isConnected)ensemble.append(img)
  }
  while(ensemble.childElementCount>actors.length)ensemble.lastChild.remove()
 }
 function toggleGlass(){
  glass.hidden=!glass.hidden
  $('hideGlass').textContent=glass.hidden?'显示对白':'隐藏对白'
 }
 $('hideGlass').onclick=toggleGlass
 $('logToggle').onclick=()=>{
  clearTimeout(timer)
  $('stageAuto').checked=false
  const root=$('logLines')
  root.replaceChildren()
  for(const frame of frames.slice(0,at+1)){
   const line=document.createElement('p'),name=document.createElement('b')
   name.textContent=frame.speaker
   line.append(name,document.createTextNode(frame.text))
   root.append(line)
  }
  if(!root.children.length)root.textContent='开场后，读过的对白会保存在这里。'
  dialog.scrollTop=0
  log.hidden=false
  root.scrollTop=root.scrollHeight
  $('logClose').focus()
 }
 $('logClose').onclick=()=>{log.hidden=true;$('logToggle').focus()}
 $('fullscreen').onclick=async()=>{
  try{
   if(document.fullscreenElement)await document.exitFullscreen()
   else await dialog.parentElement.requestFullscreen()
  }catch{dialog.classList.toggle('expanded');$('fullscreen').textContent=dialog.classList.contains('expanded')?'还原':'全屏'}
 }
 document.addEventListener('fullscreenchange',()=>{
  dialog.classList.toggle('expanded',!!document.fullscreenElement)
  $('fullscreen').textContent=document.fullscreenElement?'还原':'全屏'
 })
 dialog.addEventListener('keydown',e=>{
  if(!log.hidden){if(e.key==='Escape'){e.preventDefault();$('logClose').click()}return}
  if(e.altKey||e.ctrlKey||e.metaKey||e.target.matches('input,textarea,select')||pending)return
  if(e.key==='ArrowLeft')$('stagePrev').click()
  else if(e.key==='ArrowRight'||e.key===' ')$('stageNext').click()
  else if(e.key.toLowerCase()==='h')toggleGlass()
  else return
  e.preventDefault()
 })
 stage.onclick=e=>{
  if(e.target.closest('button,input,label,select'))return
  if(glass.hidden)toggleGlass()
  else $('stageNext').click()
 }
 $('pace').onchange=paint
 function renderMedia(){
  const f=current()
  const request=!readonly&&ref&&f&&$('autoMedia').checked?{...ref,back:turnNumber-f.turn}:null
  voice.update(f,!readonly&&ref&&f?{...ref,back:turnNumber-f.turn}:null,$('voiceLanguage').value)
  local.update(f,request)
  Object.assign(stage.dataset,effects(f,$('visualFx').checked))
  art.update(f,request,!urls.has(f?.scene)&&local.missing())
  asset($('stageBg'),urls.get(f?.scene)||art.get('background')||local.background())
  characters(f)
  local.sound(f,f?.effect&&urls.get('se-'+f.effect))
  const track=urls.get('bgm-'+f?.mood)||local.music()
  if(track&&music.src!==track){music.src=track;music.play().catch(()=>{})}
  if(!track){music.pause();music.removeAttribute('src')}
  music.hidden=!track
 }
 function paint(){
  clearTimeout(timer)
  remember()
  const f=current(), last=at===frames.length-1
  $('stage').dataset.mood=f?.mood||'calm'
  $('stageTitle').textContent=(mode==='side'?'即时插曲':'结局续写')+'  /  '+(f?.scene||'准备开场')
  $('stageName').textContent=f?[f.speaker,f.speaker==='旁白'?'':f.expression].filter(Boolean).join(' · '):roster.join(' · ')
  $('stageText').textContent=f?.text||'写下你想体验的情境。角色会根据自己的经历作出回应。'
  $('stageText').scrollTop=0
  $('stageCount').textContent=f?(at+1)+' / '+frames.length:''
  renderMedia()
  dialog.classList.toggle('waiting',pending)
  $('stagePrev').disabled=pending||at===0
  $('stageNext').disabled=pending||!f||last
  $('stageExit').disabled=pending
  $('stageSend').disabled=pending||!last&&!!f
  $('gwlExport').hidden=(readonly&&!rescue)||!f
  $('gwlSave').disabled=$('gwlStory').disabled=pending
  $('cloudWarning').hidden=readonly||$('cloudWarning').dataset.offline!=='true'
  $('stageControls').hidden=readonly||!!f&&(!last||scene.end)
  dialog.classList.toggle('reading',$('stageControls').hidden)
  $('stageChoices').replaceChildren()
  if(!readonly&&last&&scene&&!scene.end)for(const label of scene.choices){
   const button=document.createElement('button')
   button.type='button';button.textContent=label;button.disabled=pending
   button.onclick=()=>{$('stageInput').value=label;$('stageInput').focus()}
   $('stageChoices').append(button)
  }
  if(last&&scene?.end)$('stageCount').textContent+=' · 本篇完'
  if(f&&!last&&$('stageAuto').checked&&!pending)
   timer=setTimeout(function advance(){
    if(voice.busy()){timer=setTimeout(advance,200);return}
    at++;paint()
   },Math.max(1200,Array.from(f.text).length*Number($('pace').value))+(f.pause||0))
 }
 $('stageFiles').onchange=()=>loadFiles(Array.from($('stageFiles').files))
 function loadFiles(files){
  release()
  for(const file of files){
   if(!/^(image\/(png|jpeg|webp)|audio\/(mpeg|ogg|wav|mp4))$/.test(file.type))continue
   const key=file.name.replace(/\.[^.]+$/,'')
   if(!urls.has(key))urls.set(key,URL.createObjectURL(file))
  }
  if(dialog.open)paint()
 }
 $('stagePrev').onclick=()=>{if(at>0){at--;paint()}}
 $('stageNext').onclick=()=>{if(at+1<frames.length){at++;paint()}}
 $('stageAuto').onchange=paint
 form.onsubmit=async e=>{
  e.preventDefault()
  const wish=$('stageInput').value.trim()
  if(readonly||!wish||pending||scene?.end||at<frames.length-1)return
  pending=true;paint()
  $('stageInput').disabled=true
  $('stageSend').textContent='生成中…'
  $('stageNotice').textContent='正在推演人物行动、审查剧情并编排演出…'
  try{
   await queued
   if(ticket?.wish!==wish)ticket={wish,id:crypto.randomUUID()}
   const result=await call({...ref,action:'play-turn',actors:roster,wish,brief,send:true,requestId:ticket.id})
   ticket=null
   ref=result.ref;brief='';at=frames.length;add(result.turn)
   $('stageInput').value=''
   $('stageNotice').textContent=mode==='after'?'本轮已保存。':'插曲仅在本次会话中保留。'
  }catch(err){$('stageNotice').textContent=err.message}
  finally{pending=false;$('stageInput').disabled=false;$('stageSend').textContent='发送并游玩 →';paint();dialog.scrollTop=0}
 }
 dialog.oncancel=e=>{e.preventDefault();if(!pending)$('stageExit').click()}
 $('stageExit').onclick=async()=>{
  if(pending)return
  if(!readonly&&mode==='side'&&frames.length&&!confirm('退出将结束这段临时插曲，原作和存档均不变。'))return
  countTime()
  pending=true;clearTimeout(timer)
  try{
   await queued
   if(!readonly&&mode==='side')await call({...ref,action:'play-close'})
  }catch(err){$('stageNotice').textContent=err.message}
  finally{
   if(document.fullscreenElement===dialog.parentElement)await document.exitFullscreen().catch(()=>{})
   dialog.classList.remove('expanded')
   $('fullscreen').textContent='全屏'
   $('voiceLanguage').value=''
   release();dialog.close();pending=false
   if(!readonly&&mode==='after')await afterClose(ref.world,roster[0])
  }
 }
 async function download(kind){
  if((readonly&&!rescue)||pending||!current())return
  const title=$('gwlTitle').value.trim()||current().scene
  const summary=$('gwlSummary').value.trim()
  pending=true;paint()
  try{
   const {file}=await call({...ref,action:'gwl-export',includeMedia:$('saveMedia').checked,kind,title,summary,cursor:at,compression:'gzip'})
   const bytes=Uint8Array.from(atob(file),c=>c.charCodeAt(0))
   const url=URL.createObjectURL(new Blob([bytes],{type:'application/octet-stream'}))
   const a=document.createElement('a')
   a.href=url;a.download=title.replace(/[^a-zA-Z0-9_一-龥-]/g,'_').slice(0,55)+'-'+kind+'.gwl'
   a.click();setTimeout(()=>URL.revokeObjectURL(url),10000)
   $('stageNotice').textContent=kind==='save'?'已生成私人存档，请妥善保管。':'已生成分享剧情，发布前请核对对白和授权。'
  }catch(e){$('stageNotice').textContent=e.message}
  finally{pending=false;paint()}
 }
 $('gwlSave').onclick=()=>download('save')
 $('gwlStory').onclick=()=>download('story')
 return function open(opts){
  lastPosition=null;ticket=null
  log.hidden=true;glass.hidden=false;$('hideGlass').textContent='隐藏对白'
  readonly=!!opts.readonly
  rescue=readonly&&!!opts.rescue
  $('gwlExport').open=false
  $('gwlTitle').value=opts.title||''
  $('gwlSummary').value=''
  ref=opts.ref;mode=opts.mode;roster=opts.actors;brief=opts.brief||''
  art.reset()
  voice.reset()
  local.reset();turnNumber=0;scene=null;frames=[];at=0
  for(const turn of opts.turns||[])add(turn)
  at=opts.cursor??Math.max(0,frames.length-1)
  $('stageInput').value=opts.wish||''
  $('stageNotice').textContent=mode==='side'?'临时插曲 · 退出即结束，闲置两小时失效。':'后日谈 · 每轮通过审查后自动保存。'
  if(readonly)$('stageNotice').textContent='只读回放 · 不会写入存档或调用模型。'
  $('stageAuto').checked=false
  if($('mediaFiles').files.length)loadFiles(Array.from($('mediaFiles').files))
  dialog.showModal();startedAt=performance.now();paint();dialog.scrollTop=0
 }
}
