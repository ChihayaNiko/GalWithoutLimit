import {test} from 'node:test'
import assert from 'node:assert/strict'
import {effects,stageArt} from '../public/stage-art.js'

test('stage uses fixed cues and respects disabled effects',()=>{
 assert.deepEqual(effects({time:'夜晚',weather:'小雪'},true),{tone:'night',weather:'snow'})
 assert.deepEqual(effects({mood:'rain'},false),{tone:'',weather:''})
 assert.deepEqual(effects({time:'url(x)',weather:'晴',mood:'rain'},true),{tone:'',weather:''})
})
test('opt-in, late response isolation, manual restore and per-turn reuse',async()=>{
 const controls={},$=id=>controls[id]??={}
 const tasks=[]
 const art=stageArt(body=>new Promise(done=>tasks.push({body,done})),()=>{},$)
 const first={turn:1,line:1}, next={turn:2,line:1}
 art.update(first,{},true)
 assert.equal(tasks.length,0)
 $('autoArt').checked=true
 art.update(first,{},true)
 art.update(first,{},true)
 assert.equal(tasks.length,1)
 art.update(next,{},false)
 tasks[0].done({state:'ready',png:'old'})
 await Promise.resolve()
 assert.equal(art.get('background'),undefined)
 const fresh=$('art-generate').onclick()
 tasks[1].done({state:'ready',png:'new'})
 await fresh
 art.update({...next,line:2},{},false)
 assert.match(art.get('background'),/new$/)
 $('artRestore').onclick()
 assert.equal(art.get('background'),undefined)
 art.reset()
 assert.equal($('autoArt').checked,false)
})
test('light render is default and profile changes discard late images',async()=>{
 const controls={},$=id=>controls[id]??={}
 let done,body
 const art=stageArt(data=>new Promise(resolve=>{done=resolve;body=data}),()=>{},$)
 art.reset()
 art.update({turn:1,line:1},{},false)
 const pending=$('art-generate').onclick()
 assert.equal(body.profile,'light')
 $('artProfile').value='original'
 $('artProfile').onchange()
 done({state:'ready',png:'old'})
 await pending
 assert.equal(art.get('background'),undefined)
})
