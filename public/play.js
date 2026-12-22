// The server owns the path, actor permissions and all committed scene data.
export function theatre(call,afterClose){
 const $=id=>document.getElementById(id)
 const dialog=$('theatre'), form=$('stageForm'), music=$('stageMusic')
 const urls=new Map()
 let readonly,rescue,ref,mode,scene,roster,brief,frames=[],at=0,pending=false,timer
 let lastPosition,queued=Promise.resolve(),ticket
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
  music.pause();music.removeAttribute('src')
  for(const url of urls.values())URL.revokeObjectURL(url)
  urls.clear();$('stageFiles').value=''
 }
 function asset(img,...names){
  const url=names.map(name=>urls.get(name)).find(Boolean)
  img.hidden=!url
  if(url)img.src=url
  else img.removeAttribute('src')
 }
 function add(turn){
  const p=turn.presentation
  if(!p||!turn.lines)return
  for(const [i,line] of turn.lines.entries())frames.push({...line,...p.cues[i],scene:p.scene,mood:p.mood})
  scene=turn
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
  asset($('stageBg'),f?.scene)
  asset($('stageActor'),f?.speaker+'-'+f?.expression,f?.speaker)
  const track=urls.get('bgm-'+f?.mood)
  if(track&&music.src!==track){music.src=track;music.play().catch(()=>{})}
  if(!track){music.pause();music.removeAttribute('src')}
  music.hidden=!track
  $('stagePrev').disabled=pending||at===0
  $('stageNext').disabled=pending||!f||last
  $('stageExit').disabled=pending
  $('stageSend').disabled=pending||!last&&!!f
  $('gwlExport').hidden=(readonly&&!rescue)||!f
  $('gwlSave').disabled=$('gwlStory').disabled=pending
  $('stageControls').hidden=readonly||!!f&&(!last||scene.end)
  $('stageChoices').replaceChildren()
  if(!readonly&&last&&scene&&!scene.end)for(const label of scene.choices){
   const button=document.createElement('button')
   button.type='button';button.textContent=label;button.disabled=pending
   button.onclick=()=>{$('stageInput').value=label;$('stageInput').focus()}
   $('stageChoices').append(button)
  }
  if(last&&scene?.end)$('stageCount').textContent+=' · 本篇完'
  if(f&&!last&&$('stageAuto').checked&&!pending)
   timer=setTimeout(()=>{at++;paint()},Math.max(1800,Array.from(f.text).length*160)+f.pause)
 }
 $('stageFiles').onchange=()=>{
  const files=Array.from($('stageFiles').files)
  release()
  for(const file of files){
   if(!/^(image\/(png|jpeg|webp)|audio\/(mpeg|ogg|wav|mp4))$/.test(file.type))continue
   const key=file.name.replace(/\.[^.]+$/,'')
   if(!urls.has(key))urls.set(key,URL.createObjectURL(file))
  }
  paint()
 }
 $('stagePrev').onclick=()=>{if(at>0){at--;paint()}}
 $('stageNext').onclick=()=>{if(at+1<frames.length){at++;paint()}}
 $('stageAuto').onchange=paint
 form.onsubmit=async e=>{
  e.preventDefault()
  const wish=$('stageInput').value.trim()
  if(readonly||!wish||pending||scene?.end)return
  pending=true;paint()
  $('stageInput').disabled=true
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
  finally{pending=false;$('stageInput').disabled=false;paint();dialog.scrollTop=0}
 }
 dialog.oncancel=e=>{e.preventDefault();if(!pending)$('stageExit').click()}
 $('stageExit').onclick=async()=>{
  if(pending)return
  if(!readonly&&mode==='side'&&frames.length&&!confirm('退出将结束这段临时插曲，原作和存档均不变。'))return
  pending=true;clearTimeout(timer)
  try{
   await queued
   if(!readonly&&mode==='side')await call({...ref,action:'play-close'})
  }catch(err){$('stageNotice').textContent=err.message}
  finally{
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
   const {file}=await call({...ref,action:'gwl-export',kind,title,summary,cursor:at,compression:'gzip'})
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
  readonly=!!opts.readonly
  rescue=readonly&&!!opts.rescue
  $('gwlExport').open=false
  $('gwlTitle').value=opts.title||''
  $('gwlSummary').value=''
  ref=opts.ref;mode=opts.mode;roster=opts.actors;brief=opts.brief||''
  scene=null;frames=[];at=0
  for(const turn of opts.turns||[])add(turn)
  at=opts.cursor??Math.max(0,frames.length-1)
  $('stageInput').value=opts.wish||''
  $('stageNotice').textContent=mode==='side'?'临时插曲 · 退出即结束，闲置两小时失效。':'后日谈 · 每轮通过审查后自动保存。'
  if(readonly)$('stageNotice').textContent='只读回放 · 不会写入存档或调用模型。'
  $('stageAuto').checked=false
  dialog.showModal();paint();dialog.scrollTop=0
 }
}
