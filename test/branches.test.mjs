import {test} from 'node:test'
import assert from 'node:assert/strict'
import {decode,encode,fork} from '../public/evolution.js'

test('legacy slot, shared history, rewind and divergent drafts',()=>{
 const data=decode(JSON.stringify({brief:'现在',draft:'待审草稿',turns:[
  {before:'开始',paragraphs:['旧事'],events:[{delta:1}]},
  {before:'第二轮前',paragraphs:['后事'],events:[{delta:2}]}
 ]}))
 fork(data,1,'另一线')
 const branch=data.branches[1]
 assert.equal(branch.brief,'第二轮前')
 assert.equal(branch.draft,undefined)
 assert.equal(branch.turns.length,1)
 branch.turns.push({paragraphs:['新事'],events:[{delta:-5}]})
 const saved=encode(data)
 assert.equal(JSON.parse(saved).nodes.length,3)
 const restored=decode(saved)
 assert.equal(restored.active,1)
 assert.equal(restored.branches[0].draft,'待审草稿')
 assert.equal(restored.branches[0].turns[1].events[0].delta,2)
 assert.equal(restored.branches[1].turns[1].events[0].delta,-5)
 assert.throws(()=>fork(restored,1,'另一线'))
 assert.throws(()=>fork(restored,4,'越界'))
 fork(restored,0,'从头')
 assert.deepEqual(restored.branches[2].turns,[])
 assert.equal(restored.branches[2].brief,'开始')
})
