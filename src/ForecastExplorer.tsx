import {useEffect,useState} from 'react'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis,YAxis } from 'recharts'
import { ELEMENTS, chartRows, cycles, departures, finite, nearestStation, points, selectVintage, threshold } from './forecastLogic'
import type {Element,Forecast,Index,Series,StationData} from './forecastLogic'
import './forecast-explorer.css'

const DEFAULT=['NBM_CORE','HRRR','RRFS','GFS_RAW','IFS','AIFS','NBS']
const COLORS=['#167f83','#3b67c9','#a55b23','#8059b7','#b53f62','#23794b','#936718','#507d9b','#64748b','#bc692c','#336ba2','#587535','#8b4779','#155f60','#7057ae','#b36b4b','#4d747d']
const HOUR=3600000
type Mode='meteogram'|'cycles'|'departure'|'threshold'
const MODES: {id:Mode;label:string}[]=[{id:'meteogram',label:'Meteogram'},{id:'cycles',label:'Cycle comparison'},{id:'departure',label:'NBM departures'},{id:'threshold',label:'Threshold tools'}]
const fmt=(t:string|number|null|undefined,zone:string,short=false)=>t==null?'—':new Intl.DateTimeFormat('en-US',{timeZone:zone,month:'short',day:'numeric',hour:'numeric',minute:'2-digit',...(short?{}:{timeZoneName:'short'})}).format(new Date(t))
const val=(v:unknown,sign=false)=>finite(v)?(sign&&v>0?'+':'')+v.toFixed(1):'—'
const download=(rows:string[][],name:string)=>{const b=new Blob([rows.map(r=>r.map(x=>'"'+String(x).replace(/"/g,'""')+'"').join(',')).join('\n')+'\n'],{type:'text/csv'});const u=URL.createObjectURL(b),a=document.createElement('a');a.href=u;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(u),1000)}
async function load<T>(path:string,refresh:number):Promise<T>{const res=await fetch(import.meta.env.BASE_URL+'data/explorer/'+path+'?refresh='+refresh,{cache:'no-store'});if(!res.ok)throw Error('HTTP '+res.status);return res.json()}

export default function ForecastExplorer({refresh}:{refresh:number}){
 const [index,setIndex]=useState<Index|null>(null),[station,setStation]=useState('KBTR'),[data,setData]=useState<StationData|null>(null)
 const [indexError,setIndexError]=useState(''),[stationError,setStationError]=useState('')
 const [mode,setMode]=useState<Mode>('meteogram'),[element,setElement]=useState<Element>('tmp'),[horizon,setHorizon]=useState(72),[zone,setZone]=useState('America/Chicago')
 const [selected,setSelected]=useState<string[]>(DEFAULT),[vintage,setVintage]=useState('latest'),[single,setSingle]=useState('NBM_CORE'),[aCycle,setACycle]=useState(''),[bCycle,setBCycle]=useState('')
 const [baseline,setBaseline]=useState('same'),[limit,setLimit]=useState('32'),[op,setOp]=useState<'le'|'ge'>('le'),[lat,setLat]=useState(''),[lon,setLon]=useState(''),[timePick,setTimePick]=useState('')
 useEffect(()=>{let live=true;load<Index>('index.json',refresh).then(d=>{if(live){setIndex(d);setIndexError('')}}).catch(e=>{if(live)setIndexError(String(e))});return()=>{live=false}},[refresh])
 useEffect(()=>{let live=true;setData(null);setStationError('');load<StationData>(station+'.json',refresh).then(d=>{if(live){if(d.station!==station||d.schemaVersion!==1)throw Error('Wrong station or schema');setData(d)}}).catch(e=>{if(live)setStationError(String(e))});return()=>{live=false}},[station,refresh])
 const active=data?.station===station?data:null, rows=active?.forecasts??[], observations=active?.observations??[]
 const current=Date.now(), start=current-24*HOUR,end=current+horizon*HOUR
 const name=(id:string)=>index?.products.find(p=>p.id===id)?.label??id
 const palette=(id:string)=>COLORS[Math.max(0,index?.products.findIndex(p=>p.id===id)??0)%COLORS.length]
 const allCycles=cycles(rows), modelCycles=cycles(rows,single)
 const chosenA=modelCycles.includes(aCycle)?aCycle:modelCycles[0]??''
 const chosenB=modelCycles.includes(bCycle)&&bCycle!==chosenA?bCycle:modelCycles.find(c=>c!==chosenA)??''
 const fixedVintage=allCycles.includes(vintage)?vintage:'latest'
 const baseCycles=cycles(rows,'NBM_CORE')
 const baseChoice=baseline==='same'||baseCycles.includes(baseline)?baseline:'same'
 const products=index?.products??[]
 const modelSeries:Series[]=selected.map(id=>{const cycle=fixedVintage==='latest'?active?.latestCycles[id]:fixedVintage;return{id,label:name(id),rows:selectVintage(rows,id,cycle),color:palette(id)}})
 const cycleSeries:Series[]=[{id:'cycleA',label:name(single)+' · '+fmt(chosenA||null,'UTC'),rows:selectVintage(rows,single,chosenA),color:'#167f83'},{id:'cycleB',label:name(single)+' · '+fmt(chosenB||null,'UTC'),rows:selectVintage(rows,single,chosenB),color:'#b36b4b',dash:'6 4'}]
 const depSeries=modelSeries.filter(s=>s.id!=='NBM_CORE').map(s=>({...s,rows:departures(s.rows,baseChoice==='same'?rows.filter(r=>r.product==='NBM_CORE'):selectVintage(rows,'NBM_CORE',baseChoice),element,baseChoice==='same')}))
 const series=mode==='cycles'?cycleSeries:mode==='departure'?depSeries:modelSeries
 const chartData=chartRows(series,mode==='meteogram'?observations:[],element,start,end)
 const plotted=series.filter(s=>points(s.rows,element,start,end).length>0)
 const validTimes=[...new Set(series.flatMap(s=>points(s.rows,element,start,end).map(r=>r.valid)))].sort()
 const selectedValid=validTimes.includes(timePick)?timePick:validTimes.find(t=>Date.parse(t)>=current)??validTimes[validTimes.length-1]??''
 const recent=observations.filter(o=>Date.parse(o.valid)<=current)
 const latestObs=recent[recent.length-1]
 const location=index?.stations.find(s=>s.id===station)
 const near=lat.trim()&&lon.trim()?nearestStation(index?.stations??[],Number(lat),Number(lon)):null
 const lim=Number(limit), validLimit=limit.trim()!==''&&finite(lim)
 const futureStart=current
 const stale=active&&current-Date.parse(active.generatedAt)>8*HOUR
 const staleObs=latestObs&&current-Date.parse(latestObs.valid)>3*HOUR
 const toggle=(id:string)=>setSelected(old=>old.includes(id)?old.filter(x=>x!==id):[...old,id])
 const updateElement=(e:Element)=>{setElement(e);setLimit(String(ELEMENTS[e].threshold));setOp(e==='tmp'?'le':'ge');setTimePick('')}
 const at=(s:Series)=>s.rows.find(r=>r.valid===selectedValid&&finite(r.values[element]))
 const exportCSV=()=>{
   const header=['station','product','initialization_utc','valid_utc','lead_h','element','value','unit','receipt_utc','source_url','gust_period_start_utc','gust_period_end_utc','value_kind','nbm_initialization_utc','nbm_value','original_model_value','threshold_condition','threshold_value','threshold_met']
   const csv=series.flatMap(s=>points(s.rows,element,mode==='threshold'?futureStart:start,end).map(r=>{
     const d=mode==='departure'?depSeries.find(x=>x.id===s.id)?.rows.find(x=>x.valid===r.valid):undefined
     return [station,mode==='cycles'?single:s.id,r.init,r.valid,String(r.lead),element,String(r.values[element]),ELEMENTS[element].unit,r.receivedAt??'',r.sourceRef??'',r.gustPeriodStart??'',r.gustPeriodEnd??'',mode==='departure'?'model_minus_nbm':'forecast',d?.baseline.init??'',d?String(d.baselineValue):'',d?String(d.original):'',mode==='threshold'?op:'',mode==='threshold'&&validLimit?String(lim):'',mode==='threshold'&&validLimit?String(op==='le'?r.values[element]!<=lim:r.values[element]!>=lim):'']
   }))
   if(mode==='meteogram')for(const o of observations)if(Date.parse(o.valid)>=start&&Date.parse(o.valid)<=end&&finite(o.values[element]))csv.push([station,'ASOS','',o.valid,'',element,String(o.values[element]),ELEMENTS[element].unit,'','','','','observation','','','','','',''])
   download([header,...csv],station+'-'+mode+'-'+element+'.csv')
 }
 const fieldObs=recent.filter(o=>finite(o.values[element]))
 const selectedObs=fieldObs[fieldObs.length-1]
 return <div className="fx-page">
  <div className="intro"><div className="eyebrow">OPERATIONAL FORECAST EXPLORER · GULF SOUTH</div><h1>Explore <span>forecast guidance</span></h1><p>Real archived model cycles and ASOS reports. Compare guidance at the same valid time without silently mixing model vintages.</p></div>
  {indexError&&<div className="alert warning" role="alert">Forecast index unavailable: {indexError}</div>}
  <section className="surface fx-panel">
   <div className="fx-top"><div><span className="kicker">LOCATION &amp; WEATHER ELEMENT</span><h2>{location?.name??station} <span className="fx-muted">{station}</span></h2></div><small>Export updated {fmt(active?.generatedAt,zone)}</small></div>
   <div className="fx-controls">
    <label>Station<select id="fx-station" value={station} onChange={e=>{setStation(e.target.value);setTimePick('');setVintage('latest');setACycle('');setBCycle('');setBaseline('same')}}>{(index?.stations??[{id:station,name:station}]).map(s=><option key={s.id} value={s.id}>{s.name} · {s.id}</option>)}</select></label>
    <label>Element<select id="fx-element" value={element} onChange={e=>updateElement(e.target.value as Element)}>{Object.entries(ELEMENTS).map(([id,e])=><option key={id} value={id}>{e.label} ({e.unit})</option>)}</select></label>
    <label>Forecast horizon<select id="fx-horizon" value={horizon} onChange={e=>setHorizon(+e.target.value)}>{[24,48,72,120,168,240].map(h=><option key={h} value={h}>{h} hours</option>)}</select></label>
    <label>Time zone<select id="fx-zone" value={zone} onChange={e=>setZone(e.target.value)}><option value="America/Chicago">Central time</option><option value="UTC">UTC</option></select></label>
   </div>
   <details className="fx-location"><summary>Find the nearest supported station by coordinates</summary><div className="fx-controls"><label>Latitude<input type="number" step="any" min="-90" max="90" value={lat} onChange={e=>setLat(e.target.value)} placeholder="30.5"/></label><label>Longitude<input type="number" step="any" min="-180" max="180" value={lon} onChange={e=>setLon(e.target.value)} placeholder="-90.4"/></label><div>{near?<><p>{near.station.name} · {near.km.toFixed(1)} km away</p><button className="fx-button" onClick={()=>{setStation(near.station.id);setTimePick('')}}>Use {near.station.id}</button></>:<small>Enter valid latitude and longitude.</small>}</div></div><small>Station proxy only; this does not create a forecast at arbitrary coordinates.</small></details>
  </section>
  {stationError&&<div className="alert warning" role="alert">Station data unavailable: {stationError}</div>}
  {!active&&!stationError&&<p className="fx-empty">Loading station forecasts and observations…</p>}
  {active&&<>
   <div className="fx-current"><div className="surface fx-metric"><span>Latest {ELEMENTS[element].label.toLowerCase()} observation</span><strong>{val(selectedObs?.values[element])} <small>{ELEMENTS[element].unit}</small></strong><small>{fmt(selectedObs?.valid,zone)} · ASOS{selectedObs&&current-Date.parse(selectedObs.valid)>3*HOUR?" · older than 3h":""}</small></div><div className="surface fx-metric"><span>Latest ASOS report</span><strong>{latestObs?((current-Date.parse(latestObs.valid))/HOUR).toFixed(1)+' h ago':'—'}</strong><small>{staleObs?'Stale report · over 3 hours':'Actual report time, not a model estimate'}</small></div><div className="surface fx-metric"><span>Available guidance</span><strong>{Object.keys(active.latestCycles).length} products</strong><small>{active.forecasts.length.toLocaleString()} archived cycle/valid-time rows</small></div></div>
   {(stale||staleObs)&&<div className="alert warning" role="alert">{stale?'Forecast export older than 8 hours. ':''}{staleObs?'Latest ASOS report older than 3 hours.':''} Check cycle and valid times before use.</div>}
   <div className="fx-tabs" role="group" aria-label="Forecast tools">{MODES.map(m=><button key={m.id} type="button" aria-pressed={mode===m.id} className={mode===m.id?'active':''} onClick={()=>{setMode(m.id);setTimePick('')}}>{m.label}</button>)}</div>
   <section className="surface fx-panel">
    <div className="fx-top"><div><span className="kicker">{mode==='cycles'?'RUN-TO-RUN TREND':mode==='departure'?'EXACT MATCH TO NBM CORE':mode==='threshold'?'SAMPLED THRESHOLD EXCEEDANCE':'MODEL SELECTION'}</span><h2>{MODES.find(m=>m.id===mode)?.label}</h2></div><button className="fx-button" onClick={exportCSV} disabled={!validTimes.length&&!(mode==="meteogram"&&recent.some(o=>finite(o.values[element])))}>Export selected CSV</button></div>
    {mode==='cycles'?<div className="fx-controls">
      <label>Product<select id="fx-cycle-product" value={single} onChange={e=>{setSingle(e.target.value);setACycle('');setBCycle('')}}>{products.map(p=><option key={p.id} value={p.id}>{p.label}</option>)}</select></label>
      <label>Cycle A<select id="fx-cycle-a" value={chosenA} onChange={e=>setACycle(e.target.value)}>{modelCycles.map(c=><option key={c} value={c}>{fmt(c,'UTC')}</option>)}</select></label>
      <label>Cycle B<select id="fx-cycle-b" value={chosenB} onChange={e=>setBCycle(e.target.value)}>{modelCycles.filter(c=>c!==chosenA).map(c=><option key={c} value={c}>{fmt(c,'UTC')}</option>)}</select></label>
      <p className="fx-muted">Compare the same product at identical valid times. Cycle A minus B in the table below; no matched time means no difference.</p>
    </div>:<>
      <div className="fx-controls"><label>Forecast vintage<select id="fx-vintage" value={fixedVintage} onChange={e=>setVintage(e.target.value)}><option value="latest">Latest collected cycle per model</option>{allCycles.map(c=><option key={c} value={c}>{fmt(c,'UTC')} · same initialization</option>)}</select></label>
       {mode==='departure'&&<label>NBM Core baseline<select id="fx-baseline" value={baseChoice} onChange={e=>setBaseline(e.target.value)}><option value="same">Same initialization as each model</option>{baseCycles.map(c=><option key={c} value={c}>{fmt(c,'UTC')} · fixed baseline</option>)}</select></label>}
       {mode==='threshold'&&<><label>Condition<select id="fx-threshold-op" value={op} onChange={e=>setOp(e.target.value as 'le'|'ge')}><option value="le">At or below (≤)</option><option value="ge">At or above (≥)</option></select></label><label>Threshold ({ELEMENTS[element].unit})<input id="fx-threshold" type="number" step="0.1" value={limit} onChange={e=>setLimit(e.target.value)}/></label></>}
      </div>
      <div className="fx-models">{products.map(p=><label key={p.id} className={selected.includes(p.id)?'selected':''} title={p.family+' · '+p.source}><input type="checkbox" checked={selected.includes(p.id)} onChange={()=>toggle(p.id)}/><i style={{background:palette(p.id)}}/>{p.label}</label>)}</div>
      <div className="fx-actions"><button className="fx-button" onClick={()=>setSelected(DEFAULT)}>Default models</button><button className="fx-button" onClick={()=>setSelected(products.map(p=>p.id))}>All models</button><button className="fx-button" onClick={()=>setSelected([])}>Clear</button></div>
      <p className="fx-muted">{fixedVintage==='latest'?'Latest collected cycles can differ in age; inspect initialization in the table.':'Only the explicitly selected initialization is shown; unavailable products stay missing.'}</p>
    </>}
    {mode==='threshold'&&<p className="fx-muted">Counts below are sampled forecast points between now and the selected horizon. No interpolation, duration estimate, or ensemble probability is inferred.</p>}
    {mode==='departure'&&<p className="fx-muted">Model minus NBM Core, matched by exact valid time{baseChoice==='same'?' and initialization':''}. No substitute for missing NBM points. Positive means higher than NBM.</p>}
    {element==='gstmax'&&<p className="fx-muted">Maximum gust covers the GRIB-reported interval, not an instantaneous wind gust. Departure matches require identical periods; ASOS gusts are not plotted against period maxima.</p>}
    <div className="fx-chart" aria-label={ELEMENTS[element].label+' forecast chart'}>
     {chartData.length>0?<ResponsiveContainer width="100%" height={360}><LineChart data={chartData} margin={{top:14,right:16,bottom:8,left:8}}><CartesianGrid strokeDasharray="3 4" stroke="#d9e5e9"/><XAxis dataKey="time" type="number" scale="time" domain={[start,end]} tickFormatter={t=>fmt(t,zone,true)} minTickGap={35} fontSize={10}/><YAxis domain={['auto','auto']} unit={ELEMENTS[element].unit} width={58} fontSize={11}/><Tooltip labelFormatter={t=>fmt(Number(t),zone)} formatter={(v,n)=>[val(v,mode==='departure')+' '+ELEMENTS[element].unit,n]}/><ReferenceLine x={current} stroke="#72869a" strokeDasharray="4 4" label={{value:'NOW',position:'insideTopRight',fill:'#536b7a',fontSize:10}}/>{mode==='departure'&&<ReferenceLine y={0} stroke="#718596"/>}{mode==='threshold'&&validLimit&&<ReferenceLine y={lim} stroke="#c14c3d" strokeDasharray="5 3" ifOverflow="extendDomain" label={{value:'Threshold '+lim,position:'insideTopRight',fill:'#a84137',fontSize:11}}/>}
      {plotted.map(s=><Line key={s.id} dataKey={s.id} name={s.label} stroke={s.color} strokeWidth={2} strokeDasharray={s.dash} connectNulls type="linear" dot={{r:2}} activeDot={{r:4}} isAnimationActive={false}/>)}
      {mode==='meteogram'&&element!=='gstmax'&&<Line dataKey="observed" name="ASOS observations" stroke="#172b40" strokeWidth={2.5} dot={false} connectNulls isAnimationActive={false}/>}
     </LineChart></ResponsiveContainer>:<div className="fx-empty">No actual samples match this selection. Try another product, cycle, station, element or horizon.</div>}
    </div>
    <div className="fx-legend">{plotted.map(s=><span key={s.id}><i style={{background:s.color}}/>{s.label}</span>)}{mode==='meteogram'&&element!=='gstmax'&&<span><i style={{background:'#172b40'}}/>ASOS</span>}</div>
    <small className="fx-muted">Lines visually connect available samples; intermediate values are not generated. Charts show up to 24 hours of recent history and the selected future window.</small>
   </section>
   {mode==='threshold'?<section className="surface fx-panel"><h2>Threshold summary · {location?.name??station}</h2><p className="fx-muted">Earliest and latest hits are sampled times, not onset or end times.</p>{!validLimit?<p>Enter a finite numeric threshold.</p>:<div className="fx-scroll"><table className="fx-table"><thead><tr><th>Product</th><th>Initialization UTC</th><th>Samples meeting threshold</th><th>First sample</th><th>Last sample</th><th>Range ({ELEMENTS[element].unit})</th></tr></thead><tbody>{modelSeries.map(s=>{const q=threshold(s.rows,element,lim,op,futureStart,end);return <tr key={s.id}><td>{s.label}</td><td>{s.rows[0]?.init??'—'}</td><td>{q.n?q.hits+' / '+q.n:'No samples'}</td><td>{fmt(q.first,zone)}</td><td>{fmt(q.last,zone)}</td><td>{q.n?val(q.min)+' to '+val(q.max):'—'}</td></tr>})}</tbody></table></div>}</section>:
   <section className="surface fx-panel"><div className="fx-top"><div><h2>{mode==='cycles'?'Cycle change at a selected valid time':mode==='departure'?'NBM comparison at a selected valid time':'Forecasts at a selected valid time'}</h2><p className="fx-muted">Exact sampled timestamps only. Missing values remain missing.</p></div><label>Valid time<select id="fx-valid" value={selectedValid} onChange={e=>setTimePick(e.target.value)}>{validTimes.map(t=><option key={t} value={t}>{fmt(t,zone)}</option>)}</select></label></div>
   {mode==='cycles'&&(()=>{const a=at(cycleSeries[0]),b=at(cycleSeries[1]);const compatible=a&&b&&(element!=='gstmax'||a.gustPeriodStart===b.gustPeriodStart&&a.gustPeriodEnd===b.gustPeriodEnd);return <p className="fx-change">Cycle A − B: <strong>{compatible?val(a!.values[element]!-b!.values[element]!,true):'No comparable pair'} {compatible?ELEMENTS[element].unit:''}</strong></p>})()}
   <div className="fx-scroll"><table className="fx-table"><thead><tr><th>Product</th><th>Initialization UTC</th><th>Lead</th>{mode==='departure'?<><th>Model</th><th>NBM Core</th><th>NBM initialization UTC</th><th>Departure</th></>:<th>{ELEMENTS[element].label} ({ELEMENTS[element].unit})</th>}<th>Received UTC</th><th>Source</th></tr></thead><tbody>{series.map(s=>{const p=at(s);const d=mode==='departure'?depSeries.find(x=>x.id===s.id)?.rows.find(x=>x.valid===selectedValid):undefined;return <tr key={s.id}><td>{s.label}</td><td>{p?.init??s.rows[0]?.init??'—'}</td><td>{p?p.lead+'h':'—'}</td>{mode==='departure'?<><td>{val(d?.original)}</td><td>{val(d?.baselineValue)}</td><td>{d?.baseline.init??'—'}</td><td>{val(d?.values[element],true)}</td></>:<td>{val(p?.values[element])}{p?.gustPeriodStart&&element==='gstmax'&&<small className="fx-muted"> · {fmt(p.gustPeriodStart,zone)} to {fmt(p.gustPeriodEnd,zone)}</small>}</td>}<td>{p?.receivedAt??'Unknown / not exported'}</td><td>{p?.sourceRef?<a href={p.sourceRef} target="_blank" rel="noreferrer">Native file</a>:index?.products.find(x=>x.id===s.id)?.source??'—'}{p?.gridDistanceKm!=null&&<small> · {p.gridDistanceKm.toFixed(1)} km</small>}</td></tr>})}</tbody></table></div>
   </section>}
   <section className="surface fx-panel"><h2>Recent observations · ASOS</h2><p className="fx-muted">Most recent reports; temperature/dew point in °F, winds in kt. An absent gust does not mean zero.</p><div className="fx-scroll"><table className="fx-table"><thead><tr><th>Report time</th><th>Temperature</th><th>Dew point</th><th>Wind</th><th>Gust</th></tr></thead><tbody>{recent.slice(-8).reverse().map(o=><tr key={o.valid}><td>{fmt(o.valid,zone)}</td><td>{val(o.values.tmp)}</td><td>{val(o.values.dpt)}</td><td>{val(o.values.wsp)}</td><td>{val(o.values.gst)}</td></tr>)}</tbody></table></div></section>
   <p className="fx-muted">Independent research interface. Native nearest-gridpoint samples and MOS station guidance are distinct. Ensemble means are not probabilities. No arbitrary-point gridded forecast or interpolation. NOAA and ECMWF open data (CC BY 4.0).</p>
  </>}
 </div>
}
