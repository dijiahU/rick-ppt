'use client';
import {useEffect,useState} from 'react';
import {useLanguage} from '@/app/language';
import type {UsageRecord} from '@/lib/usage';
import {
 DEFAULT_COST_CONFIG,
 type CostEstimatorConfig,
 type UsageGroup,
 estimateGroupCost,
 sanitizeCostConfig,
 summarizeUsageCosts,
} from '@/lib/pricing';

type Data={available:boolean;groups:UsageGroup[];records:UsageRecord[];total:number;nextOffset:number;chargingEnabled:false};
const STORAGE_KEY='rickppt.admin.costConfig.v1';

function loadSavedConfig():CostEstimatorConfig{
 if(typeof window==='undefined')return DEFAULT_COST_CONFIG;
 try{
  const raw=window.localStorage.getItem(STORAGE_KEY);
  return raw?sanitizeCostConfig(JSON.parse(raw)):DEFAULT_COST_CONFIG;
 }catch{return DEFAULT_COST_CONFIG;}
}

export default function UsagePanel({id}:{id:string}){
 const {locale}=useLanguage(),zh=locale==='zh-CN';
 const [data,setData]=useState<Data|null>(null),[error,setError]=useState(false);
 const [cfg,setCfg]=useState<CostEstimatorConfig>(DEFAULT_COST_CONFIG);
 const [basis,setBasis]=useState<'both'|'api'|'sub'>('both');

 useEffect(()=>{setCfg(loadSavedConfig());},[]);

 useEffect(()=>{let active=true;const controller=new AbortController();let timer:ReturnType<typeof setTimeout>;
  async function poll(){try{const response=await fetch(`/api/admin/jobs/${id}/usage`,{cache:'no-store',signal:controller.signal});if(!response.ok)throw Error();const value=await response.json() as Data;if(active){setData(value);setError(false);}}catch{if(active)setError(true);}finally{if(active)timer=setTimeout(poll,5000);}}
  void poll();return()=>{active=false;controller.abort();clearTimeout(timer);};
 },[id]);

 function updateCfg(patch:Partial<CostEstimatorConfig>){
  setCfg(prev=>{
   const next=sanitizeCostConfig({...prev,...patch});
   try{window.localStorage.setItem(STORAGE_KEY,JSON.stringify(next));}catch{}
   return next;
  });
 }

 const num=(n:number|null)=>n===null?'—':n.toLocaleString(locale);
 const usd=(n:number|null,digits=4)=>n===null?'—':new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',minimumFractionDigits:digits,maximumFractionDigits:digits}).format(n);
 const cny=(n:number|null,digits=2)=>n===null?'—':`¥${n.toLocaleString(locale,{minimumFractionDigits:digits,maximumFractionDigits:digits})}`;
 const pct=(n:number|null)=>n===null?'—':`${n.toFixed(2)}%`;

 const groups=data?.groups??[];
 const apiGroups=groups.filter(g=>g.source==='api');
 const unpriced=apiGroups.reduce((n,g)=>n+g.unpricedCalls,0);
 const knownApiCost=apiGroups.reduce((n,g)=>n+(g.costMicrousd??0),0);
 const hasKnownApiPrice=apiGroups.some(g=>g.costMicrousd!==null);
 const summary=summarizeUsageCosts(groups,cfg);
 const {buckets}=summary;
 const sourceLabel=(s:UsageGroup['source'])=>s==='api'?'API':s==='codex'?'GPT (Codex)':'Gemini (agy)';

 return <section className="admin-usage" aria-label={zh?'内部用量账本':'Internal usage ledger'}>
  <h3>{zh?'内部用量与双口径成本账本':'Internal usage & dual-basis cost ledger'}</h3>
  <p className="fineprint">{zh?'仅管理员可见 · 仅记录成本，不扣款 · 含 GPT (Codex) 与 Gemini (Antigravity) 全量回执':'Administrator only · Cost recording, no charges · Tracks GPT (Codex) and Gemini (Antigravity)'}</p>
  {error&&<p role="alert">{zh?'用量暂时无法刷新，已有数据可能过期。':'Unable to refresh usage. Displayed records may be out of date.'}</p>}
  {!data?<p>{zh?'正在读取…':'Loading…'}</p>:!data.available?<p>{zh?'暂无用量记录。历史任务不补造数据。':'No usage receipts. Historical usage is not fabricated.'}</p>:<>
   <div className="usage-cards">
    <article>
     <span>{zh?'GPT (Codex) 总 Token':'GPT (Codex) tokens'}</span>
     <strong>{buckets.codex.reportedCalls>0?num(buckets.codex.totalTokens):'—'}</strong>
     <small>{zh?`新鲜 ${num(buckets.codex.uncachedInputTokens)} · 缓存 ${num(buckets.codex.cachedInputTokens)} · 输出 ${num(buckets.codex.outputTokens)}`:`Fresh ${num(buckets.codex.uncachedInputTokens)} · Cached ${num(buckets.codex.cachedInputTokens)} · Out ${num(buckets.codex.outputTokens)}`}</small>
    </article>
    <article>
     <span>{zh?'Gemini (agy) 总 Token':'Gemini (agy) tokens'}</span>
     <strong>{buckets.agy.reportedCalls>0?num(buckets.agy.totalTokens):'—'}</strong>
     <small>{zh?`新鲜 ${num(buckets.agy.uncachedInputTokens)} · 缓存 ${num(buckets.agy.cachedInputTokens)} · 输出 ${num(buckets.agy.outputTokens)}（思考 ${num(buckets.agy.reasoningTokens)}）`:`Fresh ${num(buckets.agy.uncachedInputTokens)} · Cached ${num(buckets.agy.cachedInputTokens)} · Out ${num(buckets.agy.outputTokens)} (think ${num(buckets.agy.reasoningTokens)})`}</small>
    </article>
    <article>
     <span>{zh?'直连 API Token / 已核价':'Direct API tokens / billed'}</span>
     <strong>{buckets.api.reportedCalls>0?num(buckets.api.totalTokens):'—'}</strong>
     <small>{hasKnownApiPrice?`${usd(knownApiCost/1_000_000,4)} / ${cny((knownApiCost/1_000_000)*cfg.usdToCny,2)}`:(zh?`待核价 ${num(unpriced)} 次`:`${num(unpriced)} unpriced`)}</small>
    </article>
   </div>

   <div className="usage-basis-toggle" role="group" aria-label={zh?'费用口径切换':'Cost basis view'}>
    {(['both','api','sub'] as const).map(mode=><button key={mode} type="button" aria-pressed={basis===mode} onClick={()=>setBasis(mode)}>
     {mode==='both'?(zh?'双口径并排':'Both bases'):mode==='api'?(zh?'仅官方 API 价':'Official API only'):(zh?'仅订阅摊销价':'Subscription only')}
    </button>)}
   </div>

   <div className="usage-cost-grid">
    {basis!=='sub'&&<article>
     <span>{zh?'按官方 API 标准价估算（非账单）':'Estimated @ Official API Rates (ref.)'}</span>
     <strong>{usd(buckets.all.apiUsd,2)} / {cny(buckets.all.apiCny,2)}</strong>
     <small>
      {zh
       ?`GPT ${usd(buckets.codex.apiUsd,2)} (${cny(buckets.codex.apiCny,1)}) · Gemini ${usd(buckets.agy.apiUsd,2)} (${cny(buckets.agy.apiCny,1)})${buckets.api.reportedCalls>0?` · API ${usd(buckets.api.apiUsd,2)}`:''}`
       :`GPT ${usd(buckets.codex.apiUsd,2)} (${cny(buckets.codex.apiCny,1)}) · Gemini ${usd(buckets.agy.apiUsd,2)} (${cny(buckets.agy.apiCny,1)})${buckets.api.reportedCalls>0?` · API ${usd(buckets.api.apiUsd,2)}`:''}`}
     </small>
    </article>}
    {basis!=='api'&&<article>
     <span>{zh?`按订阅摊销估算（GPT $${cfg.gptSubUsdPerMonth} + Gemini $${cfg.geminiSubUsdPerMonth}）`:`Estimated @ Subscription Amortization ($${cfg.gptSubUsdPerMonth} + $${cfg.geminiSubUsdPerMonth})`}</span>
     <strong>{usd(summary.combinedSubPlusApiUsd,2)} / {cny(summary.combinedSubPlusApiCny,2)}</strong>
     <small>
      {zh
       ?`GPT ${usd(buckets.codex.subUsd,2)} (${cny(buckets.codex.subCny,1)}, 占月参考额 ${pct(buckets.codex.subQuotaPct)}) · Gemini ${usd(buckets.agy.subUsd,2)} (${cny(buckets.agy.subCny,1)}, 占月参考额 ${pct(buckets.agy.subQuotaPct)})`
       :`GPT ${usd(buckets.codex.subUsd,2)} (${cny(buckets.codex.subCny,1)}, ${pct(buckets.codex.subQuotaPct)}/mo) · Gemini ${usd(buckets.agy.subUsd,2)} (${cny(buckets.agy.subCny,1)}, ${pct(buckets.agy.subQuotaPct)}/mo)`}
     </small>
    </article>}
   </div>

   <details className="usage-estimator-cfg">
    <summary>{zh?`调整参考汇率与订阅折算参数（当前 1 USD = ¥${cfg.usdToCny}，GPT $${cfg.gptSubUsdPerMonth}÷$${cfg.gptSubMonthlyApiEquivUsd}，Gemini $${cfg.geminiSubUsdPerMonth}÷$${cfg.geminiSubMonthlyApiEquivUsd}）`:`Adjust FX & subscription assumptions (1 USD = ¥${cfg.usdToCny})`}</summary>
    <div className="usage-cfg-fields">
     <label><span>{zh?'汇率 USD→RMB':'FX USD→RMB'}</span><input type="number" step="0.01" min="1" value={cfg.usdToCny} onChange={e=>updateCfg({usdToCny:Number(e.target.value)})}/></label>
     <label><span>{zh?'GPT 订阅月费 (USD)':'GPT sub (USD/mo)'}</span><input type="number" step="10" min="1" value={cfg.gptSubUsdPerMonth} onChange={e=>updateCfg({gptSubUsdPerMonth:Number(e.target.value)})}/></label>
     <label><span>{zh?'GPT 月等效 API 额 (USD)':'GPT API-equiv/mo (USD)'}</span><input type="number" step="100" min="10" value={cfg.gptSubMonthlyApiEquivUsd} onChange={e=>updateCfg({gptSubMonthlyApiEquivUsd:Number(e.target.value)})}/></label>
     <label><span>{zh?'Gemini 订阅月费 (USD)':'Gemini sub (USD/mo)'}</span><input type="number" step="10" min="1" value={cfg.geminiSubUsdPerMonth} onChange={e=>updateCfg({geminiSubUsdPerMonth:Number(e.target.value)})}/></label>
     <label><span>{zh?'Gemini 月等效 API 额 (USD)':'Gemini API-equiv/mo (USD)'}</span><input type="number" step="100" min="10" value={cfg.geminiSubMonthlyApiEquivUsd} onChange={e=>updateCfg({geminiSubMonthlyApiEquivUsd:Number(e.target.value)})}/></label>
     <button type="button" onClick={()=>{setCfg(DEFAULT_COST_CONFIG);try{window.localStorage.removeItem(STORAGE_KEY);}catch{}}}>{zh?'恢复默认':'Reset'}</button>
    </div>
    <p className="fineprint">{zh?'参考依据（2026-12）：GPT-6 Sol $2/$0.10/$10、Gemini 4 Neon $3/$0.15/$15（每百万 token）；订阅无固定官方 token 上限，默认按社区实测等效 API 额度折算（ChatGPT Pro $200 ≈ $2,800/月，Google AI Ultra 5x $100 ≈ $2,000/月），仅作参考估算，非正式账单。':'Reference (2026-12): GPT-6 Sol $2/$0.10/$10, Gemini 4 Neon $3/$0.15/$15 per 1M tokens. Subscriptions use rolling quotas rather than fixed token caps; default amortization assumes ~$2,800/mo API-equiv for $200 Pro and ~$2,000/mo for $100 Ultra 5x. Reference estimates only.'}</p>
   </details>

   <div className="admin-table-wrap"><table><thead><tr>
    <th>{zh?'来源 / 模型 / 阶段':'Source / model / stage'}</th>
    <th>{zh?'总输入 / 缓存读 / 缓存写':'Input / cached / write'}</th>
    <th>{zh?'输出 / 思考推理':'Output / reasoning'}</th>
    <th>{zh?'回执 / 调用':'Reported / calls'}</th>
    {basis!=='sub'&&<th>{zh?'官方 API 估算':'API Est. (USD / ¥)'}</th>}
    {basis!=='api'&&<th>{zh?'订阅摊销估算':'Sub Est. (USD / ¥)'}</th>}
   </tr></thead><tbody>{groups.map(g=>{
    const est=estimateGroupCost(g,cfg);
    return <tr key={[g.source,g.provider,g.model,g.stage].join(':')}>
     <td>{sourceLabel(g.source)}<small>{g.model}</small><small>{g.stage}</small></td>
     <td>{num(g.inputTokens)}<small>{num(g.cachedInputTokens)} / {num(g.cacheWriteTokens)}</small></td>
     <td>{num(g.outputTokens)}<small>{num(g.reasoningTokens)}</small></td>
     <td>{g.reportedCalls} / {g.calls}</td>
     {basis!=='sub'&&<td>{usd(est.apiUsd,4)}<small>{cny(est.apiCny,2)}{est.apiUsd===null?'':est.fromConfiguredRate?'':(zh?' · 估算':' · est')}</small></td>}
     {basis!=='api'&&<td>{g.source==='api'?'—':<>{usd(est.subUsd,4)}<small>{cny(est.subCny,2)}</small></>}</td>}
    </tr>;
   })}</tbody></table></div>
   <details><summary>{zh?'查看逐次回执':'View individual receipts'} · {Math.min(data.total,100)} / {data.total}</summary><pre>{JSON.stringify(data.records,null,2)}</pre></details>
  </>}
 </section>;
}
