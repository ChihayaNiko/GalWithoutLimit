// Resolve only the displayed turn. Late responses never replace a newer frame.
export function localStage(call, render, status) {
 let active, generation=0, shown
 const clips=new Map()
 const effect=new Audio()
 function stopEffect(){
  effect.pause()
  effect.removeAttribute('src')
 }
 function reset(){
  generation++
  active=null
  shown=null
  stopEffect()
  for(const clip of clips.values())if(clip.url)URL.revokeObjectURL(clip.url)
  clips.clear()
  status.textContent=''
 }
 function clip(id){
  if(!id)return
  if(clips.has(id))return clips.get(id).url
  const entry={}, token=generation
  clips.set(id,entry)
  call({...active.request,action:'play-asset',asset:id}).then(blob=>{
   if(token!==generation)return
   entry.url=URL.createObjectURL(blob)
   render()
  }).catch(()=>{
   if(token===generation)status.textContent='部分素材未能读取，可重新扫描或手动选择。'
  })
 }
 function update(frame,request){
  if(!request||!frame){
   if(active)reset()
   return
  }
  if(active?.turn!==frame.turn){
   reset()
   const token=generation
   active={turn:frame.turn,request}
   status.textContent='正在匹配本地素材…'
   call({...request,action:'play-media'}).then(plan=>{
    if(token!==generation)return
    active.resolved=plan.status
    if(plan.status!=='ready'){
     status.textContent=plan.status==='rescan'?'游戏文件已变更，请重新扫描素材。':'尚无索引，可在素材管理中扫描游戏。'
     render()
     return
    }
    active.plan=plan
    status.textContent=plan.assets.length?'本地匹配 '+plan.assets.length+' 项'+(plan.restored?.length?' · GWL 恢复 '+plan.restored.length+' 项':'')+(plan.fallback.length?' · 近似匹配 '+plan.fallback.length+' 项':''):'未匹配到已读范围内的素材，使用默认演出。'
    render()
   }).catch(()=>{
    if(token===generation)status.textContent='本地素材暂不可用，使用默认演出。'
   })
  }
  if(frame!==shown){
   stopEffect()
   shown=frame
  }
 }
 function sprite(name,frame){
  const variants=active?.plan?.sprites
  if(!variants||!Object.hasOwn(variants,name))return
  const options=variants[name]
  const id=name===frame.speaker?(active.plan.lineSprites?active.plan.lineSprites[frame.line-1]:options[frame.expression]):Object.values(options).find(Boolean)
  return typeof id==='string'?clip(id):undefined
 }
 function sound(frame,manual){
  const id=active?.plan?.effects[frame?.line-1]
  const url=manual||clip(id)
  if(url&&effect.src!==url){
   effect.src=url
   effect.play().catch(()=>{})
  }
 }
 return {update,reset,sprite,sound,missing:()=>active?.resolved==="unindexed"||(active?.plan&&!active.plan.background),background:()=>clip(active?.plan?.background),music:()=>clip(active?.plan?.bgm)}
}

// Dialogue has its own channel. A slow synthesis may finish after a page turn.
export function localVoice(call,audio,status){
 let key='', token=0, url, waiting=false
 function reset(){
  token++
  key=''
  waiting=false
  audio.pause()
  audio.removeAttribute('src')
  audio.hidden=true
  if(url)URL.revokeObjectURL(url)
  url=null
  status.textContent=''
 }
 function update(frame,request,language){
  const next=request&&language&&frame&&frame.speaker!=='旁白'
   ?JSON.stringify([request,frame.line,language]):''
  if(next===key)return
  reset()
  if(!next)return
  key=next
  const generation=token
  waiting=true
  status.textContent='正在准备本地配音…'
  call({...request,action:'play-voice',line:frame.line,language}).then(async blob=>{
   if(generation!==token)return
   audio.src=url=URL.createObjectURL(blob)
   audio.hidden=false
   status.textContent=''
   try{await audio.play()}catch{
    if(generation===token)status.textContent='请点击语音播放器播放本句。'
   }
  }).catch(error=>{
   if(generation===token)status.textContent=error.message||'本句暂无配音。'
  }).finally(()=>{if(generation===token)waiting=false})
 }
 return {reset,update,busy:()=>waiting||!!url&&!audio.paused&&!audio.ended}
}
