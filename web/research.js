import {esc as e, action, iconButton, link, label, field, dialog, check, submit, raw, callout, empty, line, fileUrl, sourceName, exhaustive, providerName, viaCodex} from "./research-ui.js";
import {newPage, home, openPage, readBrief, text, readConfig, briefFields, priceRow, member, groups,
  periodicDraft, periodicPreview, scopeChanged, modelInputIssue,
  sameFields, sourceDialog, readSource, confirmation, launchForm, mergeRefs, pendingRefs,priceGuide,quoteOrigin} from "./research-setup.js";
import {tabs, desk, toolbar, recordDiff,costBreakdown,upgradeNotice} from "./research-views.js";
import {modelPickers,modelOptions,readModels,effectiveModels,pairingError,resetIncompatible} from "./research-models.js";
import {evidencePagesPath,excerptView, claimView, paperLinks} from "./research-records.js";
import {renderManuscript} from "./reader.js";

const el=id=>document.getElementById(id);
const panel=/** @type {HTMLDialogElement} */(el("panel"));
const view=el("desk-view");
const root="/api/research";
const input=(form,key)=>/** @type {HTMLInputElement} */(form.elements.namedItem(key));
const visibleForm=()=>/** @type {HTMLFormElement} */(view.querySelector("form"));
let token="", route="", tab="", m=null, catalog=null;
let dirty=false, panelDirty=false, busy=false, loading=false, polling=false;
let generation=0, ticket=null, sourceKey="", noticeTimer;
/** @type {import("./research-models").ModelMenu} */
let modelMenu={};
let providerDrafts={};
let refs=[];
const current=()=>root+"/"+m.id;
const dirtyNow=()=>dirty||panelDirty;
function notify(message,error=false) {
  clearTimeout(noticeTimer);
  const area=el("notice");
  area.hidden=!message;
  area.classList.toggle("failure",error);
  area.innerHTML=message?`<span>${e(message)}</span>${iconButton("hide","关闭通知","close")}`:"";
  if(!error) noticeTimer=setTimeout(()=>{area.hidden=true;},4200);
}
function showError(error) {
  const message=error.message||"本机操作未完成，请刷新。";
  if(panel.open) {
    panel.querySelector(".inline-error")?.remove();
    const box=document.createElement("div");
    box.className="inline-error";
    box.setAttribute("role","alert");
    box.textContent=message;
    panel.querySelector(".dialog-body").prepend(box);
    box.scrollIntoView({block:"nearest"});
  } else notify(message,true);
}
async function api(path, body, method=body===undefined?"GET":"POST", format="json") {
  const response=await fetch(path,{method,credentials:"same-origin",cache:"no-store",
    headers:body===undefined?{}:{"Content-Type":"application/json","X-Polya-Token":token},
    body:body===undefined?undefined:JSON.stringify(body)});
  if(!response.ok) {
    const message=await response.json().catch(()=>({}));
    throw Error(message.error||"本机服务返回了 "+response.status+"，请检查课题目录。");
  }
  return format==="text"?response.text():response.json();
}
const read=path=>api(current()+"/"+path);
const post=(path,body={})=>api(current()+"/"+path,{...body,stamp:m.stamp});
async function serialize(fn) {
  if(busy||loading) return;
  busy=true;
  document.body.setAttribute("aria-busy","true");
  try { await fn(); }
  catch(err) { showError(err); }
  finally { busy=false;document.body.removeAttribute("aria-busy"); }
}
function show(contents,wide=false) {
  panel.innerHTML=contents;
  panel.classList.toggle("wide-dialog",wide);
  panelDirty=false;
  if(!panel.open) panel.showModal();
  panel.scrollTop=0;
  const first=/** @type {HTMLElement} */(panel.querySelector('input[name="source-file"],input:not(.sr):not([type=checkbox]):not([type=hidden]):not([readonly]),textarea'));
  first?.focus({preventScroll:true});
}
function close(ask=false) {
  if(ask && panelDirty && !window.confirm("放弃尚未保存的表单内容？")) return false;
  if(panel.open) panel.close();
  panelDirty=false; ticket=null; sourceKey=""; panel.innerHTML="";
  return true;
}
function askLeave() {
  return !dirtyNow()||window.confirm("有尚未保存的修改。确认离开并放弃这些内容？");
}
function requireSaved() {
  if(dirty) throw Error("请先保存当前表单，再核对启动条件。");
}
function paint(model,preserve=false) {
  const y=window.scrollY;
  const open=preserve?[...view.querySelectorAll("details")].map((d,i)=>d.open?i:-1).filter(i=>i!==-1):[];
  m=model; dirty=false;
  el("desk-tools").innerHTML=toolbar(m);
  const activeTitle=m?m.state.brief.topic:tab==="new"?"新建课题":tab==="open"?"打开研究目录":"科研工作台";
  document.title=activeTitle+" · Pólya";
  providerDrafts={};
  if(m?.config&&tab==="settings") {
    const provider=m.config.provider||"openai";
    if(modelMenu.provider!==provider) modelMenu={provider};
    if(!modelMenu.catalog&&!modelMenu.error) void loadModels();
  }
  view.innerHTML=m?desk(m,tab,catalog,modelMenu):tab==="new"?newPage(catalog):tab==="open"?openPage():home(catalog);
  if(preserve) {
    view.querySelectorAll("details").forEach((d,i)=>{if(open.includes(i)) d.open=true;});
  }
  const currentLink=/** @type {HTMLElement} */(view.querySelector('nav [aria-current="page"]'));
  if(currentLink && innerWidth<=880) currentLink.parentElement.scrollLeft=currentLink.offsetLeft-24;
  window.scrollTo(0,preserve?y:0);
  if(m) el("announcements").textContent=label(m.status.status)+"，"+label(m.state.stage)+"，检查点 "+m.status.revision;
}
async function loadRoute(preserve=false) {
  const gen=++generation;
  refs=[];
  loading=true;
  route=location.hash.slice(1);
  const [id,t,step]=route.split("/");
  if(!preserve) {
    el("desk-tools").innerHTML="";
    view.innerHTML='<main class="landing"><p class="loading">正在读取本机记录…</p></main>';
    m=null;
  }
  try {
    if(!token) token=(await api(root+"/session")).token;
    const hasId=/^[0-9a-f]{24}$/.test(id);
    if(!catalog||!hasId) catalog=await api(root);
    const data=/** @type {import("./contracts").ResearchOverview | null} */(hasId?await api(root+"/"+id):null);
    if(gen!==generation) return;
    tab=hasId?(Object.hasOwn(tabs,t)?t:"overview"):id;
    paint(hasId?{...data,id,setup:step==="setup"}:null,preserve);
  } catch(error) {
    if(gen!==generation) return;
    if(preserve&&m) {showError(error);return;}
    view.innerHTML=`<main class="landing">${empty("未能打开课题",error.message,"alert",
      `<div class="buttons">${link("#","所有课题","back")}${link("#open","重新选择目录","folder")}${action("refresh","重试","refresh")}</div>`)}</main>`;
  } finally {
    if(gen===generation) loading=false;
  }
}
async function go(hash, replace=false) {
  close(); dirty=false;
  history[replace?"replaceState":"pushState"](null,"","#"+hash);
  await loadRoute();
}
async function updated(message,hash="") {
  close(); dirty=false;
  if(hash) await go(hash);
  else await loadRoute(true);
  notify(message);
}
async function poll() {
  if(!m||document.hidden||busy||loading||polling) return;
  const old=m, gen=generation;
  polling=true;
  try {
    const changed=/** @type {import("./contracts").ResearchActivity} */(await read("activity"));
    if(gen!==generation||m!==old||busy||sameFields(changed,old.activity)) return;
    const canPaint=()=>!busy&&!loading&&gen===generation&&m===old&&!dirtyNow()&&!panel.open;
    if(!canPaint()) {if(el("stale")) el("stale").hidden=false;return;}
    const data=await api(current());
    if(canPaint()) paint({...data,id:old.id,setup:old.setup},true);
  } catch(err) {
    if(gen===generation && !el("notice").hidden) return;
    if(gen===generation) notify("无法更新进度。请检查本机服务和课题目录后刷新。",true);
  } finally { polling=false; }
}

