/** Traverse Vue's production component tree to read its explicit readonly snapshot. */
function readSnapshot(expected) {
 const root=document.querySelector('#app').__vue_app__._container._vnode
 const seen=new Set(),stack=[root]
 while(stack.length){const value=stack.pop();if(!value||typeof value!=='object'||seen.has(value))continue;seen.add(value)
  if(value.exposed?.snapshot){const result=value.exposed.snapshot();return expected?result.nodes.length===expected.nodes&&result.edges.length===expected.edges:result}
  if(Array.isArray(value))stack.push(...value);else for(const key of ['component','subTree','children'])if(value[key])stack.push(value[key])
 }
 if(expected)return false
 throw Error('Canvas snapshot unavailable')
}
/** Read the public Canvas snapshot instead of querying obsolete SVG nodes. */
async function snapshot(page) { return page.evaluate(readSnapshot) }
/** Click the real Canvas hit target using its current viewport coordinates. */
async function clickNode(page,name) {
 await page.locator('.canvas-host').scrollIntoViewIfNeeded()
 await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
 const data=await snapshot(page),node=data.nodes.find(n=>n.name===name)
 if(!node)throw Error(`Missing canvas node ${name}`)
 await page.locator('.canvas-host').click({position:{x:node.x,y:node.y}})
}
/** Click a single uncurved relationship at its screen-space midpoint. */
async function clickEdge(page) {
 await page.locator('.canvas-host').scrollIntoViewIfNeeded()
 await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
 const data=await snapshot(page),edge=data.edges[0]
 if(!edge)throw Error('Missing canvas edge')
 await page.locator('.canvas-host').click({position:{x:edge.x,y:edge.y}})
}
/** Wait for the complete DTO to finish its worker calculation. */
async function waitCanvas(page,nodes,edges) { await page.waitForFunction(readSnapshot,{nodes,edges},{timeout:45000}) }
module.exports={snapshot,clickNode,clickEdge,waitCanvas}
