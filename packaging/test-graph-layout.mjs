/** Verify official AntV layout geometry and scaling without a browser. */
import assert from 'node:assert/strict'
import { graphNodeRadius } from '../frontend/src/hooks/cognition/graphNodeMetrics.ts'
import { canvasLayout } from '../frontend/src/hooks/cognition/canvasLayout.ts'
for (const count of [1,120,1000]) {
 const nodes=Array.from({length:count},(_,i)=>({id:`n${i}`,name:`知识节点${i}`}))
 const edges=nodes.slice(1).map((n,i)=>({id:`e${i}`,source:`n${Math.floor(i/3)}`,target:n.id}))
 const started=performance.now(),positions=await canvasLayout({nodes,edges})
 assert.equal(Object.keys(positions).length,count)
 assert.ok(Object.values(positions).every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)))
 if(count===120){let min=Infinity;for(let i=0;i<count;i++)for(let j=i+1;j<count;j++)min=Math.min(min,Math.hypot(positions[`n${i}`].x-positions[`n${j}`].x,positions[`n${i}`].y-positions[`n${j}`].y));assert.ok(min>2*graphNodeRadius(nodes[0].name)-2,`minimum node distance ${min}`)}
 console.log(`AntV force: ${count} nodes, ${edges.length} edges, ${Math.round(performance.now()-started)}ms`)
}
