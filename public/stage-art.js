// Keep visual cues declarative. Imported text never becomes CSS.
export function effects(frame,enabled){
 if(!enabled||!frame)return {tone:'',weather:''}
 const light=[frame.time,frame.lighting].filter(Boolean).join(' ')||frame.mood
 const sky=frame.weather||frame.mood
 const tone=/回忆|追忆|回想/.test(light)?'memory':/夜|暗|night/i.test(light)?'night':
  /夕|傍晚|黄昏|暖|warm|dusk/i.test(light)?'dusk':/晨|朝|黎明|dawn/i.test(light)?'dawn':''
 const weather=/雪|snow/i.test(sky)?'snow':/雨|rain/i.test(sky)?'rain':/雾|霧|fog/i.test(sky)?'fog':''
 return {tone,weather}
}

export function stageArt(call,render,$){
 const status=$('artStatus'), automatic=$('autoArt')
 const profile=$('artProfile')
 const pictures=new Map(), attempted=new Set()
 let frame,request,serial=0,timer,active
 function invalidate(){
  active=null
  clearTimeout(timer)
  serial++
  status.textContent=''
 }
 function reset(){
  invalidate()
  profile.value='light'
  frame=request=null
  pictures.clear()
  attempted.clear()
  automatic.checked=false
 }
 function slot(op){
  return op==='sprite'?frame.turn+'/'+frame.line:String(frame.turn)
 }
 async function run(operation){
  if(!request)return
  invalidate()
  active=operation
  const id=serial, key=slot(operation)
  const body={...request,action:'play-image',line:frame.line,operation,profile:profile.value||'light'}
  async function check(start){
   try{
    const result=await call({...body,start})
    if(id!==serial)return
    if(result.state==='running'){
     status.textContent='本地绘图中，可继续阅读。'
     timer=setTimeout(()=>check(false),1800)
     return
    }
    if(result.state==='ready'){
     pictures.delete(key)
     pictures.set(key,'data:image/png;base64,'+result.png)
     if(pictures.size>8)pictures.delete(pictures.keys().next().value)
     status.textContent='已应用本地画面 · 可恢复原画'
     render()
    }else status.textContent=(result.message||'任务已中断')+'，保留当前画面。'
   }catch(error){
    if(id===serial)status.textContent=error.message+'，保留当前画面。'
   }
  }
  await check(true)
 }
 function update(f,req,missing){
  if(frame?.turn!==f?.turn||!!request!==!!req||(frame!==f&&active==='sprite'))invalidate()
  frame=f
  request=req
  $('artTools').hidden=!req
  if(req&&automatic.checked&&missing&&!attempted.has(f.turn)&&!pictures.has(slot('background'))){
   attempted.add(f.turn)
   run('generate')
  }
 }
 profile.onchange=()=>{
  invalidate()
  pictures.clear()
  attempted.clear()
  automatic.checked=false
  render()
 }
 automatic.onchange=render
 $('visualFx').onchange=render
 for(const op of ['generate','background','sprite'])$('art-'+op).onclick=()=>run(op)
 $('artRestore').onclick=()=>{
  invalidate()
  if(!frame)return
  attempted.add(frame.turn)
  pictures.delete(slot('background'))
  pictures.delete(slot('sprite'))
  render()
 }
 return {reset,update,get:op=>request&&pictures.get(slot(op))}
}
