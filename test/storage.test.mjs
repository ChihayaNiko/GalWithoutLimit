import {test} from 'node:test'
import assert from 'node:assert/strict'
import {editorStorage} from '../public/storage.js'

test('conflicting draft survives a reload and cannot be reported as backed up', async()=>{
 let stale=true
 const send=async data=>{
  if(data.action==='editor-get')return {body:'original',version:1}
  if(stale)throw Error('conflict')
  return {version:2}
 }
 const disk=editorStorage(send,()=>'',()=>{})
 await disk.load('draft')
 await assert.rejects(disk.set('draft','my draft'))
 await assert.rejects(disk.flush())
 assert.equal(await disk.load('draft'),'my draft')
 stale=false
 await disk.set('draft','new draft')
 await disk.flush()
 assert.equal(disk.get('draft'),'new draft')
})