function pathPreview(form) {
  const child=input(form,"child");
  if(!child) {if(el("matches")) el("matches").innerHTML="";return;}
  const creating=input(form,"mode").value==="child";
  form.querySelector("[data-child]").hidden=!creating;
  form.querySelector(".path-select .field span").textContent=creating?"上级目录 *":"空目录或新目录 *";
  child.required=creating;child.disabled=!creating;
  const base=input(form,"path").value;
  el("resolved").textContent=base?base.replace(/\/$/,"")+(creating?"/"+(child.value||"…"):""):"请先选择目录";
}
function stageRefs(files) {
  refs=files;
  el("pending-refs").innerHTML=pendingRefs(files);
  el("copy-summary").textContent=files.length?"创建本地课题并复制 "+files.length+" 个文件":"仅创建本地课题";
  dirty=true;
}
async function selectRefs(control) {
  const selected=Array.from(control.files);
  control.value="";
  if(!selected.length) return;
  const merged=await mergeRefs(refs,selected);
  const skipped=refs.length+selected.length-merged.length;
  stageRefs(merged);
  notify(skipped?"已跳过 "+skipped+" 个名称和内容均相同的文件。":"");
}
async function fileData(file,reference=false) {
  if(!file?.name) return null;
  if(!reference && (!file.size || file.size>(/\.pdf$/i.test(file.name)?32:1)*1024*1024))
    throw Error("请检查文件大小。PDF 上限 32 MiB，其他文件上限 1 MiB，文件不能为空。");
  const data=await new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onerror=reader.onabort=()=>reject(Error("无法读取 "+file.name+"，请重新选择。"));
    reader.onload=()=>resolve(String(reader.result).split(",")[1]);
    reader.readAsDataURL(file);
  });
  return {data,name:file.name};
}
async function problemFile(control) {
  const file=control.files[0];
  if(!file) return;
  control.value="";
  const result=await api(root+"/parse",{file:await fileData(file)});
  const form=control.form;
  if(result.brief&&!window.confirm("将表单中的课题内容替换为导入的 JSON？保留所选目录。")) return;
  const creating=form.dataset.form==="create";
  if(creating) stageRefs(await mergeRefs(refs,[file]));
  if(result.brief) {
    el("brief-fields").outerHTML=briefFields(result.brief);
  } else {
    if(!input(form,"topic").value.trim()) input(form,"topic").value=result.title;
    const goal=input(form,"goal");
    const target=goal.value.trim()?input(form,"background"):goal;
    target.value=(target.value?target.value+"\n\n":"")+result.text;
    target.focus();
  }
  dirty=true;
  notify("已在本机提取文字，请核对表单。"+(creating?"原件已列入参考文件，可单独移除。":""));
}
function focusRow(group,markup) {
  const list=view.querySelector('[data-list="'+group+'"]');
  list.insertAdjacentHTML("beforeend",markup);
  const control=/** @type {HTMLElement} */(list.lastElementChild.querySelector("input,textarea,select"));
  control.focus();
  dirty=true;
}
// Directory requests are independent of workspace polling and mutations. Only
// touch selectors in the current form, using its live, potentially unsaved values.
function switchProvider(form,provider) {
  if(provider===modelMenu.provider||!["codex","openai"].includes(provider)) return;
  dirty=true;
  ticket=null;
  const old=modelMenu.provider||"openai";
  providerDrafts[old]={...readModels(new FormData(form)),provider:old};
  modelMenu={provider};
  for(const panel of view.querySelectorAll("[data-openai],[data-codex]")) {
    const hide=!panel.hasAttribute("data-"+provider);
    panel.toggleAttribute("hidden",hide);
    if(panel.tagName==="FIELDSET") panel.toggleAttribute("disabled",hide);
  }
  const choices=providerDrafts[provider]||{provider,model:"",review_model:"",reasoning_effort:null,review_reasoning_effort:null};
  void loadModels(false,choices);
}
function syncPickers(changed="",choices=undefined) {
  const area=el("model-pickers");
  if(!area||!m?.config||tab!=="settings") return;
  const form=visibleForm(),data=new FormData(form);
  const current=choices||{...(data.has("model")?readModels(data):m.config),provider:modelMenu.provider};
  const message=resetIncompatible(current,changed,modelMenu.catalog);
  if(message) notify(message);
  const focus=/** @type {HTMLSelectElement} */(document.activeElement);
  const name=focus&&area.contains(focus)?focus.name:"";
  area.innerHTML=modelPickers(current,modelMenu,m.config,viaCodex(m.config)?"ok":m.doctor.checks.credentials);
  if(!viaCodex(modelMenu)) updatePrices(choices?new FormData(form):data);
  if(name) input(form,name)?.focus({preventScroll:true});
  if(!changed&&!viaCodex(modelMenu)) for(const select of form.querySelectorAll('select[name="price.model"]')) {
    const field=/** @type {HTMLSelectElement} */(select);
    field.innerHTML=modelOptions(field.value,"选择模型",modelMenu.catalog,true);
  }
}
async function loadModels(refresh=false,choices=undefined) {
  const menu=modelMenu;
  if(menu.pending) return;
  menu.pending=true;
  menu.error="";
  if(choices) syncPickers("provider",choices);
  else if(refresh) syncPickers();
  try {
    const request=viaCodex(menu)?{provider:"codex"}:{};
    if(refresh) request["refresh"]=true;
    menu.catalog=await api(root+"/models",request);
  } catch(err) {
    menu.error=err.message||"请检查本机服务后刷新目录。";
  } finally {
    menu.pending=false;
    if(menu===modelMenu) syncPickers();
  }
}
function updatePrices(data=new FormData(visibleForm())) {
  const guide=el("price-guide");
  if(!guide||!m?.config||tab!=="settings"||viaCodex(modelMenu)) return;
  const editable=data.has("model");
  guide.innerHTML=priceGuide(editable?readModels(data):m.config,modelMenu.catalog,
    catalog.standard_prices,catalog.pricing,editable?data:undefined);
}
function fillPrices() {
  const d=new FormData(visibleForm());
  const {model,review_model}=effectiveModels(readModels(d),modelMenu.catalog);
  const existing=d.getAll("price.model");
  const selected=[...new Set([model,review_model])].filter(Boolean);
  if(!selected.length) throw Error("请先选择模型，或刷新目录读取环境配置。");
  const missing=selected.filter(id=>!Object.hasOwn(catalog.standard_prices||{},id)&&!existing.includes(id));
  for(const name of missing) focusRow("prices",priceRow(name,{},modelMenu.catalog));
  if(!missing.length) notify("已匹配 Standard 或已有单价行，无需新增。");
}
const quoted=value=>"'"+value.replaceAll("'","'\\''")+"'";
function workspaceInfo() {
  const commands=["status","doctor",m.start,"pause","report"].filter(Boolean).map(cmd=>
    "./polya research "+cmd+" --workspace "+quoted(m.path)+(["run","resume"].includes(cmd)?" --background":"")).join("\n");
  show(dialog("本机目录与终端命令",
    `${line("工作目录",m.path,true)}${action("copy-path","复制目录","copy","small-button")}
    <p>也可以在 Pólya 项目根目录使用 CLI。请按需选取单条命令。</p>
    ${callout("run 和 resume 会启动正式研究，可能消耗 "+providerName(m.config)+" 额度。","warning")}
    <pre>${e(commands)}</pre>${line("课题引擎",m.state.engine,true)}`));
}

