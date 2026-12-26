import {test} from 'node:test'
import assert from 'node:assert/strict'
import {estimate,track} from '../public/turn-ui.js'

const u={prompt_tokens:100,prompt_cache_hit_tokens:50,completion_tokens:10,complete:true}
const price={input:2,cached:1,output:5}
test('per-million pricing handles cache and unknown charges',()=>{
 assert.equal(estimate(u,price),0.0002)
 assert.equal(estimate({...u,complete:false},price),null)
 assert.equal(estimate({...u,prompt_cache_hit_tokens:null},price),null)
 assert.equal(estimate({...u,prompt_cache_hit_tokens:null},{...price,cached:2}),0.00025)
 assert.equal(estimate(u,null),null)
 assert.equal(estimate({...u,prompt_cache_hit_tokens:101},price),null)
})
test('lost start response is recovered without a second generation',async()=>{
 const seen=[]
 const link={session:'s',requestId:'id',revision:0}
 const job=await track(async data=>{
  seen.push(data.action)
  assert.equal(data.requestId,link.requestId)
  if(seen.length===1)throw Error('lost response')
  return {state:seen.length===2?'running':'done'}
 },link,{...link,action:'turn-start'},()=>{},async()=>{})
 assert.equal(job.state,'done')
 assert.deepEqual(seen,['turn-start','turn-status','turn-status'])
})
test('disconnection and rejected requests do not resubmit',async()=>{
 await assert.rejects(track(async()=>{throw Error('offline')},{},{},()=>{},async()=>{}),{offline:true})
 await assert.rejects(track(async()=>{throw Object.assign(Error('invalid'),{rejected:true})},{},{},()=>{},async()=>{}),/invalid/)
})
