// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const riskStatus=document.querySelector('#risk-progress'),riskActions=document.querySelector('#risk-actions');
const riskText=document.querySelector('#risk-text'),riskVersion=document.querySelector('#risk-version');
let riskState=null,riskCheck=0,leftRisk=false,workspacePromise=null;
const riskChannel=typeof BroadcastChannel==='function'?new BroadcastChannel('nexus-owner-risk'):null;

async function consentCall(data){
  const res=await fetch('/consent',{method:data?'POST':'GET',headers:{'X-Nexus-Key':token,'Content-Type':'application/json'},
    body:data?JSON.stringify(data):undefined});
  if(!res.ok){
    if(res.status===409)throw Object.assign(Error('Rozhodnutie alebo znenie sa medzičasom zmenilo.'),{stale:true});
    if(res.status===403)throw Object.assign(Error(),{ownerExpired:true});
    throw Error('Súhlas sa nepodarilo overiť. Konzola ostáva zatvorená.');
  }
  return res.json();
}
function lockScreen(message){
  document.body.setAttribute('data-risk-pending','');
  document.querySelectorAll('body > .skip, header a.rd-header__logo').forEach(a=>a.setAttribute('href','#risk-title'));
  riskActions.hidden=true;
  document.querySelector('#risk-details').hidden=true;
  riskStatus.textContent=message;
}
async function verifyRisk(recovered=false){
  if(leftRisk)return;
  const stamp=++riskCheck;
  try{
    const state=await consentCall();
    if(stamp!==riskCheck || leftRisk)return;
    riskState=state;
    if(state.accepted){
      if(!workspacePromise)workspacePromise=openWorkspace().catch(err=>{workspacePromise=null;throw err;});
      await workspacePromise;
      if(stamp===riskCheck && !leftRisk){
        document.body.removeAttribute('data-risk-pending');
        if(db.mode==='qa')endOwnerTerminal();else authorizedTerminal();
        document.querySelectorAll('body > .skip, header a.rd-header__logo').forEach(a=>a.setAttribute('href','#content'));
      }
      return;
    }
    endOwnerTerminal();
    const opening=!document.body.hasAttribute('data-risk-pending') || !riskText.childElementCount;
    lockScreen('Pred otvorením pracovného priestoru si prečítaj upozornenie a vyber jednu možnosť.');
    riskText.replaceChildren();
    for(const paragraph of state.text.split(/\n\s*\n/)){
      add(add(riskText,'p'),'span',paragraph).className='rd-text-underlay';
    }
    riskVersion.textContent='SHA-256 · '+state.version;
    document.querySelector('#risk-details').hidden=false;
    riskActions.hidden=false;
    if(opening)document.querySelector('#risk-title').focus();
  }catch(e){
    if(stamp!==riskCheck)return;
    if(e.ownerExpired){
      endOwnerTerminal();
      token='';sessionStorage.removeItem('access');sessionStorage.removeItem('nx-browser-session');riskState=null;
      if(!recovered && devicePair.hasGrant()){
        lockScreen('Overuje sa pripojenie tejto karty.');
        const fresh=await devicePair.resumeTab();
        if(stamp!==riskCheck || leftRisk)return;
        if(fresh){token=fresh;return verifyRisk(true);}
      }
      // A stale workspace belongs to the previous authorized session.
      if(workspacePromise){location.replace('/');return;}
      await showBrowserPair(true);
    }else lockScreen(e.message);
  }
}
function leaveRisk(){
      endOwnerTerminal();
      const personal=devicePair.hasGrant();devicePair.forgetTab();
      if((personal || sessionStorage.getItem('nx-browser-session')==='1') && token){
        void fetch('/browser/logout',{method:'POST',headers:{'X-Nexus-Key':token},
          redirect:'error',cache:'no-store',referrerPolicy:'no-referrer'}).catch(()=>{});
      }
      sessionStorage.removeItem('nx-browser-session');
      leftRisk=true;token='';sessionStorage.removeItem('access');
      riskText.replaceChildren();riskVersion.textContent='';
      lockScreen('Odišiel si bez súhlasu. Ak sa budeš chcieť vrátiť, otvor konzolu znova cez svoj spúšťač.');
}

async function decideRisk(decision){
  if(!riskState || riskActions.hidden)return;
  const shown=riskState;
  ++riskCheck;
  lockScreen('Ukladá sa tvoje rozhodnutie…');
  try{
    await consentCall({version:shown.version,sequence:shown.sequence,decision});
    riskChannel?.postMessage('changed');
    if(decision==='decline'){leaveRisk();return;}
    await verifyRisk();
  }catch(e){if(decision==='decline'){leaveRisk();return;}if(e.stale)await verifyRisk();else{lockScreen(e.message);riskActions.hidden=false;}}
}
document.querySelector('#risk-accept').onclick=()=>decideRisk('accept');
document.querySelector('#risk-decline').onclick=()=>decideRisk('decline');
if(riskChannel)riskChannel.onmessage=()=>{if(token&&!leftRisk)verifyRisk();};
window.addEventListener('focus',()=>{if(token&&riskState&&!leftRisk)verifyRisk();});
