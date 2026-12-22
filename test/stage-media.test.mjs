import {test} from 'node:test'
import assert from 'node:assert/strict'
import {localStage} from '../public/stage-media.js'

const tick=()=>new Promise(resolve=>setImmediate(resolve))
function player(t,call){
 const saved=globalThis.Audio
 globalThis.Audio=class {
  pause(){}
  removeAttribute(){this.src=''}
  async play(){this.plays=(this.plays||0)+1}
 }
 t.after(()=>{globalThis.Audio=saved})
 const status={}
 const media=localStage(call,()=>{},status)
 t.after(()=>media.reset())
 return media
}
const plan={status:'ready',assets:['bg'],background:'bg',effects:[],sprites:{},fallback:[]}

test('late plans cannot cross turn or session boundaries',async t=>{
 const callbacks=[]
 const media=player(t,()=>new Promise(resolve=>callbacks.push(resolve)))
 media.update({turn:1},{back:1})
 media.update({turn:2},{back:0})
 callbacks[0](plan)
 await tick()
 assert.equal(media.background(),undefined)
 assert.equal(callbacks.length,2)
 media.reset()
 callbacks[1](plan)
 await tick()
 assert.equal(media.background(),undefined)
})

test('deduplicate downloads, revoke blobs and ignore unsupported roles',async t=>{
 const calls=[]
 const media=player(t,async req=>{
  calls.push(req)
  return req.action==='play-media'?plan:new Blob(['image'])
 })
 const frame={turn:1,speaker:'guest',line:1}
 media.update(frame,{back:0,session:'example',revision:1})
 await tick()
 media.background()
 media.background()
 await tick()
 const url=media.background()
 assert.ok(url.startsWith('blob:'))
 assert.equal(media.sprite('guest',frame),undefined)
 assert.equal(calls.length,2)
 assert.equal(calls[1].session,'example')
 media.reset()
 await assert.rejects(fetch(url))
})

test('voice ignores a late line and stops on exit',async t=>{
 const {localVoice}=await import('../public/stage-media.js')
 const queue=[], audio={pause(){},removeAttribute(){this.src=''},async play(){}}
 const voice=localVoice(req=>new Promise(resolve=>queue.push({req,resolve})),audio,{})
 const req={back:0,revision:1}
 const frame={line:1,speaker:'甲'}
 voice.update(frame,req,'ja')
 voice.update(frame,req,'ja')
 voice.update({line:2,speaker:'乙'},req,'zh')
 assert.equal(queue.length,2)
 assert.equal(queue[0].req.language,'ja')
 queue[0].resolve(new Blob(['late']))
 await tick()
 assert.ok(!audio.src)
 queue[1].resolve(new Blob(['current']))
 await tick()
 assert.ok(audio.src.startsWith('blob:'))
 voice.reset()
 assert.ok(!audio.src)
 voice.update({line:3,speaker:'旁白'},req,'ja')
 assert.equal(queue.length,2)
})
