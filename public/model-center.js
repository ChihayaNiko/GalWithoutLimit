const $=id=>document.getElementById(id)
const amount=n=>n>=1000000000?(n/1000000000).toFixed(2)+' GB':(n/1000000).toFixed(1)+' MB'

export function modelCenter(call){
 let timer,serial=0
 function control(label,action,model,locked){
  const button=document.createElement('button')
  button.type='button'
  button.textContent=label
  button.disabled=locked
  button.onclick=()=>{
   if(action==='model-install'&&!confirm('将联网下载或校验所选模型权重。'+(button.closest('.modelRow')?.querySelector('b')?.textContent||'')+'。继续吗？'))return
   update(action,model)
  }
  return button
 }
 async function update(action='models',model){
  clearTimeout(timer)
  const id=++serial
  try{
   const {host,free,models,job}=await call({action,model})
   if(id!==serial)return
   $('modelHost').textContent=host+' · 可用磁盘 '+amount(free)
   $('modelJob').textContent=job.message?((models.find(m=>m.id===job.model)?.label||'配音组合')+' · '+job.message):''
   if(job.running&&job.action==='model-install'){
    if(job.filename)$('modelJob').append(' · '+job.filename+' '+amount(job.done)+(job.total?' / '+amount(job.total):''))
    $('modelJob').append(control('暂停下载','model-cancel',null,false))
   }
   const list=$('modelRows')
   list.replaceChildren()
   for(const m of models){
    const row=document.createElement('div'),name=document.createElement('b'),details=document.createElement('small'),controls=document.createElement('div')
    row.className='modelRow'
    name.textContent=m.label
    details.textContent=[m.state,m.bytes?amount(m.bytes):'',m.partial?'已下载 '+amount(m.partial):'',m.missing.length?'缺少 '+m.missing.join('、'):''].filter(Boolean).join(' · ')
    if(m.download)controls.append(control(m.bytes?'补全 / 校验':'下载权重','model-install',m.id,job.running))
    if(['llm','bge','siglip','vl','turbo','pix2pix','zimage','edit'].includes(m.id))controls.append(control('加载自检','model-check',m.id,job.running))
    if(['llm','siglip','vl','turbo','pix2pix','zimage','edit'].includes(m.id)&&m.state==='已加载')controls.append(control('卸载','model-unload',m.id,job.running))
    row.append(name,details,controls)
    list.append(row)
   }
   $('voiceOps').replaceChildren(control('配音组合自检','model-check','voice',job.running),control('卸载配音组合','model-unload','voice',job.running))
   if(job.running)timer=setTimeout(()=>update(),1800)
  }catch(e){if(id===serial)$('modelJob').textContent=e.message}
 }
 $('modelRefresh').onclick=()=>update()
 document.querySelectorAll('[data-go="settings"]').forEach(b=>b.addEventListener('click',()=>update()))
}
