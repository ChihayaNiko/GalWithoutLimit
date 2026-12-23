const $=id=>document.getElementById(id)
const amount=n=>n>=1000000000?(n/1000000000).toFixed(2)+' GB':(n/1000000).toFixed(1)+' MB'

export function modelCenter(call,onCloud){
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
   const {host,free,models,job,setup}=await call({action,model})
   if(id!==serial)return
   $('modelHost').textContent=host+' · 可用磁盘 '+amount(free)
   const full=job.action==='model-setup', running=!!job.running
   const start=$('fullSetup'), meter=$('setupProgress')
   const insufficient=setup.free<setup.required
   start.disabled=running||!setup.supported||insufficient
   start.textContent=full&&running?'配置中…':full&&job.success===false?'继续配置':setup.ready?'重新校验并修复':'一键下载并配置'
   $('setupBadge').textContent=setup.ready?'已完成本地配置':'模型共约 '+amount(setup.total)
   $('setupHint').textContent=!setup.supported?'此设备暂不支持一键安装，请使用 Python 3.11 或 3.12 和支持的 64 位系统。':
    insufficient?'磁盘空间不足，还需腾出约 '+amount(setup.required-setup.free)+'。':
    setup.ready?'本地功能已就绪。校验时只补全缺失或损坏的文件。':
    '预计还需下载约 '+amount(setup.remaining)+' 模型，含运行环境及临时空间请预留约 '+amount(setup.required)+'。配置期间可离开此页，请保持本地服务运行。'
   if(setup.supported&&setup.lexical_missing&&!insufficient)$('setupHint').append(' 将补齐中日分词和小型日语词典，约 63 MB。')
   $('modelState').textContent=models.find(m=>m.id==='cloud')?.state||''
   meter.hidden=!(full&&running)
   meter.max=job.steps||1
   if(job.step)meter.value=job.step-1+(job.total?Math.min(job.done/job.total,1):0)
   else meter.removeAttribute('value')
   const label=full?(running&&job.step?'第 '+job.step+' / '+job.steps+' 步':'完整配置'):(models.find(m=>m.id===job.model)?.label||'配音组合')
   $('modelJob').textContent=job.message?label+' · '+job.message:''
   if(running&&(full||job.action==='model-install')){
    if(job.filename)$('modelJob').append(' · '+job.filename+' '+amount(job.done)+(job.total?' / '+amount(job.total):''))
    $('modelJob').append(control('暂停','model-cancel',null,false))
   }
   const list=$('modelRows')
   list.replaceChildren()
   for(const m of models){
    const row=document.createElement('div'),name=document.createElement('b'),details=document.createElement('small'),controls=document.createElement('div')
    row.className='modelRow'
    name.textContent=m.label
    details.textContent=[m.state,m.bytes?amount(m.bytes):'',m.partial?'已下载 '+amount(m.partial):'',m.missing.length?'缺少 '+m.missing.join('、'):''].filter(Boolean).join(' · ')
    if(m.download)controls.append(control(m.bytes?'补全 / 校验':'下载权重','model-install',m.id,job.running))
    if(['llm','e5','siglip','vl','turbo','pix2pix','zimage','edit'].includes(m.id))controls.append(control('加载自检','model-check',m.id,job.running))
    if(['llm','siglip','vl','turbo','pix2pix','zimage','edit'].includes(m.id)&&m.state==='已加载')controls.append(control('卸载','model-unload',m.id,job.running))
    row.append(name,details,controls)
    list.append(row)
   }
   $('voiceOps').replaceChildren(control('配音组合自检','model-check','voice',job.running),control('卸载配音组合','model-unload','voice',job.running))
   if(job.running)timer=setTimeout(()=>update(),1800)
  }catch(e){if(id===serial)$('modelJob').textContent=e.message}
 }
 $('fullSetup').onclick=()=>{
  $('fullSetup').disabled=true
  $('modelJob').textContent='正在检查配置…'
  update('model-setup')
 }
 $('setSessionKey').onclick=async()=>{
  const field=$('sessionKey'), key=field.value.trim()
  if(!key){$('keyStatus').textContent='请先输入密钥。';return}
  field.value=''
  try{
   await call({action:'session-key',key})
   $('keyStatus').textContent='已设为本次服务使用的密钥，尚未发起云端调用。'
   onCloud()
   update()
  }catch(e){$('keyStatus').textContent=e.message}
 }
 $('modelRefresh').onclick=()=>update()
 document.querySelectorAll('[data-go="settings"]').forEach(b=>b.addEventListener('click',()=>update()))
}

export function indexSummary(s){
 const parts=[s.stage,'OCR 暂存 '+(s.buffered||0)+' 句','待处理 '+(s.queued||0)+' 个场景']
 if(s.fts5!=null)parts.push(s.fts5?'长篇分组索引已启用':'当前使用完整范围检索')
 if(s.reused)parts.push('跳过 '+s.reused+' 个未变场景')
 if(s.stable)parts.push('沿用 '+s.stable+' 个片段')
 if(s.sentences!=null)parts.push('新编码 '+s.sentences+' 句、'+s.passages+' 个片段')
 if(s.hit_rate!=null&&(s.hits||s.sentences||s.passages))parts.push('缓存命中 '+s.hit_rate+'%')
 if(s.cache_bytes!=null)parts.push('向量 '+(s.cache_bytes/1048576).toFixed(2)+' MiB')
 if(s.writes!=null)parts.push('更新 '+s.writes+' 条索引记录')
 if(s.elapsed_ms!=null)parts.push('原文索引用时 '+s.elapsed_ms+' ms')
 if(s.history_pending)parts.push('续写向量待补算')
 else if(s.history_updated)parts.push('补算续写 '+s.history_updated+' 段')
 return parts.join(' · ')
}
