import {useEffect,useState} from 'react'
type Feed={id:string;label:string;family:string;kind:string;source:string;latestCycle:string|null;expectedCycle:string;status:string;stationCount:number;leads:number[];records:number;elements:string[];warnings:string[]}
type Row={model:string;station:string;init:string;valid:string;lead:number;tmp?:number;dpt?:number;wsp?:number;gst?:number;gstmax?:number;gustPeriodStart?:string;gustPeriodEnd?:string;ensemble_spread?:number;ensemble_members?:number}
type Score={station:string;model:string;element:string;lead:number;days:number;n:number;mae:number;nbmMAE:number;bias:number;nbmBias:number}
type Data={generatedAt:string|null;feeds:Feed[];latestForecasts:Row[];scores:Score[];quality:{archiveRows:number;pairedCases:number;warnings:string[];comparisonMethod:string}}
const labels:Record<string,string>={tmp:'Temperature (°F)',dpt:'Dew point (°F)',wsp:'Wind (kt)',gst:'Instantaneous gust (kt)',gstmax:'Period maximum gust (kt)'}
export default function GridGuidance({refresh}:{refresh:number}){
 const [data,setData]=useState<Data|null>(null),[error,setError]=useState(''),[station,setStation]=useState('KBTR'),[element,setElement]=useState('tmp'),[lead,setLead]=useState('24')
 useEffect(()=>{let active=true;fetch(import.meta.env.BASE_URL+'data/grid-guidance.json?refresh='+refresh,{cache:'no-store'}).then(r=>{if(!r.ok)throw Error('HTTP '+r.status);return r.json()}).then(d=>{if(active){setData(d);setError('')}}).catch(e=>{if(active)setError(String(e))});return()=>{active=false}},[refresh])
 const feeds=data?.feeds??[], rows=(data?.latestForecasts??[]).filter(r=>r.station===station&&r.lead===Number(lead))
 const scores=(data?.scores??[]).filter(r=>r.station==='ALL'&&r.element===element&&r.lead===Number(lead)&&r.days===30)
 const name=(id:string)=>feeds.find(f=>f.id===id)?.label??id
 const stale=!!data?.generatedAt&&Date.now()-Date.parse(data.generatedAt)>12*3600000
 return <div className="secondary-page"><div className="intro"><div className="eyebrow">PHASE 3 · NATIVE GRID GUIDANCE</div><h1>Model guidance and <span>NBM Core comparisons</span></h1><p>Direct, original-vintage GRIB2 station samples. No MOS substitutions or fabricated model output. Ensemble products are labeled separately.</p></div>
 {error&&<div className="alert warning">Native grid collection not yet available: {error}</div>}
 {!data&&!error&&<p>Loading native guidance…</p>}
 {stale&&<p role="alert">Native guidance payload is older than 12 hours.</p>}
 {data&&<><section className="surface caveat-box"><h2>Source coverage</h2><p>{feeds.filter(f=>f.records>0).length} of {feeds.length} feeds have actual archived samples · {data.quality.archiveRows.toLocaleString()} station forecast rows · {data.generatedAt??"Awaiting collection"}</p>
 <div style={{overflowX:'auto'}}><table className="station-table"><thead><tr><th>Product</th><th>Status</th><th>Latest cycle</th><th>Forecast leads</th><th>Fields</th></tr></thead><tbody>{feeds.map(f=><tr key={f.id}><td>{f.label}<small> · {f.family}</small></td><td>{f.status} · {f.stationCount} stations</td><td>{f.latestCycle??'—'}</td><td>{f.leads.map(h=>h+'h').join(', ')||'—'}</td><td>{f.elements.join(', ')||'—'}</td></tr>)}</tbody></table></div>
 {!!data.quality.warnings.length&&<details><summary>{data.quality.warnings.length} collection/field warnings</summary><ul>{data.quality.warnings.map((w,i)=><li key={i}>{w}</li>)}</ul></details>}</section>
 <section className="surface caveat-box"><h2>Latest sampled forecasts</h2><p>Different products may use different cycles. The displayed lead is relative to each cycle, not a shared valid time.</p><div className="filter-grid">
 <label>Station <select value={station} onChange={e=>setStation(e.target.value)}>{['KBTR','KMSY','KHDC','KNEW','KASD','KMCB','KGPT'].map(x=><option key={x}>{x}</option>)}</select></label>
 <label>Element <select value={element} onChange={e=>setElement(e.target.value)}>{Object.entries(labels).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
 <label>Lead <select value={lead} onChange={e=>setLead(e.target.value)}>{[6,12,18,24,36,48,60,72,84,96,120,144,168,192,216,240].map(x=><option key={x} value={x}>{x}h</option>)}</select></label></div>
 <div style={{overflowX:'auto'}}><table className="station-table"><thead><tr><th>Product</th><th>Cycle</th><th>Valid time</th><th>{labels[element]}</th></tr></thead><tbody>{rows.filter(r=>r[element as keyof Row]!=null).map(r=><tr key={r.model}><td>{name(r.model)}</td><td>{r.init}</td><td>{r.valid}</td><td>{Number(r[element as keyof Row]).toFixed(1)}{element==="gstmax"&&<small> · {r.gustPeriodStart} to {r.gustPeriodEnd}</small>}</td></tr>)}</tbody></table></div>
 {!rows.some(r=>r[element as keyof Row]!=null)&&<p>No collected forecast for this selection.</p>}</section>
 <section className="surface caveat-box"><h2>30-day regional paired verification</h2><p>{data.quality.comparisonMethod} Preliminary samples are not evidence of a statistically significant advantage.</p>
 <div style={{overflowX:'auto'}}><table className="station-table"><thead><tr><th>Product</th><th>Cases</th><th>Model MAE</th><th>NBM Core MAE (same cases)</th><th>Bias</th></tr></thead><tbody>{scores.map(s=><tr key={s.model}><td>{name(s.model)}</td><td>{s.n}{s.n<30?' (preliminary)':''}</td><td>{s.mae.toFixed(2)}</td><td>{s.nbmMAE.toFixed(2)}</td><td>{s.bias.toFixed(2)}</td></tr>)}</tbody></table></div>{!scores.length&&<p>No complete verifying pairs yet. Forecasts must verify before scores are available.</p>}</section>
 <p>NOAA model guidance and ECMWF open data (CC BY 4.0); nearest grid point, not elevation-corrected. ECMWF ensemble samples use 50 perturbed members; dew point and member-derived wind speed are included only when every required member is decoded. Period maximum gusts are displayed with their actual interval and excluded from instantaneous verification.</p></>}
 </div>
}
