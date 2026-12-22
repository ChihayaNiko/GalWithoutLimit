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
    if(plan.status!=='ready'){
     status.textContent=plan.status==='rescan'?'游戏文件已变更，请重新扫描素材。':'尚无索引，可在素材管理中扫描游戏。'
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
  const id=name===frame.speaker?options[frame.expression]:Object.values(options).find(Boolean)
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
 return {update,reset,sprite,sound,background:()=>clip(active?.plan?.background),music:()=>clip(active?.plan?.bgm)}
}