async function act(name,id,button) {
  switch(name) {
    case "hide": notify("");return;
    case "dismiss": close(true);return;
    case "refresh":
      if(askLeave()) {close();dirty=false;token="";modelMenu={};notify("");await loadRoute(true);}
      return;
    case "forget":
      if(window.confirm("仅从最近课题移除？本机目录和文件都会保留。")) {
        await api(root+"/"+id,{},"DELETE");
        await loadRoute(true);
      }
      return;
    case "pick": {
      const form=visibleForm();
      const kind=input(form,"mode")?.value==="child"?"research-parent":"research-folder";
      const {path}=await api("/api/pick-folder",{kind});
      if(path) {input(form,"path").value=path;pathPreview(form);dirty=true;}
      return;
    }
    case "directories": {
      const path=input(visibleForm(),"path").value;
      const {entries}=await api(root+"/directories",{path});
      if(path!==input(visibleForm(),"path").value) return;
      el("matches").innerHTML=entries.length?
        entries.map(row=>action("select-directory",row.name,"folder","bare",row.path)).join(""):
        callout("下一层没有发现课题。若当前目录本身就是课题，请直接打开。");
      return;
    }
    case "select-directory":
      input(visibleForm(),"path").value=id;
      el("matches").innerHTML="";
      dirty=true;
      return;
    case "preview-model":case "apply-model": {
      if(!m||tab!=="brief"||m.brief?.topic!==catalog.template?.topic) return;
      const form=visibleForm();
      if(!form.reportValidity()) return;
      const before=readBrief(new FormData(form),m.state.brief);
      const draft=periodicDraft(before,catalog.template);
      if(!draft) throw Error("当前课题名称与非局部扩散模板不一致，请手动设置模型。");
      if(name==="preview-model") {
        if(sameFields(before,draft)) return notify("表单中已有这份时空周期修订。");
        show(periodicPreview(before,draft),true);
        return;
      }
      close();
      el("brief-fields").outerHTML=briefFields(draft);
      dirty=true;
      input(form,"model_tex").focus();
      notify("已填入本地草稿。请核对目标、背景、模型定义与核查情形，尚未保存。");
      return;
    }
    case "template":
      if((input(visibleForm(),"topic").value||input(visibleForm(),"goal").value)&&
         !window.confirm("用非局部扩散模板替换当前问题和条件？保留所选目录。")) return;
      el("brief-fields").outerHTML=briefFields(catalog.template);
      dirty=true;
      input(visibleForm(),"topic").focus();
      return;
    case "add-row":
      if(Object.hasOwn(groups,id)) focusRow(id,member(id));
      return;
    case "refresh-models":void loadModels(true);return;
    case "add-price":focusRow("prices",priceRow("",{},modelMenu.catalog,catalog.standard_prices));return;
    case "fill-prices":fillPrices();return;
    case "drop-row": {
      const row=button.closest(".data-row");
      row?.remove();dirty=true;
      if(row?.classList.contains("prices")) updatePrices();
      return;
    }
    case "drop-ref":stageRefs(refs.filter((_,i)=>i!==Number(id)));return;
    case "path":workspaceInfo();return;
    case "copy-path":
      await navigator.clipboard.writeText(m.path);button.textContent="已复制";return;
    case "compare-brief":
      show(dialog("磁盘与检查点对照",raw(m.state.brief,"检查点中的课题")+raw(m.brief,"当前磁盘输入")),true);return;
    case "source":case "source-link":
      sourceKey=id;
      show(sourceDialog(id?m.state.sources[id]:null,name==="source-link",m.doctor?.sources?.[id]?.purpose,m.config),true);return;
    case "source-ref":
      await post("sources",{ref:Number(id)});
      return updated("已加入本机资料。尚未授权模型读取。");
    case "remove-source":
      if(!window.confirm("从当前研究中移除 "+id+" 并重新分析？历史版本与副本将保留。")) return;
      await post("remove-source",{id});
      return updated("已移除当前资料。");
    case "pages": {
      const {pages}=await read("pages/"+m.status.revision+"/"+encodeURIComponent(id));
      show(dialog(sourceName(m.state.sources[id]),Object.entries(pages).map(([k,page])=>
        `<h3>${e(k)}</h3><pre>${e(page)}</pre>`).join("")),true);
      return;
    }
    case "evidence": {
      const checkpoint=m;
      const {pages,diagnostic}=await read(evidencePagesPath(checkpoint,id));
      if(m!==checkpoint) return;
      show(dialog("原文定位 · "+id,excerptView(checkpoint,id,pages,diagnostic)),true);
      panel.querySelector("mark")?.scrollIntoView({block:"center"});return;
    }
    case "input": {
      const k=Object.keys(groups).find(k=>Object.hasOwn(m.state.brief[k],id));
      if(k) show(dialog(groups[k]+" · "+id,`<pre>${e(m.state.brief[k][id])}</pre>`));
      return;
    }
    case "claim":show(dialog("命题 · "+id,claimView(m,m.state.claims[id])),true);return;
    case "amend":
      show(dialog("修改命题陈述",
        `<input type="hidden" name="claim" value="${e(id)}">${field("statement",id,m.state.claims[id].statement,{rows:6,required:true})}
         ${callout("修改后会撤销此命题及下游结论的复核状态。课题目标保持不变。","warning")}`,submit("保存并重新待证"),"amend"));
      return;
    case "rescan":case "rewrite": {
      requireSaved();
      if(!window.confirm(name==="rescan"?"重新分析当前资料？将重新检查受影响的结论，保留历史与费用。不会自动运行。":
        "将已复核的结论退回写作阶段？保留历史稿件和费用，不会自动运行。")) return;
      await post("sync",{[name]:true});
      return updated("已创建新的研究检查点。",m.id+"/overview");
    }
    case "upgrade":
      requireSaved();
      if(!window.confirm("运行本机离线测试，全部通过后再升级此课题？"+upgradeNotice(m.state)+"升级不会调用模型。")) return;
      notify("正在运行本地测试，请等待结果。");
      clearTimeout(noticeTimer);
      await post("upgrade");return updated("离线测试通过，已更新课题引擎。");
    case "run":case "probe":
      requireSaved();
      if(name==="probe"&&viaCodex(m.config)) throw Error("Codex 订阅不使用 API 连通测试。");
      show(launchForm(m,name==="probe"));return;
    case "pause":
      await post("pause");
      return updated("已请求暂停。正在进行的调用结束后会保存状态。");
    case "report": {
      const {text}=await read("report");
      show(dialog("阶段报告",`<div class="buttons">${action("export","保存到课题目录","report")}
        <a class="btn" href="${current()}/report.zip" download>下载完整记录</a></div>
        <div id="export-path"></div><pre class="report-text">${e(text)}</pre>`),true);return;
    }
    case "export": {
      const result=await post("report");
      el("export-path").textContent="已保存至 "+result.path;return;
    }
    case "call": {
      const entry=m.calls.find(row=>row.id===Number(id));
      if(!entry) throw Error("未找到该次调用。请刷新账本。");
      const result=entry.status==="ok"?await read("calls/"+Number(id)).catch(()=>null):null;
      const c=result?.call??entry;
      show(dialog(label(c.role)+" · #"+id,
        `${line("执行方式",providerName(c))}${line("阶段",label(c.role))}${line("模型",c.model)}${line("任务",c.subject)}
          ${costBreakdown(c)}${quoteOrigin(c)}
          ${raw(c,"调用参数、用量与状态")}
          ${result?`<h3>结构化返回</h3><pre>${e(JSON.stringify(result.result,null,2))}</pre>`:
            callout(c.error||(c.status==="ok"?"无法读取结构化返回，账本详情仍可查阅。":"暂无完整的结构化返回。"))}`),true);return;
    }
    case "checkpoint": {
      const s=await read("checkpoints/"+Number(id));
      show(dialog("历史检查点 R"+id,`${line("课题",s.brief.topic)}${line("阶段",label(s.stage))}
        ${s.paper?.part?line("稿件内容",s.paper.part==="body"?"数学正文":"完整论文"):""}
        ${s.paper?paperLinks(m,Number(id),s.delivery?"delivery":"paper"):""}
        ${line("引擎",s.engine,true)}<pre>${e(JSON.stringify(s,null,2))}</pre>`),true);return;
    }
    case "restore":
      if(!window.confirm("从 R"+id+" 新建版本？当前版本和累计费用都会保留。")) return;
      await post("restore",{revision:Number(id)});return updated("已恢复为新版本。");
    case "tex": {
      const tex=await api(fileUrl(m,"paper","main.tex",Number(id)),undefined,"GET","text");
      show(dialog("稿件预览 · R"+id,`${callout("阅读预览用于核对内容。精确排版请以编译 PDF 为准。")}
        <div class="math">${renderManuscript(tex)}</div>${rawSource(tex)}`),true);return;
    }
    case "accept":
      show(dialog("作者验收",`${line("课题",m.state.brief.topic)}${line("检查点","R"+m.status.revision)}
        ${line("稿件摘要",m.state.delivery.digest,true)}
        ${callout("AI 审稿不能保证数学正确性。验收仅记录你对这个版本的决定，不会公开或投稿。","warning")}
        ${check("confirm","我已核对原文、证明、审稿与编译稿，确认验收本版本",false,"",true)}`,
        submit("确认验收"),"accept"));return;
  }
}
function rawSource(tex) {
  return `<details><summary>源文件</summary><pre>${e(tex)}</pre></details>`;
}
async function prepare(options) {
  const result=await post("prepare",options);
  ticket=result.ticket;
  show(confirmation(m,result.terms));
}
async function save(form) {
  const data=new FormData(form);
  const val=key=>text(data,key);
  switch(form.dataset.form) {
    case "open":case "create": {
      const creating=form.dataset.form==="create";
      const body={path:val("path")};
      if(creating) {
        body["brief"]=readBrief(data);
        if(val("mode")==="child") body["child"]=val("child");
        if(refs.length) body["refs"]=await Promise.all(refs.map(file=>fileData(file,true)));
      }
      const result=await api(root+"/"+form.dataset.form,body);
      return updated(creating?"课题已保存到本机。尚未启动研究。":"已打开本机课题。",result.id+(creating?"/sources/setup":"/overview"));
    }
    case "brief": {
      const brief=readBrief(data,m.state.brief);
      if(sameFields(brief,m.state.brief)&&sameFields(brief,m.brief)) return updated("课题设置没有变化。",m.id+"/overview");
      if(sameFields(brief,m.state.brief)&&!window.confirm("确认用当前检查点替换磁盘上未同步的课题修改？")) return;
      const goal=scopeChanged(brief,m.state.brief);
      if(goal&&!window.confirm("目标、模型、约束或核查范围已改变。保存后将重新研究，旧路线、命题与审稿结论不再沿用。保留历史版本、资料与费用记录。确认保存？")) return;
      await post("brief",{brief,accept_goal:goal});
      return updated("已保存，受影响的结论将重新检查。",m.id+"/overview");
    }
    case "source": {
      const source=readSource(data,!!sourceKey);
      const picker=input(form,"source-file");
      const file=await fileData(picker?.files[0]);
      if(picker&&!sourceKey&&!file) throw Error("请选择一份本地原文。");
      if(sourceKey&&!window.confirm("确认更新 "+sourceKey+" 的资料或授权？依赖旧版本的结论需要重新核查。")) return;
      await post("sources",{source,file,replace:!!sourceKey});
      return updated("资料已保存到本机。未发送给模型。");
    }
    case "amend":
      await post("amend",{revision:m.status.revision,claim:val("claim"),statement:val("statement")});
      return updated("已修改陈述。请查看需重查的命题。");
    case "config": {
      const config=readConfig(data,catalog.roles,catalog.standard_prices,modelMenu.catalog,m.config);
      if(viaCodex(config)!==viaCodex(modelMenu)) throw Error("执行方式已改变，请重新选择模型。");
      if(viaCodex(config)&&modelMenu.pending) throw Error("正在核对 Codex 目录，请稍候。");
      const problem=pairingError(config,m.config,modelMenu.catalog);
      if(problem) throw Error(problem);
      if(exhaustive(config)&&!exhaustive(m.config)&&
        !window.confirm("确认开启逐项核查？下次运行可能在探索前花费大量步骤和 "+providerName(config)+" 额度研读授权文献、核对候选证据。")) return;
      await post("config",{config});
      return updated("配置已保存，尚未发起调用。",m.setup?m.id+"/overview/setup":"");
    }
    case "diff": {
      const result=await read("diff/"+val("first")+"/"+val("second"));
      show(dialog("R"+val("first")+" → R"+val("second"),recordDiff(result.text)),true);return;
    }
    case "test-limits":return prepare({action:"probe",max_tokens:Number(val("max_tokens")),max_usd:val("max_usd")});
    case "run-limits":return prepare({action:m.start,max_steps:val("max_steps")?Number(val("max_steps")):null});
    case "launch": {
      if(!ticket||!data.has("confirm")) throw Error("请核对并明确确认授权。");
      const pass=ticket;ticket=null;
      let result;
      try {result=await post("launch",{confirmed:true,ticket:pass});}
      catch(error) {
        close();
        await loadRoute(true);
        throw error;
      }
      return updated(result.pid?"已启动后台研究。可随时查看进度或请求暂停。":"单次连通测试已完成，费用已计入课题。");
    }
    case "accept":
      await post("accept",{revision:m.status.revision,confirmed:data.has("confirm")});
      return updated("作者验收已记录，仅适用于当前版本。");
  }
}

