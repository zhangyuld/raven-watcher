/** Check mobile batching does not lose text, reorder control events or leak an old observer's output. */
import assert from 'node:assert/strict'
import { createRunEventBuffer } from '../frontend/src/hooks/chat/runEventBuffer.ts'
const events=[]
let mobile=true
const buffer=createRunEventBuffer(event=>events.push(event),()=>mobile)
buffer.receive({type:'reasoning',text:'思考'})
buffer.receive({type:'reasoning',text:'继续'})
buffer.receive({type:'text',text:'正文',message_id:'one'})
buffer.receive({type:'text',text:'补充',message_id:'one'})
assert.equal(events.length,0)
buffer.receive({type:'tool',text:'开始查询'})
assert.deepEqual(events.map(e=>[e.type,e.text]),[['reasoning','思考继续'],['text','正文补充'],['tool','开始查询']])
buffer.receive({type:'text',text:'旧任务不得出现'})
buffer.cancel()
await new Promise(resolve=>setTimeout(resolve,75))
assert.equal(events.length,3)
buffer.receive({type:'text',text:'甲',message_id:'one'})
buffer.receive({type:'text',text:'乙',message_id:'two'})
buffer.receive({type:'done',status:'completed'})
assert.deepEqual(events.slice(-3).map(e=>[e.type,e.message_id]),[['text','one'],['text','two'],['done',undefined]])
const count=events.length
buffer.receive({type:'text',text:'定时提交'})
await new Promise(resolve=>setTimeout(resolve,75))
assert.equal(events.length,count+1)
mobile=false
buffer.receive({type:'text',text:'桌面立即显示'})
assert.equal(events.at(-1).text,'桌面立即显示')
buffer.cancel()
console.log('Mobile event batching passed: exact text/reasoning, actor isolation, ordered controls, immediate completion, cancellation and desktop behavior.')
