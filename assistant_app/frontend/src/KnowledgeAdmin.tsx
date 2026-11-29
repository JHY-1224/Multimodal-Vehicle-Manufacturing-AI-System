import {useEffect,useRef,useState} from 'react';
import './knowledge.css';

type Item=Record<string,any>;
type ReviewTarget={version:number;revisionId:string;filename:string};
let csrf='';
export async function knowledgeApi<T=any>(path:string,init:RequestInit={}):Promise<T>{
  const headers=new Headers(init.headers);
  if(init.body&&!(init.body instanceof FormData))headers.set('Content-Type','application/json');
  if(init.method&&init.method!=='GET')headers.set('X-Knowledge-CSRF',csrf);
  const response=await fetch('/api/assistant/knowledge'+path,{...init,headers,credentials:'same-origin'});
  const result=await response.json();
  if(!response.ok)throw Object.assign(new Error(result.detail?.message||'知识库请求失败'),{status:response.status});
  if(result.csrf_token)csrf=result.csrf_token;
  return result;
}
const stateLabels:Record<string,string>={queued:'排队中',parsing:'解析原件',analyzing:'读取图片区域',ready:'可检索',failed:'解析失败',unknown:'调用结果待核对',awaiting_model:'等待视觉服务',awaiting_budget:'等待推理额度',source:'原文／模型观察·未经确认',pending:'待人工确认',published:'人工已确认',rejected:'已驳回',retired:'历史版本'};
const semanticLabels:Record<string,string>={disabled:'未启用',queued:'等待生成',indexing:'生成中',ready:'已完成',partial:'限定范围已完成',withdrawn:'已撤回',unknown:'结果待核对',failed:'处理失败',awaiting_budget:'等待额度'};
const post=(value:unknown)=>({method:'POST',body:JSON.stringify(value)});

function SourceContent({text}:{text:string}){
 try{
  const value=JSON.parse(text);
  if(value&&Array.isArray(value.visible_observations))return <div><ul>{value.visible_observations.map((v:string,i:number)=><li key={i}>{v}</li>)}</ul>{value.extracted_fields?.length>0&&<table><thead><tr><th>字段</th><th>原始文字</th><th>位置／状态</th></tr></thead><tbody>{value.extracted_fields.map((f:Item,i:number)=><tr key={i}><td>{f.label}</td><td>{f.raw_text??'未读出'}</td><td>{f.location} · {f.status==='readable'?'可读':'待核对'}</td></tr>)}</tbody></table>}{[...(value.uncertain_items||[]),...(value.missing_context||[]),...(value.warnings||[])].map((v:string,i:number)=><p className="kb-note" key={i}>{v}</p>)}<details><summary>查看完整识读结构与调用记录</summary><pre>{text}</pre></details></div>;
 }catch{/* Plain source text stays verbatim. */}
 return <pre>{text}</pre>;
}

function SourceLabels({metadata}:{metadata:any}){
 let info=metadata;try{if(typeof info==='string')info=JSON.parse(info);}catch{return null;}
 if(!info)return null;
 return <>{info.source_caption&&<small>来源介绍（待核验）：{info.source_caption}</small>}{info.tags?.length>0&&<small>来源分类（待核验）：{info.tags.join('、')}</small>}</>;
}

