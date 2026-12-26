const priceKey='gal.rates.v1'
const pendingKey=game=>'gal.turn.v1.'+game
const $=id=>document.getElementById(id)
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms))

export function estimate(usage,rates){
 if(!rates||!usage?.complete)return null
 const {input,cached,output}=rates
 if(![input,cached,output].every(n=>Number.isFinite(n)&&n>=0))return null
 const i=usage.prompt_tokens,o=usage.completion_tokens,h=usage.prompt_cache_hit_tokens??(input===cached?0:null)
 if(![i,o,h].every(n=>Number.isSafeInteger(n)&&n>=0)||h>i)return null
 const value=((i-h)*input+h*cached+o*output)/1e6
 return Number.isFinite(value)?value:null
}

export function readRates(){
 try{return JSON.parse(localStorage.getItem(priceKey))}catch{return null}
}
export function configureRates(){
 const fields=['input','cached','output']
 const saved=readRates()
 if(saved){
  for(const k of fields)$('rate-'+k).value=saved[k]
  $('rateCurrency').value=saved.currency
 }
 $('rateApply').onclick=()=>{
  const rates={currency:$('rateCurrency').value}
  for(const k of fields){
   const input=$('rate-'+k)
   if(!input.value||!input.checkValidity()){
    $('rateStatus').textContent='请填写三项有效的非负价格。'
    input.focus()
    return
   }
   rates[k]=input.valueAsNumber
  }
  try{
   localStorage.setItem(priceKey,JSON.stringify(rates))
   $('rateStatus').textContent='已保存在此浏览器，下次进入舞台时生效。'
  }catch{$('rateStatus').textContent='无法保存费率，请检查浏览器存储。'}
 }
 $('rateClear').onclick=()=>{
  localStorage.removeItem(priceKey)
  for(const k of fields)$('rate-'+k).value=''
  $('rateStatus').textContent='已清除，只记录用量。'
 }
}
export function receipt(row,rates){
 const u=row.usage
 const number=v=>v==null?'未知':v.toLocaleString()
 const cost=estimate(u,rates)
 const price=cost===null?(rates?'估价未知':'未设费率'):'约 '+cost.toFixed(6)+' '+rates.currency
 return [row.seconds+' 秒',row.requests+'/'+row.limit+' 次请求',
  '输入 '+number(u.prompt_tokens),'缓存命中 '+number(u.prompt_cache_hit_tokens),
  '输出 '+number(u.completion_tokens)+' Token',price].join(' · ')
}
export function rememberJob(game,link){
 try{
  if(link)sessionStorage.setItem(pendingKey(game),JSON.stringify(link))
  else sessionStorage.removeItem(pendingKey(game))
 }catch{}
 $('resumeTurn').hidden=!link
}
export function pendingJob(game){
 try{return JSON.parse(sessionStorage.getItem(pendingKey(game)))}catch{return null}
}

// On a lost response, only query the original ID. Never re-submit a paid call automatically.
export async function track(call,link,initial,notify,wait=delay){
 let action=initial,failures=0
 for(;;){
  let row
  try{
   row=await call(action)
   failures=0
  }catch(error){
   if(error.rejected)throw error
   if(++failures>4)throw Object.assign(Error('连接中断。可重新连接原回合，无需再次生成。'),{offline:true})
   notify(null)
   await wait(500*failures)
   action={...link,action:'turn-status'}
   continue
  }
  if(row.state==='missing')throw Error(row.message)
  notify(row)
  if(['done','failed','cancelled'].includes(row.state))return row
  await wait(450)
  action={...link,action:'turn-status'}
 }
}
