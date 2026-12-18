// 固定官方页面，禁止外部提供 URL、脚本或选择器。
const reportTypes = new Set(["account","campaign","adgroup","bidword","item_promotion",
  "crowd","creative","area","other_promotion","coupon"]);

async function officialReport(job) {
  const {action, type, name} = job.official;
  const dmp = job.launch === "https://dmp.taobao.com/robots.txt";
  let url;
  if (dmp && action === "audience") {
    url = "https://dmp.taobao.com/index_new.html#!/reports/crowds/index";
  } else if (job.launch === "https://one.alimama.hk/index.html") {
    const base = "https://one.alimama.hk/index.html#!/report/";
    if (action === "create" && reportTypes.has(type)) url = base + type + "?rptType=" + type;
    if (action === "tasks" || action === "get") url = base + "download-list";
  }
  if (!url) return {error:"不支持的官方报表请求"};
  const tab = await chrome.tabs.create({url, active:action==="get"});
  try {
    for (let i=0; i<60; i++) {
      await new Promise(resolve=>setTimeout(resolve,500));
      const current = await chrome.tabs.get(tab.id);
      if (current.status !== "complete" || !current.url?.startsWith(url.split("?")[0])) continue;
      const [result] = await chrome.scripting.executeScript({
        target:{tabId:tab.id}, func:reportPage, args:[action,name || "",url.split("?")[0],job.official.page || 1]
      });
      const data = result?.result;
      if (!data) return {error:"官方页面未返回结果，请核对下载任务，勿重复提交"};
      if (data.error) return {error:data.error};
      return {status:200,text:JSON.stringify(data)};
    }
    return {error:"官方报表页面未加载，请检查登录状态"};
  } finally {
    const now = await chrome.tabs.get(tab.id).catch(()=>null);
    if (now && !now.active && now.url?.startsWith(url.split("?")[0])) await chrome.tabs.remove(tab.id);
  }
}

async function reportPage(action,name,expected,page) {
  const sleep = ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const all = selector=>Array.from(document.querySelectorAll(selector)).filter(e=>e.getClientRects().length);
  const button = text=>all("button,a,[role=button]").find(e=>e.innerText.trim()===text && !e.disabled);
  async function wait(test) {
    for(let i=0;i<60;i++){
      if (!location.href.startsWith(expected)) return null;
      const found=test();
      if(found) return found;
      await sleep(300);
    }
  }
  if(action==="audience"){
    const link=await wait(()=>button("报表下载"));
    if(!link) return {error:"未找到人群报表下载入口"};
    const u=new URL(link.href,location.href);
    if(u.origin!==location.origin || u.pathname!=="/api/report/crowd/list/download")
      return {error:"人群下载地址已变化"};
    const r=await fetch(u,{credentials:"same-origin",redirect:"error"});
    if(!r.ok || /html|json/i.test(r.headers.get("content-type")||""))
      return {error:document.body.innerText.includes("暂无数据")?"人群报表暂无数据":"未返回人群文件"};
    const bytes=new Uint8Array(await r.arrayBuffer());
    if(!bytes.length || bytes.length>16000000) return {error:"人群文件为空或超过16MB"};
    let str="";
    for(let i=0;i<bytes.length;i+=8192) str+=String.fromCharCode(...bytes.subarray(i,i+8192));
    return {file:btoa(str),begin:u.searchParams.get("beginDate"),end:u.searchParams.get("endDate")};
  }
  if(action==="create"){
    const open=await wait(()=>button("下载报表"));
    if(!open) return {error:"找不到下载报表按钮"};
    open.click();
    const input=await wait(()=>all("input").find(e=>/报表_\d{8}_\d{6}$/.test(e.value)));
    if(!input) return {error:"未识别官方默认文件名，检查任务列表后再试"};
    const task=input.value;
    let form=input.parentElement;
    while(form && form!==document.body && !(form.innerText.includes("文件名称") && form.innerText.includes("确定"))) form=form.parentElement;
    const ok=Array.from(form?.querySelectorAll("button")||[]).filter(e=>e.innerText.trim()==="确定" && !e.disabled && e.getClientRects().length);
    if(!form || form===document.body || ok.length!==1 || !form.innerText.includes("日期范围"))
      return {error:"下载确认框不匹配，未提交"};
    ok[0].click();
    await wait(()=>!input.isConnected || document.body.innerText.includes("离线数据生成成功"));
    return {name:task,submitted:true};
  }
  const rows=()=>all("tr").filter(e=>e.querySelectorAll("td").length>=5 && /生成|失败|排队|处理中/.test(e.innerText));
  await wait(()=>rows().length || document.body.innerText.includes("暂无数据"));
  if(page>1){
    const jump=all("input").find(e=>e.id.endsWith("_jump_input"));
    const go=button("跳转");
    const old=rows()[0]?.innerText;
    if(!jump || !go || !old || !Number.isSafeInteger(page)) return {error:"无法定位翻页控件"};
    jump.value=String(page);
    for(const type of ["input","change"]) jump.dispatchEvent(new Event(type,{bubbles:true}));
    go.click();
    if(!await wait(()=>rows().length && rows()[0].innerText!==old &&
      all("input").some(e=>e.id.endsWith("_jump_input") && e.value===String(page))))
      return {error:"无法确认指定页，请核对总页数"};
  }
  const list=rows();
  if(!list.length && !document.body.innerText.includes("暂无数据")) return {error:"未识别下载任务列表"};
  const tasks=list.map(row=>{
    const cells=Array.from(row.querySelectorAll("td"),e=>e.innerText.trim()).filter(Boolean);
    const i=cells.findIndex(x=>/生成|失败|排队|处理中/.test(x));
    return {status:cells[i].replace(/[\uE000-\uF8FF]/g,""),name:cells[i+1],window:cells[i+2],range:cells[i+3],created:cells[i+4]};
  });
  if(action==="tasks") return {tasks};
  const hits=tasks.filter(t=>t.name===name);
  if(hits.length!==1 || !hits[0].status.includes("生成成功")) return {error:"没有唯一的已生成任务"};
  const row=list[tasks.indexOf(hits[0])];
  for(const ev of ["mouseover","mouseenter"]) row.dispatchEvent(new MouseEvent(ev,{bubbles:true}));
  const download=await wait(()=>{
    const next=row.nextElementSibling;
    return [row,...(next && next.querySelectorAll("td").length<5?[next]:[])].flatMap(e=>Array.from(e.querySelectorAll("button"))).find(e=>e.innerText.trim()==="下载" && !e.disabled && e.getClientRects().length);
  });
  if(!download || !row.innerText.includes(name)) return {error:"该任务下载按钮不可用"};
  download.click();
  await sleep(5500);
  if (/下载失败|文件已过期|请重新生成/.test(document.body.innerText)) return {error:"平台提示文件过期或下载失败"};

  return {name,requested:true};
}
