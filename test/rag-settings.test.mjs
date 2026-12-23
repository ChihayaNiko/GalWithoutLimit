import {test} from 'node:test'
import assert from 'node:assert/strict'
import {modelCenter} from '../public/model-center.js'

test('settings disclose dictionary download and use the existing full setup action', async t=>{
 const fields={}, actions=[]
 const control=()=>({append(text){this.textContent+=text},replaceChildren(){}})
 const previous=globalThis.document
 t.after(()=>{globalThis.document=previous})
 globalThis.document={
  getElementById:id=>fields[id]??=control(),
  querySelectorAll:()=>[],createElement:control
 }
 modelCenter(async ({action})=>{
  actions.push(action)
  return {host:'CPU',free:1e9,models:[],job:{},setup:{supported:true,lexical_missing:true,required:1,free:1e9,remaining:0,total:0}}
 },()=>{})
 await fields.modelRefresh.onclick()
 assert.match(fields.setupHint.textContent,/中日分词/)
 assert.match(fields.setupHint.textContent,/63 MB/)
 fields.fullSetup.onclick()
 assert.deepEqual(actions,['models','model-setup'])
})

test('incremental monitor distinguishes no work from real cache hits',async()=>{
 const {indexSummary}=await import('../public/model-center.js')
 assert.match(indexSummary({stage:'就绪',buffered:4,queued:2}),/OCR 暂存 4 句.*待处理 2/)
 assert.doesNotMatch(indexSummary({stage:'就绪',hit_rate:0}),/命中/)
 const line=indexSummary({stage:'就绪',hits:5,hit_rate:62.5,sentences:1,passages:2,cache_bytes:1048576})
 assert.match(line,/1 句.*2 个片段.*62.5%.*1.00 MiB/)
})
