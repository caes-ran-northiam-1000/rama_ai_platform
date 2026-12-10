import { useState } from 'react'
import { useAppActions } from '../../lib/store/AppStore'
const steps=[['Welcome to Rama','An edge-to-edge research workspace: chat, sources, evidence and deliverables in one calm surface.'],['Ask with context','Attach files, paste links, mention @sources, and choose scope, depth and response format before you send.'],['Work the evidence','Open citations in the reader, highlight in five colors, compare sources and inspect the evidence map.'],['Ship deliverables','Turn replies into briefs, tables or checklists, track decisions, risks and milestones, then export.']]
export default function Onboarding(){
 const a=useAppActions(),[i,setI]=useState(0)
 return <div className="command-overlay onboarding"><div className="command onboarding-card" role="dialog" aria-modal="true">
  <div className="composer-titlebar onboarding-titlebar"><span className="composer-title">Welcome to Rama</span><span className="eyebrow onboarding-step">Step {i+1} of {steps.length}</span></div>
  <h2>{steps[i][0]}</h2><p>{steps[i][1]}</p>
  <div className="onboarding-actions"><button className="btn" onClick={a.dismissOnboarding}>Skip</button>{i>0&&<button className="btn" onClick={()=>setI(i-1)}>Back</button>}{i<steps.length-1?<button className="btn primary" onClick={()=>setI(i+1)}>Next</button>:<button className="btn primary" onClick={a.dismissOnboarding}>Start</button>}</div>
 </div></div>
}
