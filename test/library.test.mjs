import {test} from 'node:test'
import assert from 'node:assert/strict'
import {sceneCount} from '../public/library.js'

test('legacy status falls back to the catalog without counting the demo',()=>{
 const info={scenes:{a:10,b:2,demo:8},demo:'demo'}
 assert.equal(sceneCount({},info),2)
 assert.equal(sceneCount({scenes:{}},info),0)
 assert.equal(sceneCount({scenes:{a:10}},info),1)
})

import {scanResult} from '../public/library.js'

test('scanning and failures take precedence over a previous scene list',()=>{
 const scenes={chapter:12}
 assert.equal(scanResult({stage:'扫描中',scenes}).state,'working')
 assert.equal(scanResult({stage:'扫描失败，请检查目录位置和权限',scenes}).state,'error')
 assert.equal(scanResult({stage:'扫描缺少历史场景',scenes}).state,'error')
})
test('import distinguishes empty folders, live OCR and paused observation',()=>{
 assert.equal(scanResult({live:false,scenes:{empty:0}}).state,'empty')
 assert.match(scanResult({live:true,enabled:true}).title,/等待窗口对白/)
 assert.match(scanResult({live:true,enabled:false}).title,/暂停/)
 assert.equal(scanResult({scenes:{'OCR · today':3}}).state,'observed')
})
test('partial and complete script results count script scenes separately from OCR',()=>{
 const scenes={one:4,two:9,'OCR · today':1}
 assert.equal(scanResult({scenes}).state,'ready')
 const partial=scanResult({scenes,skipped:1,xp3_failed:2})
 assert.equal(partial.state,'partial')
 assert.equal(partial.scripts,2)
 assert.equal(partial.lines,14)
 assert.equal(partial.warnings.length,2)
})
