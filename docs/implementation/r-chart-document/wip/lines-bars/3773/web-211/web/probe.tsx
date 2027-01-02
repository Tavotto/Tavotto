import { TooltipProvider } from "@/components/ui/Tooltip"
import { IconProvider } from "@/components/ui/Icon"
import React from 'react'
import { createRoot } from 'react-dom/client'
import '@/index.css'
import { initI18n, literal } from '@/i18n'
import { PanelView } from '@/canvas/PanelView'
import { OverlaySvg } from '@/canvas/OverlaySvg'
import { pickElementStack } from '@/canvas/interactions'
import { ElementTree } from '@/components/left/ElementTree'
import { ElementInspector } from '@/components/inspector/ElementInspector'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject } from '@/types/document'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useRenderStore } from '@/store/renderStore'
import { useUiStore } from '@/store/uiStore'
import { mmToWorld, useViewportStore } from '@/store/viewportStore'
import { previewStyle, beginPreview, resetPreview } from '@/store/svgPreviewStore'
import { svgPreviewTargets } from '@/lib/svgPreviewTargets'
import { adapterFor } from '@/lib/svgStyle'
import { renderKeyOf } from '@/store/renderStore'
import { useQuickEdit } from '@/canvas/quickEditStore'
const key = new URLSearchParams(window.location.search).get("variant") ?? "vertical-full"
const snapshot = await (await fetch('/'+key+'.json')).json()
const panelId = 'actual'
const panel = () => useDocumentStore.getState().doc.objects.find(o=>o.id===panelId)!
const renders:unknown[]=[]
const W=800, H=680
initI18n('en-US')
await useDocumentStore.getState().switchDocument(emptyProject(),'d_chart_order')
useDocumentStore.getState().commit(literal('Insert actual chart'), d=>{
  d.objects.push({
    id:panelId,type:'panel',x:12,y:18,w:127,h:101.6,fileId:'bars.svg',fileKind:'svg',
    nativeW:127,nativeH:101.6,script:'month.R',overrides:snapshot.overrides,
  })
})
resetPreview()
useViewportStore.setState({zoom:1,panX:0,panY:0,originX:0,originY:0,viewW:W,viewH:H})
useUiStore.setState({tool:'select', snapEnabled:false,elementPanelId:panelId,selectedGids:[],status:null})
useSelectionStore.getState().clear()
useInteractionStore.getState().end()
useRenderStore.getState().clear()
useRenderStore.setState({ render: async (...args)=>{ renders.push(JSON.stringify(args).slice(0,200)) } })
useQuickEdit.getState().close()
seedExactRender(panel(),snapshot.manifest,{svg:snapshot.svg})
useDocumentStore.setState({past:[],future:[]})
function Workspace() {
  const p=useDocumentStore(s=>s.doc.objects.find(o=>o.id===panelId))!
  return <div style={{width:1470,height:880,display:'grid',gridTemplateColumns:'290px 800px 380px',background:'white'}}>
    <aside id="tree" style={{height:850,position:'relative',overflow:'auto'}}><ElementTree chrome="bare"/></aside>
    <section id="drawing" style={{width:W,height:H,position:'relative',overflow:'visible'}}>
      <div data-object-id={panelId} style={{position:'absolute',left:mmToWorld(p.x),top:mmToWorld(p.y),width:mmToWorld(p.w),height:mmToWorld(p.h)}}>
        <PanelView obj={p}/>
      </div>
      <OverlaySvg/>
    </section>
    <aside id="inspector" style={{height:850,position:'relative',overflow:'auto'}}><ElementInspector panel={p}/></aside>
  </div>
}
createRoot(document.getElementById('root')!).render(<IconProvider><TooltipProvider><Workspace/></TooltipProvider></IconProvider>)
Object.assign(window,{
  proof:{
    selected:()=>useUiStore.getState().selectedGids,
    overrides:()=>panel().overrides, renders, snap:snapshot,
    stack:(x,y)=>pickElementStack(snapshot.manifest,x,y).map(m=>m.gid),
    previewTargets:()=>{
      const svg=document.querySelector('[data-element-svg="actual"] svg')!
      const got=svgPreviewTargets(svg,snapshot.series,'style')
      return {mapped:got?.mapped,nodes:got?.nodes.map(n=>n.id),role: snapshot.manifest.elements.find(e=>e.gid===snapshot.series)?.role,hasParent:!!svg.querySelector('[id="'+snapshot.series+'"]')}
    },
  }
})
