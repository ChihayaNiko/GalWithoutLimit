// Store shared history once, even when several branches have a long common prefix.
export function decode(raw){
 const data=JSON.parse(raw||'{}')
 if(data.version!==3)return {active:0,branches:[{...data,name:'主线',turns:data.turns||[]}]}
 return {active:data.active,branches:data.branches.map(b=>({...b,turns:b.turns.map(i=>data.nodes[i])}))}
}
export function encode(store){
 const nodes=[],ids=new Map()
 const branches=store.branches.map(b=>({...b,turns:b.turns.map(t=>{
  if(!ids.has(t)){ids.set(t,nodes.length);nodes.push(t)}
  return ids.get(t)
 })}))
 return JSON.stringify({version:3,nodes,branches,active:store.active})
}
export function fork(store,at,name){
 if(!name||store.branches.some(b=>b.name===name))throw Error('请输入未使用的分支名。')
 const old=store.branches[store.active]
 if(!Number.isInteger(at)||at<0||at>old.turns.length)throw Error('回溯轮次无效。')
 const turns=old.turns.slice(0,at)
 const next=old.turns[at]
 // The snapshot immediately before the next turn contains no later edits.
 const brief=next?(next.before??old.turns[0]?.before??''):old.brief
 store.branches.push({name,turns,brief,index:Math.max(0,turns.flatMap(t=>t.paragraphs).length-1),
  wish:'',actors:next?.actors||old.actors||[],parent:old.name,at})
 store.active=store.branches.length-1
}
const $=id=>document.getElementById(id)
function fill(id,values,old){
 const el=$(id)
 el.replaceChildren(...values.map(([key,label])=>new Option(label,key)))
 if(values.some(([key])=>String(key)===old))el.value=old
}
function textBox(parent,label,body){
 const el=document.createElement('details'),head=document.createElement('summary'),content=document.createElement('div')
 head.textContent=label;content.textContent=body;content.style.whiteSpace='pre-wrap'
 el.append(head,content);parent.append(el)
}
function graph(track,end){
 const canvas=$('relationPlot'),g=canvas.getContext('2d')
 canvas.hidden=!track
 if(!track)return
 const w=canvas.width,h=canvas.height,scale=Math.max(10,...track.points.map(p=>Math.abs(p[1])))
 const x=t=>70+t*(w-120)/Math.max(1,end),y=v=>h/2-v*(h/2-38)/scale
 g.clearRect(0,0,w,h);g.font='22px system-ui';g.lineWidth=2
 for(const tick of [-scale,0,scale]){
  g.strokeStyle=tick?'#eadfd3':'#b69e90';g.fillStyle='#725949'
  g.beginPath();g.moveTo(64,y(tick));g.lineTo(w-40,y(tick));g.stroke()
  g.fillText(String(tick),8,y(tick)+7)
 }
 g.fillText('原作',65,h-6);g.fillText('第 '+end+' 轮',w-132,h-6)
 g.strokeStyle='#77364a';g.fillStyle='#77364a';g.lineWidth=4
 let last=0
 g.beginPath();g.moveTo(x(0),y(0))
 for(const [turn,value] of track.points){
  g.lineTo(x(turn),y(last));g.lineTo(x(turn),y(value));last=value
 }
 g.lineTo(x(end),y(last));g.stroke()
 for(const [turn,value] of track.points){
  g.beginPath();g.arc(x(turn),y(value),6,0,Math.PI*2);g.fill()
 }
 canvas.setAttribute('aria-label',track.points.map(([t,v])=>'第'+t+'轮 '+v).join('，'))
}
export function threadNotes(state){
 const rows=[]
 const describe=(label,topic,item)=>label+' · '+topic+' · 第 '+item.turn+' 轮 · '+item.text
 for(const [topic,item] of Object.entries(state.promises||{}))rows.push(describe('尚未兑现',topic,item))
 for(const [topic,item] of Object.entries(state.threads||{}))rows.push(describe('未解线索',topic,item))
 for(const item of (state.closed||[]).slice(-6).reverse())rows.push(describe(item.kind,item.topic,item))
 return rows
}
export function timeline(data,turns,who){
 const names=[...new Set([who,...Object.keys(data.states)])]
 fill('stateName',names.map(n=>[n,n]),$('stateName').value)
 function person(){
  const name=$('stateName').value,st=data.states[name],root=$('evolutionBody')
  root.replaceChildren()
  const tracks=data.tracks.filter(t=>t.name===name)
  const keys=tracks.map(t=>JSON.stringify([t.target,t.axis]))
  fill('track',tracks.map((t,i)=>[keys[i],'对'+t.target+' · '+t.axis+' '+t.points.at(-1)[1]]),$('track').value)
  $('track').hidden=!tracks.length
  $('track').onchange=()=>graph(tracks[keys.indexOf($('track').value)],turns.length)
  $('track').onchange()
  if(st){
   const notes=[]
   if(st.goal)notes.push('目标 · '+st.goal.text)
   if(st.emotion)notes.push('近期情绪 · '+st.emotion.text)
   notes.push(...threadNotes(st))
   for(const [k,v] of Object.entries(st.pending))notes.push('观察中 · '+k+'（'+v.length+'/3 轮）')
   for(const [k,v] of Object.entries(st.traits))notes.push('长期变化 · '+k+'（第 '+v.support.join('、')+' 轮）')
   for(const [target,scores] of Object.entries(st.relations))notes.push('对'+target+' · '+Object.entries(scores).map(([k,v])=>k+(v>0?'+':'')+v).join('，'))
   const p=document.createElement('p');p.style.whiteSpace='pre-wrap';p.textContent=notes.join('\n');root.append(p)
   if(st.memory.length)textBox(root,'个人记忆 · '+st.memory.length+' 条',st.memory.map(m=>'第 '+m.turn+' 轮 · '+(m.faded?'淡化':m.kind)+' · '+m.text).join('\n'))
  }else root.textContent='暂无此人物的续写变化。'
  for(let i=turns.length-1;i>=0;i--){
   const t=turns[i],events=(t.events||[]).filter(e=>e.name===name)
   const lines=events.map(e=>e.kind+(e.target?' → '+e.target+' '+(e.delta>0?'+':'')+e.delta:'')+' · '+e.text+'\n第 '+e.ref+' 段「'+e.quote+'」'+(e.confirmation?'\n第 '+e.confirmationRef+' 段「'+e.confirmation+'」':''))
   const retrieval=t.trace?.[0]?.retrieval
   if(retrieval?.citations){
    const labels={direct:'文本匹配',semantic:'语义相关',context:'背景参考'}
    const refs=retrieval.citations.map(c=>c.id+' · '+labels[c.confidence]+' · '+c.refs.join('、'))
    if(retrieval.scope?.accelerated)lines.push('范围筛选 · '+retrieval.scope.visible+' 行中精排 '+retrieval.scope.selected+' 行')
    if(retrieval.graph?.length)lines.push('剧情关联\n'+retrieval.graph.map(link=>link.type+' · '+link.refs.join('、')).join('\n'))
    lines.push('本轮检索依据\n'+(refs.join('\n')||'没有相关证据'))
   }
   if(t.corrections?.length)lines.push('已修正 · '+t.corrections.join('；'))
   if(t.plans)lines.push('行动意向 · '+t.plans)
   if(lines.length)textBox(root,'第 '+(i+1)+' 轮 · '+events.length+' 条变化',lines.join('\n\n'))
  }
 }
 $('stateName').onchange=person;person()
}