export default function KnowledgeAdmin(){
 const [me,setMe]=useState<Item|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const [initializing,setInitializing]=useState(true),[loginRequired,setLoginRequired]=useState(false);
 const labels:Record<string,string>={...stateLabels,...(me?.auth_required?{pending:'待独立审核',published:'人工审核通过'}:{})};
 const [bases,setBases]=useState<Item[]>([]),[base,setBase]=useState(''),[view,setView]=useState('records');
 const [records,setRecords]=useState<Item[]>([]),[total,setTotal]=useState(0),[page,setPage]=useState(1),[state,setState]=useState('');
 const [batches,setBatches]=useState<Item[]>([]),[batchFilter,setBatchFilter]=useState('');
 const [needsReview,setNeedsReview]=useState(false);
 const [detail,setDetail]=useState<Item|null>(null),[correction,setCorrection]=useState(''),[reason,setReason]=useState('');
 const [correct,setCorrect]=useState(''),[incorrect,setIncorrect]=useState('');
 const [query,setQuery]=useState(''),[hits,setHits]=useState<Item[]>([]),[status,setStatus]=useState<Item|null>(null);
 const [searched,setSearched]=useState(false);
 const [members,setMembers]=useState<Item|null>(null),[audit,setAudit]=useState<Item[]>([]);
 const [files,setFiles]=useState<{file:File;key:string;state:string;error?:string}[]>([]),[manifest,setManifest]=useState<Record<string,Item>>({});
 const [batchTitle,setBatchTitle]=useState('图片资料 '+new Date().toLocaleDateString('zh-CN'));
 const [selected,setSelected]=useState<Map<string,ReviewTarget>>(new Map()),[bulkReason,setBulkReason]=useState('');
 const uploadBatch=useRef(''),folder=useRef<HTMLInputElement>(null),currentBase=useRef(base);currentBase.current=base;
 const canEdit=!!me?.admin||bases.find(b=>b.id===base)?.role==='editor';
 const canReview=!!me?.admin||bases.find(b=>b.id===base)?.role==='reviewer';
 async function run(fn:()=>Promise<void>){setBusy(true);setError('');try{await fn();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 async function initialize(){const user=await knowledgeApi('/me');setMe(user);const rows=await knowledgeApi<Item[]>('/bases');setBases(rows);setBase(old=>rows.some(r=>r.id===old)?old:rows[0]?.id||'');}
 async function start(){setInitializing(true);setError('');try{await initialize();setLoginRequired(false);}catch(e){if((e as Error&{status?:number}).status===401)setLoginRequired(true);else setError((e as Error).message);}finally{setInitializing(false);}}
 useEffect(()=>{void start();folder.current?.setAttribute('webkitdirectory','');},[]);
 useEffect(()=>{folder.current?.setAttribute('webkitdirectory','');},[view,me]);
 async function load(){
  if(!base)return;const requested=base;
  const p=new URLSearchParams({base_id:base,page:String(page),page_size:'25',state,batch_id:batchFilter,
   review_state:needsReview?'needs_review':''});
  const rows=await knowledgeApi('/records?'+p);
  if(currentBase.current!==requested)return;
  setRecords(rows.items);setTotal(rows.total);
  setBatches(await knowledgeApi('/batches?base_id='+base));
  setStatus(await knowledgeApi('/status'));
 }
 useEffect(()=>{setDetail(null);setHits([]);setSearched(false);setSelected(new Map());uploadBatch.current='';setFiles([]);setManifest({});},[base]);
 useEffect(()=>{const id=new URLSearchParams(location.search).get('record');if(me&&base&&id)void run(()=>open(id));},[me?.id,base]);
 useEffect(()=>{if(!me||!base)return;let alive=true;const refresh=()=>load().catch(e=>{if(alive)setError(e.message);});refresh();const timer=setInterval(refresh,3000);return()=>{alive=false;clearInterval(timer);};},[me,base,page,state,batchFilter,needsReview]);
 async function open(id:string){
  setDetail(await knowledgeApi('/records/'+id));
  setCorrection('');setCorrect('');setIncorrect('');setReason('');
 }
 async function submitCorrection(){
  if(!detail)return;
  await run(async()=>{
   await knowledgeApi('/records/'+detail.id+'/revisions',post({version:detail.version,text:correction,reason,
    observations:{correct,incorrect}}));
   await open(detail.id);
   await load();
  });
 }
 function selectRecord(row:Item, checked:boolean){
  setSelected(old=>{
   const next=new Map(old);
   if(checked)next.set(row.id,{version:row.version,revisionId:row.active_revision,filename:row.filename});
   else next.delete(row.id);
   return next;
  });
 }
 async function inspect(){await run(async()=>{setStatus(await knowledgeApi('/status'));setAudit(await knowledgeApi('/audit?base_id='+base));setView('status');});}
 async function upload(){await run(async()=>{
  if(!files.length)throw new Error('请先选择原件或图片文件夹');
  if(!uploadBatch.current){const result=await knowledgeApi('/batches',post({base_id:base,title:batchTitle,request_key:crypto.randomUUID()}));uploadBatch.current=result.id;}
  for(const item of files){
   if(item.state==='received')continue;item.state='uploading';setFiles([...files]);
   const key=item.file.webkitRelativePath||item.file.name;
   const metadata=manifest[key]??manifest[item.file.name]??{};
   const data=new FormData();data.append('batch_id',uploadBatch.current);data.append('request_key',item.key);data.append('metadata',JSON.stringify(metadata));data.append('file',item.file);
   try{await knowledgeApi('/uploads',{method:'POST',body:data});item.state='received';item.error='';}
   catch(e){item.state='failed';item.error=(e as Error).message;}
   setFiles([...files]);
  }
  await load();
 });}
 function addFiles(incoming:File[]){uploadBatch.current='';setFiles(incoming.map(file=>({file,key:crypto.randomUUID(),state:'waiting'})));}
 async function review(revision:Item,action:string){await run(async()=>{
  if(reason.trim().length<3)throw new Error('请填写审核理由或更正依据');
  await knowledgeApi('/records/'+detail!.id+'/review',post({version:detail!.version,revision_id:revision.id,action,reason}));
  await open(detail!.id);await load();
 });}
 async function bulkReview(){await run(async()=>{
  if(bulkReason.trim().length<3)throw new Error('请先逐项核对，并填写本次批量审核理由');
  const failures=[];
  for(const [id,target] of selected){
   try{
    await knowledgeApi('/records/'+id+'/review',post({version:target.version,revision_id:target.revisionId,action:'publish',reason:bulkReason}));
   }catch(e){failures.push(target.filename+'：'+(e as Error).message);}
  }
  setSelected(new Map());await load();if(failures.length)throw new Error('部分未通过：'+failures.join('；'));
 });}
 const tabs=[['records','资料与图片'],['import','一键导入'],['batches','导入批次'],['search','检索验证'],['status','能力与审计'],...(me?.admin?[['bases','知识库设置'],...(me.auth_required?[['users','账户与授权']]:[])]:[])];
 return <div className="kb-app">
  <header className="kb-header"><a href="/">工途智答</a><span>图文知识库管理</span><nav><a href="/" target="_blank" rel="noreferrer">打开工艺助手 ↗</a>{me?.auth_required&&<button onClick={()=>run(async()=>{await knowledgeApi('/logout',post({}));setMe(null);setLoginRequired(true);setDetail(null);})}>退出 {me.username}</button>}</nav></header>
  {!me?(initializing?<main className="kb-login"><h1>正在打开知识库…</h1></main>:!loginRequired?<main className="kb-login"><h1>知识库暂未就绪</h1><p role="alert" className="kb-error">{error||'请稍后重试'}</p><button onClick={()=>void start()}>重新打开</button></main>:<main className="kb-login"><div className="kb-eyebrow">持久知识 · 原图留存 · 人工审核</div><h1>管理整车制造图文知识</h1><p>原图与文档独立保存，聊天到期不会清除知识库。上传解析后可检索，人工审核知识与模型观察分别标识。</p>
   <form onSubmit={e=>{e.preventDefault();const data=new FormData(e.currentTarget);void run(async()=>{await knowledgeApi('/login',post({username:data.get('username'),password:data.get('password')}));await initialize();});}}>
    <label>知识库账户<input name="username" autoComplete="username" required/></label><label>密码<input name="password" type="password" autoComplete="current-password" required/></label><button className="kb-primary" disabled={busy}>登录管理后台</button>
   </form>{error&&<p role="alert" className="kb-error">{error}</p>}</main>):
  <div className="kb-layout"><aside className="kb-sidebar"><label>当前知识库<select aria-label="当前知识库" disabled={busy} value={base} onChange={e=>{setBase(e.target.value);setPage(1);setBatchFilter('');}}>{bases.map(b=><option key={b.id} value={b.id}>{b.title}</option>)}</select></label><p>{bases.find(b=>b.id===base)?.scope}</p>
   {tabs.map(([id,title])=><button key={id} className={view===id?'active':''} disabled={busy} onClick={()=>{setView(id);if(id==='status')void inspect();if(id==='users')void run(async()=>setMembers(await knowledgeApi('/users')));}}>{title}</button>)}
   <div className="kb-sidebar-note">原文与观察可即时检索<br/>{me.auth_required?'正式知识需独立审核':'纠错内容人工确认后生效'}<br/>模型参数保持原样</div>
  </aside><main className="kb-content">{error&&!detail&&<div className="kb-error" role="alert">{error}<button onClick={()=>setError('')}>关闭</button></div>}
   <div className="kb-heading"><div className="kb-eyebrow">FACTORY KNOWLEDGE</div><h1>{tabs.find(t=>t[0]===view)?.[1]}</h1><p>图片作为独立资料管理，原图、局部、来源、模型观察与人工修订可追溯。</p></div>
   {status?.processing_paused&&<p role="status" className="kb-note">知识库后台处理已暂停。原件和已完成结果已保留，排队任务等待恢复后继续；已有知识仍可检索。</p>}
   {view==='records'&&<><div className="kb-toolbar"><select aria-label="处理状态" value={state} onChange={e=>{setState(e.target.value);setPage(1);}}><option value="">全部处理状态</option>{Object.entries(labels).filter(([k])=>['queued','parsing','analyzing','ready','failed','unknown','awaiting_model','awaiting_budget'].includes(k)).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select><select aria-label="导入批次" value={batchFilter} onChange={e=>{setBatchFilter(e.target.value);setPage(1);}}><option value="">全部批次</option>{batches.map(b=><option value={b.id} key={b.id}>{b.title}</option>)}</select><label><input type="checkbox" checked={needsReview} onChange={e=>{setNeedsReview(e.target.checked);setPage(1);}}/> 只看待人工核对</label><button onClick={()=>run(load)}>刷新</button><span>共 {total} 条资料</span></div>
    <div className="kb-table-wrap"><table><thead><tr><th>选择</th><th>原件</th><th>识读状态</th><th>语义索引</th><th>说明</th><th>操作</th></tr></thead><tbody>{records.map(row=><tr key={row.id}><td><input type="checkbox" aria-label={'选择 '+row.filename} checked={selected.has(row.id)} disabled={!selected.has(row.id)&&(!canReview||row.active_status!=='source'||row.pending_revisions>0)} onChange={e=>selectRecord(row,e.target.checked)}/></td><td><strong>{row.filename}</strong><SourceLabels metadata={row.metadata}/><small>{new Date(row.created*1000).toLocaleString('zh-CN')}</small></td><td><span className={'kb-tag '+row.state}>{row.state==='ready'&&!row.active_status?'暂无生效正文':labels[row.state]||row.state}</span></td><td>{semanticLabels[row.semantic_state]||'待识读完成'}</td><td>{row.pending_revisions>0&&<span className="kb-tag">待确认修订 {row.pending_revisions} 份</span>}{row.detail||(status?.processing_paused?'等待后台恢复':'后台处理中')}</td><td><button onClick={()=>run(()=>open(row.id))}>查看与审核</button></td></tr>)}</tbody></table>{!records.length&&<div className="kb-empty">还没有匹配的资料。可以先导入图片、TXT、Markdown、PDF或DOCX。</div>}</div>
    <div className="kb-toolbar"><button disabled={page<=1} onClick={()=>setPage(p=>p-1)}>上一页</button><span>第 {page} 页</span><button disabled={page*25>=total} onClick={()=>setPage(p=>p+1)}>下一页</button></div>
    {canReview&&<div className="kb-panel"><h3>{me.auth_required?'批量独立审核':'批量人工确认'} · 已选 {selected.size} 项</h3><p>请逐项核对原图、识别结果和适用范围。{me.auth_required?'系统会阻止贡献者审核本人资料，并逐项保留失败。':'免登录模式可由当前使用者确认发布；记录内容和版本，不核验人员身份。'}</p><input aria-label="批量审核理由" placeholder="填写已核对的内容与依据" value={bulkReason} onChange={e=>setBulkReason(e.target.value)}/><button disabled={busy||!selected.size} onClick={bulkReview}>确认核对后发布所选项</button></div>}</>}
   {view==='import'&&<div className="kb-panel"><h2>一次导入，后台逐项处理</h2><p>支持纯图片、原始检测截图及文字文档。每个原件单独传输，已完成文件不重复上传；失败文件可保留原请求标识续接。</p>
    <label>批次名称<input value={batchTitle} onChange={e=>setBatchTitle(e.target.value)} disabled={!!uploadBatch.current||busy}/></label>
    <div className="kb-upload"><label className="kb-file">选择多个文件<input aria-label="选择知识库文件" type="file" multiple disabled={busy||!canEdit} onChange={e=>addFiles([...e.target.files||[]])}/></label><label className="kb-file">选择整个图片文件夹<input ref={folder} aria-label="选择图片文件夹" type="file" multiple disabled={busy||!canEdit} onChange={e=>addFiles([...e.target.files||[]])}/></label></div>
    <label>可选：元数据清单 JSON<input type="file" accept=".json" disabled={busy} onChange={e=>{const file=e.target.files?.[0];if(file)void run(async()=>{const value=JSON.parse(await file.text());if(!value.files||typeof value.files!=='object')throw new Error('清单需要 files 对象，以相对文件名映射元数据');setManifest(value.files);});}}/></label>
    <p className="kb-note">清单格式：files → 相对文件名 → product、batch、station、occurred_at、source_system、source_session、source_record、view、detector_version、detection_result 等。缺少的身份保持未知；相同图片可以对应不同生产事件。</p>
    <button className="kb-primary" disabled={busy||!files.length||!canEdit} onClick={upload}>{busy?'正在上传…':'一键导入／续传失败项'}</button><p>{files.filter(f=>f.state==='received').length} / {files.length} 个原件已接收。图片解读需要已核验的视觉服务；不会自动训练。</p>
    <ul className="kb-file-list">{files.map(item=><li key={item.key}><strong>{item.file.webkitRelativePath||item.file.name}</strong><span>{({waiting:'待上传',uploading:'上传中',received:'已接收',failed:'失败，保留原键'} as Record<string,string>)[item.state]}</span>{item.error&&<small>{item.error}</small>}</li>)}</ul></div>}
   {view==='batches'&&<div className="kb-cards">{batches.map(b=><button className="kb-panel" key={b.id} onClick={()=>{setBatchFilter(b.id);setPage(1);setView('records');}}><h3>{b.title}</h3><p>原件 {b.total} · 可检索 {b.ready||0} · 待处理异常 {b.attention||0}</p><small>{new Date(b.created*1000).toLocaleString('zh-CN')}</small></button>)}</div>}
   {view==='search'&&<><form className="kb-search" onSubmit={e=>{e.preventDefault();void run(async()=>{const result=await knowledgeApi('/search',post({base_ids:[base],query,limit:10}));setHits(result.items);setSearched(true);if(result.warning)setError(result.warning+'；已展示全文检索结果');});}}><input aria-label="知识库检索问题" placeholder="输入缺陷描述、批次、图中文字或工艺问题" value={query} onChange={e=>setQuery(e.target.value)} required/><button className="kb-primary" disabled={busy}>检索知识</button></form><p className="kb-note">实际使用持久全文检索。纯图片先经视觉服务生成可见信息再检索；以图找案例请在工艺助手中选择知识库并上传图片。语义向量按服务器配置启用；能力与审计页面显示当前实际状态。</p>
    {searched&&!hits.length&&<p role="status" className="kb-note">知识库没有找到足以引用的资料。</p>}{hits.map(hit=><article className="kb-panel" key={hit.id}><span className="kb-tag">{labels[hit.status]}</span><h3>{hit.filename} · 修订 {hit.number}</h3><small>{hit.location}</small><pre>{hit.text}</pre><button onClick={()=>run(()=>open(hit.record_id))}>查看原件与版本</button></article>)}</>}
   {view==='status'&&<><div className="kb-panel"><h2>实际运行能力</h2><table><tbody><tr><th>资料保存</th><td>原件、知识版本和全文索引长期持久保存</td></tr><tr><th>当前可见原件容量</th><td>{((status?.original_bytes||0)/1024**2).toFixed(1)} MiB</td></tr><tr><th>单文件上限</th><td>{(status?.file_limit||0)/1024**2} MiB</td></tr><tr><th>图文检索</th><td>文字与图片观察检索、局部外观特征匹配；相似度不代表缺陷或根因判断</td></tr><tr><th>语义向量模型</th><td>{status?.semantic_embedding==='not_configured'?'未启用；不会自动下载模型':status?.semantic_embedding+' · '+status?.semantic_dimension+'维；已配置，成功状态见各资料'}</td></tr><tr><th>批量资料云端处理</th><td>{status?.cloud_ingestion_enabled?'已明确启用':'关闭；使用本地模型'}</td></tr><tr><th>每日知识库推理额度</th><td>{status?.daily_call_limit} 次；局部识图会分别计数</td></tr><tr><th>训练与模型参数</th><td>不执行训练，不改动现有参数</td></tr></tbody></table><p>知识修订同步更新索引；备份必须同时包含数据库与原件目录。</p><details><summary>技术状态详情</summary><pre>{JSON.stringify(status,null,2)}</pre></details></div><div className="kb-panel"><h2>当前库最近审计</h2>{audit.map(a=><p key={a.id}><strong>{a.action}</strong> · {new Date(a.created*1000).toLocaleString('zh-CN')}<small>{a.target} · {a.detail}</small></p>)}</div></>}
   {view==='users'&&me.admin&&me.auth_required&&<div className="kb-panel"><h2>账户与知识库授权</h2><p>新用户默认无权访问其他库。编辑者提交，审核者独立核对；管理员也不可自审。</p><form onSubmit={e=>{e.preventDefault();const form=e.currentTarget,data=new FormData(form);void run(async()=>{await knowledgeApi('/users',post({username:data.get('username'),password:data.get('password'),base_id:base,role:data.get('role'),active:data.get('active')==='on'}));form.reset();if(data.get('username')===me.username){setMe(null);setLoginRequired(true);setDetail(null);setError('当前账户已更新，请使用新密码重新登录');return;}setMembers(await knowledgeApi('/users'));});}}><label>账号<input name="username" required/></label><label>新密码（至少14字符；已有用户留空则保留）<input name="password" type="password" autoComplete="new-password"/></label><label>当前库角色<select name="role"><option value="viewer">查看者</option><option value="editor">编辑者</option><option value="reviewer">审核者</option><option value="none">移除此库授权</option></select></label><label><input type="checkbox" name="active" defaultChecked/>账户有效</label><button className="kb-primary" disabled={busy}>保存并使旧登录失效</button></form><table><thead><tr><th>账户</th><th>状态</th><th>当前库权限</th></tr></thead><tbody>{members?.users.map((u:Item)=><tr key={u.id}><td>{u.username}</td><td>{u.active?'有效':'停用'}</td><td>{u.admin?'管理员':({viewer:'查看者',editor:'编辑者',reviewer:'审核者'} as Record<string,string>)[members.members.find((m:Item)=>m.user_id===u.id&&m.base_id===base)?.role]||'未授权'}</td></tr>)}</tbody></table></div>}
   {view==='bases'&&me.admin&&<div className="kb-panel"><h2>创建知识库</h2><p>按工厂、产线或产品整理资料。{!me.auth_required&&'免费开源版免登录，同一服务中的知识库共享使用。'}</p><form onSubmit={e=>{e.preventDefault();const form=e.currentTarget,data=new FormData(form);void run(async()=>{await knowledgeApi('/bases',post({title:data.get('title'),scope:data.get('scope')}));form.reset();await initialize();});}}><label>名称<input name="title" required/></label><label>工厂／产线及适用范围<input name="scope" required/></label><button disabled={busy}>创建知识库</button></form></div>}
  </main></div>}
  {detail&&me&&<div className="kb-backdrop"><section className="kb-drawer" role="dialog" aria-modal="true" aria-label="知识资料详情"><button className="kb-close" onClick={()=>setDetail(null)}>关闭详情 ×</button><h2>{detail.filename}</h2><span className="kb-tag">{detail.state==='ready'&&!detail.active_revision?'暂无生效正文':labels[detail.state]}</span><p>{detail.detail}</p>{error&&<p role="alert" className="kb-error">{error} <button disabled={busy} onClick={()=>run(async()=>setDetail(await knowledgeApi('/records/'+detail.id)))}>刷新版本</button></p>}{detail.semantic&&<p className="kb-note">图文语义索引：{!detail.semantic.enabled?'未启用':({queued:'等待处理',indexing:'生成语义向量',ready:'已完成',partial:'已完成限定范围索引',withdrawn:'已撤回',unknown:'结果待核对',failed:'处理失败',awaiting_budget:'等待额度'} as Record<string,string>)[detail.semantic.state]||detail.semantic.state} · {detail.semantic.detail}</p>}<a href={'/api/assistant/knowledge/records/'+detail.id+'/original'}>下载原始文件（含完整性核验）</a><details><summary>来源与处理记录</summary><pre>{JSON.stringify({metadata:detail.metadata,calls:detail.calls},null,2)}</pre></details>
   <div className="kb-previews">{detail.previews.map((name:string)=><a key={name} href={'/api/assistant/knowledge/records/'+detail.id+'/previews/'+name} target="_blank" rel="noreferrer"><img src={'/api/assistant/knowledge/records/'+detail.id+'/previews/'+name} alt={'识读副本 '+name} loading="lazy" decoding="async"/><small>{name.replace(detail.id+'-','')}</small></a>)}</div>
   {['failed','unknown','awaiting_model','awaiting_budget'].includes(detail.state)&&canEdit&&<button disabled={busy} onClick={()=>run(async()=>{if(reason.trim().length<3)throw new Error('请填写续接原因');await knowledgeApi('/records/'+detail.id+'/retry',post({version:detail.version,reason,acknowledge_unknown:detail.state==='unknown'&&confirm('原推理结果未知。确认已经核对，并接受可能产生重复推理调用后继续？')}));await open(detail.id);})}>核对后续接处理</button>}
   {detail.semantic?.enabled&&['failed','unknown','awaiting_budget'].includes(detail.semantic.state)&&canEdit&&<button disabled={busy} onClick={()=>run(async()=>{if(reason.trim().length<3)throw new Error('请填写向量续接原因');await knowledgeApi('/records/'+detail.id+'/retry-embedding',post({version:detail.version,reason,acknowledge_unknown:detail.semantic.state==='unknown'&&confirm('请确认已核对未知向量调用，并接受可能重复调用后继续')}));await open(detail.id);})}>核对后续接语义索引</button>}
   <label>修订或审核理由<input value={reason} onChange={e=>setReason(e.target.value)} placeholder="注明证据、适用范围与核对过程"/></label>
   {canEdit&&<div className="kb-panel">
    <h3>提交人工核对与修正</h3>
    <label>核对正确项<textarea rows={2} maxLength={4000} value={correct} onChange={e=>setCorrect(e.target.value)} placeholder="记录已对照原图或原件确认的内容"/></label>
    <label>发现错误项<textarea rows={2} maxLength={4000} value={incorrect} onChange={e=>setIncorrect(e.target.value)} placeholder="记录错误字段、读数或需要排除的旧结论"/></label>
    <label>修正后的知识内容<textarea rows={5} maxLength={50000} value={correction} onChange={e=>setCorrection(e.target.value)} placeholder="写出确认后应被检索的完整正文，包括适用范围与仍待核对的情况"/></label>
    <button disabled={busy||!correction.trim()||reason.trim().length<3} onClick={submitCorrection}>{me.auth_required?'提交新修订，等待独立审核':'提交新修订，待人工确认'}</button>
   </div>}
   {detail.revisions.map((revision:Item)=><article className="kb-panel" key={revision.id}><h3>修订 {revision.number} <span className="kb-tag">{labels[revision.status]}</span>{detail.active_revision===revision.id&&<span className="kb-tag published">当前检索版本</span>}</h3><p>{revision.reason}</p>{revision.content.map((part:Item,i:number)=><details key={i} open={revision.status==='pending'||(detail.active_revision===revision.id&&revision.content.length===1)}><summary>{part.review_observations?'修正后正文':part.location}</summary>{part.review_observations?.correct&&<><strong>核对正确项</strong><pre>{part.review_observations.correct}</pre></>}{part.review_observations?.incorrect&&<><strong>发现错误项</strong><pre>{part.review_observations.incorrect}</pre></>}<SourceContent text={part.text}/></details>)}
    {canReview&&<div className="kb-toolbar">{['source','pending'].includes(revision.status)&&<><button disabled={busy||(me.auth_required&&revision.author===me.id)||reason.trim().length<3} onClick={()=>review(revision,'publish')}>{me.auth_required?'独立审核通过并发布':'确认内容并发布'}</button><button disabled={busy||(me.auth_required&&revision.author===me.id)||reason.trim().length<3} onClick={()=>review(revision,'reject')}>驳回</button></>}{detail.active_revision===revision.id&&<button disabled={busy||reason.trim().length<3} onClick={()=>review(revision,'withdraw')}>撤回当前知识</button>}{revision.status==='retired'&&revision.reviewer&&<button disabled={busy||reason.trim().length<3} onClick={()=>review(revision,'restore')}>恢复已审核历史版本</button>}</div>}
   </article>)}
  </section></div>}
 </div>;
}
