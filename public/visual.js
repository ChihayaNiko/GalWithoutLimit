const $=id=>document.getElementById(id)
function element(tag,text){
 const el=document.createElement(tag)
 el.textContent=text
 return el
}
function button(text,fn){
 const b=element('button',text)
 b.type='button';b.onclick=fn
 return b
}
export function visualPanel(call,position){
 let version=0,timer,offset=0,similar=null
 const message=$('visualMessage'),grid=$('visualGrid'),profiles=$('visualProfiles')
 function reset(){
  version++;clearTimeout(timer);offset=0;similar=null
  grid.replaceChildren();profiles.replaceChildren()
  $('visualText').value='';message.textContent='';$('visualPages').hidden=true
  $('visualJob').textContent=''
 }
 function card(item){
  const el=element('article','')
  const img=document.createElement('img')
  img.src='data:image/png;base64,'+item.thumb
  img.alt=item.labels.character||item.labels.location||'本地图片'
  const summary=[item.kind==='sprite'?'立绘':'背景',item.labels.character,item.labels.expression,item.labels.location,item.layer==='body'?'素体':item.layer==='face'?'表情层':''].filter(Boolean)
  el.append(img,element('b',summary.join(' · ')))
  if(item.score!=null)el.append(element('small',(item.region==='color'?'色彩布局':'语义向量')+' · '+item.score.toFixed(3)))
  const fields=element('details','')
  fields.append(element('summary','标注与纠错'))
  const inputs={}
  const names=item.kind==='sprite'?{character:'角色',expression:'表情',outfit:'服装',pose:'姿势',hair:'头发',eyes:'眼睛',group:'组合组名',layer:'图层'}:{location:'地点',time:'时间',weather:'天气',season:'季节',lighting:'光照'}
  for(const [key,label] of Object.entries({...names,tags:'标签'})){
   const row=element('label',label+' ')
   const input=document.createElement(key==='layer'?'select':'input')
   if(key==='layer'){
    for(const [id,title] of Object.entries({complete:'完整立绘',body:'素体',face:'表情差分'}))input.add(new Option(title,id))
   }else input.maxLength=100
   input.value=item[key]||item.labels[key]||(key==='layer'?'complete':'')
   row.append(input);fields.append(row);inputs[key]=input
  }
  async function save(labels){
   const id=version
   try{
    await call({...position(),action:'visual-label',id:item.id,labels})
    if(id===version)await browse()
   }catch(e){if(id===version)message.textContent=e.message}
  }
  fields.append(button('保存标注',()=>save(Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.value.trim()]).filter(([,v])=>v)))),button('恢复自动标注',()=>save({})))
  el.append(button('找相似图',()=>{similar=item.id;offset=0;browse()}),fields)
  return el
 }
 async function browse(){
  const id=++version,scope=position()
  grid.replaceChildren();profiles.replaceChildren();$('visualPages').hidden=true
  message.textContent='正在检索…'
  try{
   const result=await call({...scope,action:'visual-search',text:similar?'':$('visualText').value.trim(),id:similar||undefined,offset,kind:$('visualKind').value||undefined,region:$('visualRegion').value})
   if(id!==version)return
   message.textContent=result.total?(similar?'相似图片':'已读范围')+' · '+result.total+' 项':'当前范围没有结果，请检查索引、剧本关联和所选进度。'
   for(const [who,p] of Object.entries(result.profiles)){
    const d=element('details','')
    d.append(element('summary',who+' · '+p.references.length+' 张立绘 · '+p.layers.length+' 个图层'))
    for(const [k,name] of Object.entries({expression:'表情',outfit:'服装',pose:'姿势',hair:'头发',eyes:'眼睛'})){
     if(p[k].length)d.append(element('div',name+'　'+p[k].join('、')))
    }
    profiles.append(d)
   }
   for(const item of result.items)grid.append(card(item))
   $('visualPages').hidden=result.total<=12
   $('visualPrev').disabled=!offset;$('visualNext').disabled=offset+12>=result.total
  }catch(e){if(id===version)message.textContent=e.message}
 }
 async function poll(mode){
  const game=position().game
  clearTimeout(timer)
  try{
   const job=await call({action:mode?'visual-build':'visual-status',mode})
   if(position().game!==game)return
   $('visualJob').textContent=[job.message|| (job.running?'分析中':''),job.unique!=null?'去重后 '+job.done+' / '+job.unique+' · 新增 '+job.processed+' · 跳过 '+job.skipped:''].filter(Boolean).join('　')
   if(job.running)timer=setTimeout(()=>poll(),1200)
   else if(job.done!=null)browse()
  }catch(e){if(position().game===game)$('visualJob').textContent=e.message}
 }
 $('visualBuild').onclick=()=>poll($('visualMode').value)
 $('visualSearch').onclick=()=>{offset=0;similar=null;browse()}
 $('visualPrev').onclick=()=>{offset=Math.max(0,offset-12);browse()}
 $('visualNext').onclick=()=>{offset+=12;browse()}
 document.querySelectorAll('[data-go="media"]').forEach(b=>b.addEventListener('click',()=>{reset();poll()}))
 return reset
}
