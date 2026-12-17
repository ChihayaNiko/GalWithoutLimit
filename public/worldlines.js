// The server owns the log. The browser keeps only unsent form fields per revision.
const $=id=>document.getElementById(id)

export function linearGraph(info,route,scene){
 const keys=route?.scenes||[scene]
 const nodes=Object.fromEntries(keys.map((s,i)=>[String(i+1),{
  scene:s,first:1,last:route?.limits[s]||info.scenes[s],
  next:i+1===keys.length?[]:[{id:'step'+(i+1),label:'进入 '+keys[i+1],to:String(i+2)}],
  facts:[]
 }]))
 return {start:'1',nodes,aliases:route?.aliases||{}}
}

export function displayWorld(w){
 for(const id of ['manual','routes','locateFile','legacyBranch','clear','resumeBox'])$(id).hidden=!!w
 $('progressBox').hidden=!w
 $('createBox').hidden=!!w
 $('scope').textContent=w?'仅检索本存档已确认的原作片段和已入档续写。':'只搜索当前文件或场景中截至所选行的完整片段，每段最多六行。'
 $('sourceLabel').textContent=w?'查看本世界线已读内容的分析与原文依据':'查看本场已读内容的分析与原文依据'
 $('sendHint').textContent=w?'发送前请核对本线补充记忆和近期正文。确认后将与摘要、行动意向和要求一起发给 DeepSeek，消耗 API 额度。':'发送将摘要、行动意向、本次要求和最近 3600 字续写记录发给 DeepSeek，消耗 API 额度。'
 if(!w){
  $('worldSteps').textContent='';$('worldStatus').textContent=''
  $('worldAt').replaceChildren();$('worldEdge').replaceChildren()
  return
 }
 $('worldStatus').textContent=w.key+' · 第 '+w.n+' 行 / 节点末行 '+w.last+(w.ending?' · 结局':'')+' · '+w.turns.length+' 轮续写'
 $('worldSteps').textContent=w.steps.map((s,i)=>(i+1)+'  '+s).join('\n')+'\n'+w.facts.map(f=>'第 '+f.line+' 行 · '+(f.pair?.join(' 与 ')||'事实')+' · '+f.text+'（知情人 '+(f.known.join('、')||'仅作者')+'）').join('\n')
 $('worldAt').replaceChildren(...w.steps.map((s,i)=>new Option((i+1)+' · '+s,i+1)))
 $('worldAt').value=String(w.revision)
 $('worldAdvance').hidden=!!w.turns.length||w.n>=w.last
 $('worldEnd').min=w.n+1;$('worldEnd').max=w.last;$('worldEnd').value=w.last
 $('worldNext').hidden=!w.options.length
 $('worldEdge').replaceChildren(...w.options.map(e=>new Option(e.label,e.id)))
 $('worldLock').textContent=w.turns.length?'原作位置已锁定。从续写前分支即可继续原作。':w.n===w.last&&!w.ending&&!w.options.length?'当前选择历史不满足后续条件。':''
}
