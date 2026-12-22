// SQLite owns migrated values. Original browser keys remain available for rollback.
export function editorStorage(call, activeGame, report) {
 const records=new Map()
 const id=(game,key)=>JSON.stringify([game,key])
 let queue=Promise.resolve()
 async function load(key){
  const game=activeGame(), name=id(game,key)
  await queue
  if(records.get(name)?.dirty)return records.get(name).body
  const row=await call({game,action:'editor-get',key})
  if(row.body===null){
   const old=localStorage.getItem(key)
   if(old){
    try{
     const migrated=await call({game,action:'editor-save',key,body:old,version:0})
     row.body=old;row.version=migrated.version
    }catch(e){report(e.message);row.body=old;row.dirty=true}
   }
  }
  records.set(name,row)
  return row.body
 }
 function set(key,body){
  const game=activeGame(), name=id(game,key)
  let row=records.get(name)
  if(!row){row={version:0};records.set(name,row)}
  row.body=body;row.dirty=true
  const sequence=row.sequence=(row.sequence||0)+1
  const write=queue.then(async()=>{
   const result=await call({game,action:'editor-save',key,body,version:row.version})
   row.version=result.version
   if(sequence===row.sequence)row.dirty=false
  })
  queue=write.catch(e=>report('本机保存失败 · '+e.message))
  return write
 }
 function pending(){return [...records.values()].some(row=>row.dirty)}
 async function flush(){
  await queue
  if(pending())throw Error('尚有未同步修改，备份已暂停。请保留当前草稿，核对其他页面的修改。')
 }
 return {load,set,pending,flush,get:key=>records.get(id(activeGame(),key))?.body}
}
