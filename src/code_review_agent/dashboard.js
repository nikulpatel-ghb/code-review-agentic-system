
const icons = {
 layers:'<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
 bug:'<path d="M8 8h8v9a4 4 0 0 1-8 0V8Zm1-3 3 3 3-3M3 9h5m8 0h5M3 14h5m8 0h5M4 20l4-3m8 0 4 3M12 8v12"/>',
 shield:'<path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6l8-3Z"/><path d="M12 8v5m0 3h.01"/>',
 flask:'<path d="M9 3h6m-5 0v7L4 20c-.3.5 0 1 1 1h14c1 0 1.3-.5 1-1l-6-10V3M8 14h8"/>',
 check:'<path d="m5 12 4 4L19 6"/>',
 clock:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
 sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1"/>',
 moon:'<path d="M20 15a9 9 0 0 1-11-11 9 9 0 1 0 11 11Z"/>',
 play:'<path d="m8 4 12 8-12 8V4Z"/>',
 settings:'<path d="m9 3-1 3-3 1-2 4 2 2v4l4 2 3-1 3 1 4-2v-4l2-2-2-4-3-1-1-3H9Z"/><circle cx="12" cy="11" r="3"/>',
 branch:'<circle cx="6" cy="4" r="2"/><circle cx="18" cy="6" r="2"/><circle cx="6" cy="20" r="2"/><path d="M6 6v12m0-4c0-5 12 0 12-6"/>',
 file:'<path d="M5 3h9l5 5v13H5V3Zm9 0v6h5M8 13h8M8 17h6"/>',
 users:'<circle cx="9" cy="7" r="3"/><path d="M3 21v-4a6 6 0 0 1 12 0v4M16 4a3 3 0 0 1 0 6m2 3a5 5 0 0 1 3 4v4"/>',
 search:'<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>',
 download:'<path d="M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6"/>',
 close:'<path d="m6 6 12 12M18 6 6 18"/>',
 arrow:'<path d="m9 5 7 7-7 7"/>',
 info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10h.01"/>',
 alert:'<path d="m12 3 10 18H2L12 3Zm0 6v5m0 3h.01"/>'
};
const svg = (name) => '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'+(icons[name] || icons.file)+'</svg>';
const escape = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const statusLabel = status => ({created:'Ready',pending:'Pending',awaiting_human:'Awaiting approval',complete:'Complete',completed:'Completed',running:'Running',partial:'Partial',stopped:'Stopped',failed:'Failed',approved:'Approved',dismissed:'Rejected'}[status] || status);
const badge = status => '<span class="badge '+escape(status)+'">'+svg(status==='completed'||status==='complete'||status==='approved'?'check':status==='failed'||status==='dismissed'?'close':'clock')+escape(statusLabel(status))+'</span>';
const seconds = ms => ms == null ? '—' : (ms/1000).toFixed(ms<1000?3:2)+' s';
const metric = (label,value,icon) => '<div class="metric">'+svg(icon)+'<div><small>'+escape(label)+'</small><b>'+escape(value)+'</b></div></div>';
const runNames=['N-BUG FINDER','N-VULNERABILITY FINDER','N-MISSED TEST FINDER'];
const agentIcons=['bug','shield','flask'];
const colors=['green','purple','orange'];
function elapsed(step) {
 if(step.status==='running') return '<time>'+seconds(step.live_elapsed_ms || 0)+'</time>';
 return '<time>'+seconds(step.duration_ms)+'</time>';
}
function timeline(run) {
 const steps=run.steps || [];
 const phaseTime=steps.some(s=>s.status==='running')?steps.reduce((total,s)=>total+(s.status==='running'?(s.live_elapsed_ms||0):(s.duration_ms||0)),0):run.duration_ms;
 return '<div class="timeline"><div class="timeline-label">'+svg('clock')+'Execution timeline <span class="total">Phase time: '+seconds(phaseTime)+'</span></div><div class="steps" style="--step-count:'+Math.max(steps.length,1)+'">'+steps.map(step=>'<div class="step '+escape(step.status)+'"><div class="step-icon">'+svg(step.status==='completed'?'check':step.status==='failed'?'close':'clock')+'</div><strong>'+escape(step.label)+'</strong><span class="duration">'+elapsed(step)+'</span></div>').join('')+'</div></div>';
}
function connectors(active,merge) {
 const lines=merge?['M166 0V6Q166 14 178 14H500V34','M500 0V34','M834 0V6Q834 14 822 14H500']:['M500 0V10Q500 17 488 17H178Q166 17 166 26V34','M500 0V34','M500 0V10Q500 17 512 17H822Q834 17 834 26V34'];
 return '<svg class="connectors '+(active?'active':'')+'" viewBox="0 0 1000 36" preserveAspectRatio="none" aria-label="Agent workflow connections"><defs><marker id="'+(merge?'merge':'split')+'-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="m1 1 7 4-7 4" style="stroke:var(--cyan);fill:none;stroke-width:2"/></marker></defs>'+lines.map((d,i)=>'<path class="'+(i===1?'':'side')+'" d="'+d+'" '+(merge&&i!==1?'':'marker-end="url(#'+(merge?'merge':'split')+'-arrow)"')+'/><path class="flow '+(i===1?'':'side')+'" d="'+d+'"/>').join('')+'</svg>';
}
function miniSteps(run,index) {
 const steps=run.steps || [];
 const render=step=>'<div class="mini-step '+escape(step.status)+'"><span class="mini-icon">'+svg(step.status==='completed'?'check':step.status==='failed'?'close':'clock')+'</span><span class="step-text">'+escape(step.label)+'</span>'+elapsed(step)+'</div>';
 const start=steps.findIndex(step=>step.status==='running');
 const visible=start>=0?steps.slice(Math.max(0,start-2),start+1):steps.slice(-3);
 return visible.map(render).join('')+(steps.length>3?'<details class="task-history" id="tasks-'+index+'"><summary>All '+steps.length+' executed tasks</summary><div class="task-scroll">'+steps.map(render).join('')+'</div></details>':'');
}
function agentCard(run,index) {
 const stats=[['Candidates',run.candidate_finding_ids.length],['Accepted',run.accepted_finding_ids.length],['Verified',run.verified_finding_ids.length],['Input files',run.input_files.length],['Outputs',run.verified_finding_ids.length]];
 return '<article class="panel agent '+colors[index]+'" data-agent="'+index+'"><header class="panel-top"><div class="panel-title"><span class="iconbox">'+svg(agentIcons[index])+'</span><div><h2>'+runNames[index]+'</h2><p>'+escape(['Detects behavioral defects and logic errors','Finds security-sensitive code patterns','Identifies missing regression tests'][index])+'</p></div></div>'+badge(run.status)+'</header><div class="agent-metrics">'+stats.map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join('')+'</div><div class="agent-body"><div class="timeline-label">'+svg('clock')+'Execution timeline<span class="total">'+seconds(run.duration_ms)+'</span></div>'+miniSteps(run,index)+(run.error?'<p class="notice error">'+escape(run.error)+'</p>':'')+'</div><div class="io-summary">Input: '+run.input_files.length+' files · Output: '+run.candidate_finding_ids.length+' candidates</div></article>';
}
function findingMarkup(f) {
 const url='https://github.com/'+f.repository.replace('https://github.com/','')+'/blob/'+f.commit_sha+'/'+f.path+'#L'+f.start_line;
 return '<details class="finding-item"><summary><span class="chip '+escape(f.severity)+'">'+escape(f.severity)+'</span> '+escape(f.title)+'</summary><div class="finding-detail"><p><b>'+escape(f.agent_name)+'</b> · '+escape(f.verdict)+' · '+escape(f.confidence)+' confidence</p><a target="_blank" rel="noopener noreferrer" href="'+escape(url)+'">'+escape(f.path)+':'+f.start_line+'–'+f.end_line+'</a><p><b>Evidence:</b> '+escape(f.evidence)+'</p><p><b>Trigger:</b> '+escape(f.trigger)+'</p><p><b>Impact:</b> '+escape(f.impact)+'</p><p><b>Original code</b></p><pre>'+escape(f.original_code || 'See pinned GitHub lines above.')+'</pre><p><b>Suggested code / remediation</b></p><pre>'+escape(f.suggested_code||f.recommendation)+'</pre><p><b>Suggested test:</b> '+escape(f.suggested_test)+'</p><p class="hint">'+escape(f.verification_notes)+'</p></div></details>';
}
// Reconcile the existing tree instead of clearing the dashboard on every poll.
// Stable nodes preserve focus, scroll, animations and open task histories.
function syncChildren(target, source) {
 const next=[...source.childNodes];
 for(let i=0;i<next.length;i++) {
  const wanted=next[i], current=target.childNodes[i];
  if(!current) {target.appendChild(wanted.cloneNode(true));continue;}
  if(current.nodeType!==wanted.nodeType || current.nodeName!==wanted.nodeName) {
   current.replaceWith(wanted.cloneNode(true));continue;
  }
  if(wanted.nodeType===3) {if(current.nodeValue!==wanted.nodeValue)current.nodeValue=wanted.nodeValue;continue;}
  if(wanted.nodeType!==1)continue;
  for(const attr of [...current.attributes])if(!wanted.hasAttribute(attr.name))current.removeAttribute(attr.name);
  for(const attr of [...wanted.attributes])if(current.getAttribute(attr.name)!==attr.value)current.setAttribute(attr.name,attr.value);
  if(current.tagName==='INPUT' && current.type==='checkbox')current.checked=wanted.checked;
  syncChildren(current,wanted);
 }
 while(target.childNodes.length>next.length)target.lastChild.remove();
}
export default function(component) {
 const {parentElement,data}=component;
 const setTriggerValue=(name,value)=>component.setTriggerValue(name,{...value,id:crypto.randomUUID()});
 const root=parentElement.querySelector('#review-root');
 const previous=root.querySelector('.dashboard');
 const currentTheme=previous?.classList.contains('dark')?'dark':'light';
 const theme=root.dataset.theme || data.theme || currentTheme;
 const advancedOpen=root.querySelector('#settings-panel') ? !root.querySelector('#settings-panel').hidden : false;
 const openDetails=new Set([...root.querySelectorAll('details[open]')].map(el=>el.id).filter(Boolean));
 const draftUrl=root.querySelector('#repo-url')?.value || data.repository;
 const limits={...data.limits};
 for(const key of ['max_files','max_file_bytes','max_total_bytes']) {
  const node=root.querySelector('[name="'+key+'"]'); if(node) limits[key]=Number(node.value);
 }
 const state=data.review;
 const active=data.running;
 const runs=state.agent_runs || [];
 const byName=name=>runs.find(r=>r.agent_name===name) || data.empty_runs.find(r=>r.agent_name===name);
 const orch=byName('N-ORCHESTRATOR'),validator=byName('N-OUTPUT VALIDATOR');
 const findings=state.verified_findings || [];
 const counts=severity=>findings.filter(f=>f.severity===severity).length;
 const decision=state.approval || 'pending';
 const footerStatus=decision==='dismissed'?'dismissed':state.status;
 const totalCandidates=(state.all_candidate_findings?.length || state.candidate_findings.length);
 const canDecide=!active && !!state.commit_sha && decision==='pending';
 const shown=state.status==='created'?'Ready for review':statusLabel(state.status);
 const chips=['critical','high','medium','low','info'].filter(k=>counts(k)>0 || ['high','medium','low'].includes(k)).map(k=>'<span class="chip '+k+'">'+counts(k)+' '+k.charAt(0).toUpperCase()+k.slice(1)+'</span>').join('');
 const selected={...data.integrations};
 const configVersion=JSON.stringify({integrations:data.integrations,feedback:data.feedback});
 const preserveDraft=root.dataset.configVersion===configVersion;
 for(const key of Object.keys(selected)) {
  const input=root.querySelector('[name="integration-'+key+'"]'); if(input&&preserveDraft) selected[key]=input.checked;
 }
 const feedback=(preserveDraft?root.querySelector('[name="memory-feedback"]')?.value:undefined) ?? data.feedback ?? '';
 const used=state.integrations_used || [];
 const labels={langchain:'LangChain',langgraph:'LangGraph',mem0:'Mem0'};
 const integrationMarkup=Object.entries(selected).map(([name,enabled])=>'<label class="integration">'+labels[name]+'<input type="checkbox" role="switch" name="integration-'+name+'" aria-label="Enable '+labels[name]+'" title="'+(!data.integration_availability[name]?'Dependency unavailable':labels[name])+'" '+(enabled?'checked ':'')+((active||!data.integration_availability[name])?'disabled ':'')+'></label>').join('');
 const markup='<div class="dashboard '+theme+'"><div class="top"><h1>N-Code Review Agentic System</h1><div class="theme-switch" role="group" aria-label="Color theme"><button type="button" aria-label="Light mode" data-theme="light" class="'+(theme==='light'?'active':'')+'">'+svg('sun')+'</button><button type="button" aria-label="Dark mode" data-theme="dark" class="'+(theme==='dark'?'active':'')+'">'+svg('moon')+'</button></div></div>'+
 '<div class="controls"><div class="url-field"><label for="repo-url" class="url-label">Repository URL</label><div class="url-wrap">'+svg('branch')+'<input id="repo-url" aria-label="Repository URL" value="'+escape(draftUrl)+'" placeholder="https://github.com/owner/repository" '+(active?'disabled':'')+'></div></div><button class="btn primary" id="execute" '+(active?'disabled':'')+'>'+svg(active?'clock':'play')+(active?'Review in progress…':'Run Read-Only Review')+'</button><div class="advanced-wrap"><button class="btn" id="advanced-button" aria-expanded="'+advancedOpen+'" aria-controls="settings-panel">'+svg('settings')+'Advanced '+svg('arrow')+'</button><div class="settings" id="settings-panel" '+(advancedOpen?'':'hidden')+'><h3>Advanced settings</h3><p class="hint">Adjust the bounded review scope. Files and code remain read-only.</p><label class="field">Maximum files<input name="max_files" type="number" min="1" max="1000" value="'+limits.max_files+'" '+(active?'disabled':'')+'></label><label class="field">Per-file bytes<input name="max_file_bytes" type="number" min="1000" max="2000000" step="1000" value="'+limits.max_file_bytes+'" '+(active?'disabled':'')+'></label><label class="field">Total bytes<input name="max_total_bytes" type="number" min="10000" max="20000000" step="10000" value="'+limits.max_total_bytes+'" '+(active?'disabled':'')+'></label><h3>Central Integration</h3><div class="integration-row">'+integrationMarkup+'</div><label class="field">Feedback to remember after your decision<textarea name="memory-feedback" maxlength="2000" '+(active?'disabled':'')+'>'+escape(feedback)+'</textarea></label><label class="field">Restore saved review ID<input name="saved-review-id" placeholder="Full review ID from audit" '+(active?'disabled':'')+'></label><button type="button" class="btn" id="restore-review" '+(active?'disabled':'')+'>Restore checkpoint</button><p class="hint">Selected integrations apply when you start a review. LangChain sends bounded source to the configured model. LangGraph saves local checkpoints. Mem0 retrieves preferences and saves only your explicit feedback after a decision.</p><p class="hint">GitHub authentication: '+(data.github_token?'configured on server':'public access; authenticated reads available through GITHUB_TOKEN')+'</p><p class="hint">No source code is executed. Unscanned files and static-analysis limitations are recorded in the audit.</p></div></div></div>'+
 (data.error?'<div role="alert" class="notice error">'+escape(data.error)+'</div>':'')+
 (state.status==='partial'?'<div class="notice">Partial review: some eligible files were not scanned. See Scope and audit trail for the exact limits and failures.</div>':'')+
 '<section class="panel orchestrator"><header class="panel-top"><div class="panel-title"><span class="iconbox">'+svg('layers')+'</span><div><h2>N-ORCHESTRATOR</h2><p>Multi-agent code review orchestrator</p></div></div><div class="metrics"><div class="metric"><div><small>Status</small>'+badge(orch.status)+'</div></div>'+metric('Pinned commit',state.commit_sha?.slice(0,10)||'—','branch')+metric('Files read',state.files_read.length,'file')+metric('Batches',state.batches.length,'layers')+metric('Specialists',3,'users')+'</div></header>'+timeline(orch)+'</section>'+
 connectors(active,false)+'<section class="agent-grid" aria-label="Specialist agents">'+runNames.map((name,index)=>agentCard(byName(name),index)).join('')+'</section>'+connectors(active,true)+
 '<section class="panel validator"><header class="panel-top"><div class="panel-title"><span class="iconbox">'+svg('check')+'</span><div><h2>N-OUTPUT VALIDATOR</h2><p>Validates, merges, and prepares results for human review</p></div></div><div class="metrics"><div class="metric"><div><small>Status</small>'+badge(validator.status)+'</div></div>'+metric('Total inputs',validator.input_finding_ids.length,'file')+metric('Validated',validator.accepted_finding_ids.length,'file')+metric('Rejected',validator.rejected_count,'alert')+metric('Final outputs',findings.length,'check')+metric('Runtime',seconds(validator.duration_ms),'clock')+'</div></header>'+timeline(validator)+
 '<details class="outputs" id="outputs" open><summary>Agent-level outputs</summary><div class="table-wrap"><table><thead><tr><th>Agent</th><th>Status</th><th>Input summary</th><th>Output summary</th></tr></thead><tbody>'+runNames.map((name,i)=>{const run=byName(name);return '<tr><td><span class="output-agent">'+svg(agentIcons[i])+name+'</span></td><td>'+badge(run.status)+'</td><td>'+run.input_files.length+' files · '+state.batches.length+' batches</td><td>'+run.candidate_finding_ids.length+' candidates · '+run.verified_finding_ids.length+' retained outputs</td></tr>';}).join('')+'</tbody></table></div></details></section>'+
 '<div class="bottom"><section class="panel"><header class="panel-top"><div class="panel-title"><span class="iconbox">'+svg('users')+'</span><div><h2>Human approval</h2><p>Review findings and approve the final results</p></div></div>'+badge(decision)+'</header><div class="approval-body"><div class="approval-numbers"><div class="approval-number"><span>Candidate findings</span><b>'+totalCandidates+'</b></div><div class="approval-number"><span>Final findings</span><b>'+(decision==='approved'?findings.length:'—')+'</b></div></div><div class="approval-actions"><button id="approve" class="btn approve" '+(!canDecide||decision==='approved'?'disabled':'')+'>'+svg('check')+'Approve & Finalize</button><button id="reject" class="btn" '+(!canDecide||decision==='dismissed'?'disabled':'')+'>'+svg('close')+'Reject</button></div></div></section>'+
 '<section class="panel"><header class="panel-top"><div class="panel-title"><span class="iconbox">'+svg('search')+'</span><div><h2>Findings</h2><p>Aggregated results from all agents</p></div></div><button id="download" class="download" aria-label="Download Excel results" title="Download two-sheet Excel report" '+(!data.excel?'disabled':'')+'>'+svg('download')+'</button></header><div class="finding-counts"><div class="finding-total">'+svg('file')+'<div><b>'+findings.length+'</b><br>Total findings</div></div><div class="chips">'+chips+'</div></div>'+(findings.length?'<details class="findings-list" id="findings-detail"><summary>Inspect '+findings.length+' findings</summary>'+findings.map(findingMarkup).join('')+'</details>':'<p class="hint" style="padding:0 12px">'+(state.commit_sha?'No candidate patterns found in the scanned scope. This is not proof the repository is defect-free.':'Findings will appear after execution.')+'</p>')+'</section></div>'+
 '<details class="audit" id="audit"><summary>Scope and audit trail</summary><p class="hint" style="padding:8px 12px">'+(state.scope_notes||[]).map(escape).join('<br>')+'</p><pre>'+escape(JSON.stringify({review_id:state.review_id,integrations:state.integrations,integrations_used:used,model_calls:state.model_calls,model_usage:state.model_usage,memory_context:state.memory_context,repository:state.repository,commit_sha:state.commit_sha,scope_policy:state.scope_policy,budget:state.budget,files_read:state.files_read,files_skipped:state.files_skipped,tool_failures:state.tool_failures,events:state.events},null,2))+'</pre></details>'+
 '<footer class="footer">'+svg('info')+'<span>Review ID: '+escape(state.review_id?.slice(0,12)||'—')+'</span><span>Commit: '+escape(state.commit_sha?.slice(0,10)||'—')+'</span><span>Mode: read-only</span><span>Engine: '+(state.integrations?.langchain?'LangChain model':'static analysis')+'</span>'+badge(footerStatus)+'</footer></div>';
 const template=root.ownerDocument.createElement('template');
 template.innerHTML=markup;
 syncChildren(root,template.content);
 root.dataset.theme=theme;
 root.dataset.configVersion=configVersion;
 const saveIntegrationSettings=()=>{
  const integrations={};
  for(const key of Object.keys(selected)) integrations[key]=root.querySelector('[name="integration-'+key+'"]').checked;
  setTriggerValue('action',{type:'integrations',integrations,feedback:root.querySelector('[name="memory-feedback"]').value});
 };
 root.querySelectorAll('[name^="integration-"]').forEach(input=>input.onchange=()=>{
  const name=input.name.slice('integration-'.length);
  saveIntegrationSettings();
 });
 root.querySelector('[name="memory-feedback"]').onchange=saveIntegrationSettings;
 for(const id of openDetails) {const el=root.querySelector('#'+id);if(el) el.open=true;}
 const dashboard=root.querySelector('.dashboard');
 root.querySelectorAll('[data-theme]').forEach(button=>button.onclick=()=>{
  const next=button.dataset.theme; root.dataset.theme=next;
  dashboard.classList.toggle('dark',next==='dark'); dashboard.classList.toggle('light',next==='light');
  root.querySelectorAll('[data-theme]').forEach(b=>b.classList.toggle('active',b.dataset.theme===next));
  setTriggerValue('action',{type:'theme',theme:next});
 });
 root.querySelector('#advanced-button').onclick=()=>{
  const panel=root.querySelector('#settings-panel'); panel.hidden=!panel.hidden;
  root.querySelector('#advanced-button').setAttribute('aria-expanded',String(!panel.hidden));
 };
 root.querySelector('#execute').onclick=()=>{
  const requested={};
  for(const key of ['max_files','max_file_bytes','max_total_bytes']) {
   const input=root.querySelector('[name="'+key+'"]'); if(!input.reportValidity()) return;
   requested[key]=Number(input.value);
  }
  const integrations={}; for(const key of Object.keys(selected)) integrations[key]=root.querySelector('[name="integration-'+key+'"]').checked;
  setTriggerValue('action',{type:'run',repository:root.querySelector('#repo-url').value,limits:requested,integrations,feedback:root.querySelector('[name="memory-feedback"]').value});
 };
 root.querySelector('#repo-url').onkeydown=e=>{if(e.key==='Enter')root.querySelector('#execute').click();};
 root.querySelector('#restore-review').onclick=()=>setTriggerValue('action',{type:'restore',review_id:root.querySelector('[name="saved-review-id"]').value.trim()});
 root.querySelector('#approve').onclick=()=>setTriggerValue('action',{type:'approve'});
 root.querySelector('#reject').onclick=()=>setTriggerValue('action',{type:'reject'});
 if(data.excel){
  const button=root.querySelector('#download');
  const link=root.ownerDocument.createElement('a');
  link.id='download';link.className='download';link.href=new URL(data.excel,root.ownerDocument.baseURI).href;
  link.download='review-'+state.review_id+'.xlsx';link.setAttribute('aria-label','Download Excel results');
  link.title='Download two-sheet Excel report';link.innerHTML=svg('download');button.replaceWith(link);
 }
 if(root._timer)clearInterval(root._timer);
 root._timer=null;
}

