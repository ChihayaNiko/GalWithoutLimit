import {test} from 'node:test'
import assert from 'node:assert/strict'
import {sceneCount} from '../public/library.js'

test('legacy status falls back to the catalog without counting the demo',()=>{
 const info={scenes:{a:10,b:2,demo:8},demo:'demo'}
 assert.equal(sceneCount({},info),2)
 assert.equal(sceneCount({scenes:{}},info),0)
 assert.equal(sceneCount({scenes:{a:10}},info),1)
})
