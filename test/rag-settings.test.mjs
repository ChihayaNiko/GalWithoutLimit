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