document.addEventListener("click",event=>{
  const target=/** @type {Element} */(event.target);
  const button=/** @type {HTMLElement} */(target.closest("[data-action]"));
  if(button) {
    event.preventDefault();
    serialize(()=>act(button.dataset.action,button.dataset.id,button));
    return;
  }
  if(target.closest(".skip")) {
    event.preventDefault();
    el("content")?.setAttribute("tabindex","-1");
    el("content")?.focus();
  }
});
document.addEventListener("keydown",event=>{
  const target=/** @type {Element} */(event.target);
  if(["Enter"," "].includes(event.key)&&target.matches('g[data-action]')) {
    event.preventDefault();
    target.dispatchEvent(new MouseEvent("click",{bubbles:true}));
  }
});
document.addEventListener("submit",event=>{
  event.preventDefault();
  const form=/** @type {HTMLFormElement} */(event.target);
  serialize(()=>save(form));
});
document.addEventListener("invalid",event=>{
  const field=/** @type {Element} */(event.target);
  const section=field.closest("details");
  if(section) section.open=true;
},true);
document.addEventListener("input",event=>{
  const target=/** @type {HTMLInputElement} */(event.target);
  if(target.type==="file") return;
  if(target.name==="model_tex") {
    const checkpoint=target.form?.dataset.form==="brief"?m.state.brief:undefined;
    target.setCustomValidity(modelInputIssue(target.value,checkpoint));
    const notice=/** @type {HTMLElement} */(target.form?.querySelector("[data-legacy-lock]"));
    if(notice) notice.hidden=target.value.trim()!==checkpoint?.model_tex;
  }
  if(panel.contains(target)) panelDirty=true;
  else if(target.form&&target.form.dataset.form!=="diff") dirty=true;
  if(["create","open"].includes(target.form?.dataset.form)) pathPreview(target.form);
  if(target.name?.startsWith("price.")&&target.name!=="price.model") updatePrices();
});
document.addEventListener("change",event=>{
  const control=/** @type {HTMLInputElement} */(event.target);
  if(control.form?.dataset?.form==="config"&&control.name==="provider") {
    switchProvider(control.form,control.value);
    return;
  }
  if(control.form?.dataset?.form==="config"&&["model","review_model","reasoning_effort","review_reasoning_effort"].includes(control.name)) {
    dirty=true;
    syncPickers(control.name);
  }
  if(control.name==="price.model") {
    if(catalog.standard_prices?.[control.value]?.long_threshold) control.closest(".prices").querySelector("details").open=true;
    updatePrices();
  }
  if(control.name==="mode") pathPreview(control.form);
  if(control.name==="problem") serialize(()=>problemFile(control));
  if(control.name==="refs") serialize(()=>selectRefs(control));
  if(control.name==="source-file") {
    panelDirty=true;
    panel.querySelector("[data-filename]").textContent=control.files[0]?.name||"尚未选择文件";
    if(control.files[0]) input(control.form,"allow_api").checked=false;
  }
});
for(const name of ["dragover","dragleave","drop"]) document.addEventListener(name,event=>{
  const ev=/** @type {DragEvent} */(event);
  const target=/** @type {Element} */(ev.target);
  const box=target.closest("[data-drop]");
  if(ev.dataTransfer?.types.includes("Files")) ev.preventDefault();
  if(!box) return;
  ev.preventDefault();
  box.classList.toggle("hover",name==="dragover");
  if(name!=="drop") return;
  const dest=box.querySelector("input");
  if(busy||dest.matches(":disabled")) return;
  if(!dest.multiple&&ev.dataTransfer.files.length!==1) return showError(Error("请一次选择一个文件。"));
  dest.files=ev.dataTransfer.files;
  dest.dispatchEvent(new Event("change",{bubbles:true}));
});
panel.addEventListener("cancel",event=>{
  event.preventDefault();
  if(!busy) close(true);
});
window.addEventListener("beforeunload",event=>{
  if(dirtyNow()) {event.preventDefault();event.returnValue=true;}
});
window.addEventListener("hashchange",()=>{
  if(busy||!askLeave()) {history.replaceState(null,"","#"+route);return;}
  close();dirty=false;notify("");
  loadRoute();
});
document.addEventListener("visibilitychange",()=>{if(!document.hidden) poll();});
setInterval(poll,3500);
loadRoute();

