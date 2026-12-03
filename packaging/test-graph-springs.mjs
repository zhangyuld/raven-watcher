/** Check live drag springs, distant anchors and label-aware collision envelopes. */
import assert from 'node:assert/strict'
import { createDragLayout } from '../frontend/src/hooks/cognition/dragLayout.ts'
import { canvasLayout } from '../frontend/src/hooks/cognition/canvasLayout.ts'
import { graphNodeRadius } from '../frontend/src/hooks/cognition/graphNodeMetrics.ts'
const data={nodes:Array.from({length:6},(_,i)=>({id:`n${i}`,name:`节点${i}`,x:i*180,y:0})),edges:Array.from({length:4},(_,i)=>({id:`e${i}`,source:`n${i}`,target:`n${i+1}`}))}
const simulation=createDragLayout(data,'n0')
try {
 simulation.move(50,140)
 const first=simulation.step(8)
 assert.ok(Math.hypot(first.n1.x-180,first.n1.y)>5,'direct neighbor follows while dragging')
 assert.ok(!('n0' in first),'dragged node remains controlled by pointer')
 assert.ok(!('n4' in first)&&!('n5' in first),'distant and disconnected nodes remain anchored')
 const settled=simulation.step(80)
 assert.ok(Object.values(settled).every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)))
 simulation.move(900,0)
 simulation.step(80)
 const collision=simulation.settle()
 assert.ok('n5' in collision,'unrelated node under drop position is released for collision avoidance')
 assert.ok(Math.hypot(collision.n5.x-900,collision.n5.y)>=2*graphNodeRadius('节点5')-3)
}finally{simulation.destroy()}
const names=['短名','一个较长的实体名称防止重叠','名称很长的节点用于检查文字间距','A','渡鸦']
const graph={nodes:names.map((name,i)=>({id:`n${i}`,name})),edges:names.slice(1).map((_,i)=>({id:`e${i}`,source:'n0',target:`n${i+1}`}))}
const points=await canvasLayout(graph)
for(let i=0;i<names.length;i++)for(let j=i+1;j<names.length;j++)assert.ok(Math.hypot(points[`n${i}`].x-points[`n${j}`].x,points[`n${i}`].y-points[`n${j}`].y)>=graphNodeRadius(names[i])+graphNodeRadius(names[j])-3)
console.log('Drag springs: neighbors follow, remote nodes anchored, drop collision resolves, mixed label widths stay separated.')

