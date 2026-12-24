import {useEffect,useState} from 'react'
import {Bar,BarChart,CartesianGrid,Legend,Line,LineChart,ReferenceLine,ResponsiveContainer,Tooltip,XAxis,YAxis} from 'recharts'
import './forecast-explorer.css'
type CI={low:number|null;high:number|null;blocks:number;days:number}
type Event={event:string;threshold:number;op:string;n:number;hits:number;misses:number;falseAlarms:number;correctNegatives:number;pod:number|null;far:number|null;csi:number|null;frequencyBias:number|null}
type Det={dataset:string;product:string;element:string;lead:string;station:string;regime:string;cohort:string;baselineProduct:string|null;n:number;windows:number;mae:number;bias:number;rmse:number;medianError:number;p90AbsError:number;maeCI:CI;biasCI:CI;deltaCI?:CI;baselineMAE?:number;maeDifference?:number;skill?:number|null;events:Event[]}
type Q={dataset:string;element:string;lead:string;station:string;n:number;windows:number;wis:number;medianMAE:number;coverage50:number;coverage80:number;width50:number;width80:number;quantiles:{p:number;below:number;atOrBelow:number;pinball:number}[]}
type Ens={product:string;element:string;lead:string;station:string;n:number;windows:number;crps:number;ensembleMeanRMSE:number;rmsSpread:number;memberCount:number;rankHistogram:number[]}
type Rel={product:string;element:string;lead:string;station:string;event:string;threshold:number;op:string;n:number;events:number;eventRate:number;brier:number;descriptiveBSS:number|null;reliability:{bin:number;n:number;forecastProbability:number;observedFrequency:number}[]}
type Data={schemaVersion:number;generatedAt:string;units:Record<string,string>;coverage:Record<string,number>;methodNotes:string[];deterministic:Det[];quantile:Q[];ensemble:Ens[];reliability:Rel[];extendedHealth:{forecastRows:number;observationRows:number;sourceCounts:Record<string,number>;warnings:string[]}}
const fmt=(n:number|null|undefined,d=2)=>n==null||!Number.isFinite(n)?'—':n.toFixed(d)
const pct=(n:number|null|undefined)=>n==null?'—':(n*100).toFixed(1)+'%'
const unique=(xs:string[])=>[...new Set(xs)].sort()
const labels:Record<string,string>={tmp:'Temperature',dpt:'Dew point',wsp:'Sustained wind',gst:'Instantaneous gust',gstmax:'Period max gust',tmax18:'18h maximum temperature',tmin18:'18h minimum temperature',vis:'Visibility (capped 10 mi)',cig:'Ceiling (capped 5000 ft)',qpf6:'Six-hour precipitation'}
const pretty=(s:string)=>labels[s]??s
function Select({label,value,values,onChange,id}:{label:string;value:string;values:string[];onChange:(v:string)=>void;id:string}){return <label>{label}<select id={id} value={value} onChange={e=>onChange(e.target.value)}>{values.map(v=><option key={v} value={v}>{pretty(v)}</option>)}</select></label>}
const choice=(v:string,items:string[])=>items.includes(v)?v:items[0]??''
const ci=(v:CI|undefined)=>v?.low==null?'Insufficient days / blocks':fmt(v.low)+' to '+fmt(v.high)
export default function VerificationScience({refresh}:{refresh:number}){
 const [data,setData]=useState<Data|null>(null),[error,setError]=useState(''),[mode,setMode]=useState('deterministic')
 const [dataset,setDataset]=useState('Native exact NBM pair'),[element,setElement]=useState('tmp'),[station,setStation]=useState('ALL'),[lead,setLead]=useState('24h'),[regime,setRegime]=useState('all'),[product,setProduct]=useState(''),[event,setEvent]=useState('')
 useEffect(()=>{let live=true;fetch(import.meta.env.BASE_URL+'data/science.json?refresh='+refresh,{cache:'no-store'}).then(r=>{if(!r.ok)throw Error('HTTP '+r.status);return r.json()}).then(d=>{if(live){setData(d);setError('')}}).catch(e=>{if(live)setError(String(e))});return()=>{live=false}},[refresh])
 const modes=[['deterministic','Paired error & regimes'],['quantile','Quantile calibration'],['ensemble','Ensemble verification'],['reliability','Event reliability']]
 const dd=data?.deterministic??[],qq=data?.quantile??[],ee=data?.ensemble??[],rr=data?.reliability??[]
 const datasets=unique((mode==='deterministic'?dd:mode==='quantile'?qq:[]).map(x=>x.dataset))
 const ds=choice(dataset,datasets)
 const rows=mode==='deterministic'?dd.filter(x=>x.dataset===ds):mode==='quantile'?qq.filter(x=>x.dataset===ds):mode==='ensemble'?ee:rr
 const elements=unique(rows.map(x=>x.element)),el=choice(element,elements),elementRows=rows.filter(x=>x.element===el)
 const leads=unique(elementRows.map(x=>x.lead)),l=choice(lead,leads)
 const leadRows=elementRows.filter(x=>x.lead===l)
 const stations=unique(leadRows.map(x=>x.station)),s=choice(station,stations),stationRows=leadRows.filter(x=>x.station===s)
 const regimes=unique((stationRows as Det[]).map(x=>x.regime).filter(Boolean)),rg=choice(regime,regimes)
 const selectedDet=mode==='deterministic'?(stationRows as Det[]).filter(x=>x.regime===rg):[]
 const selectedQ=mode==='quantile'?(stationRows as Q[])[0]:undefined
 const prods=unique((stationRows as (Ens|Rel)[]).map(x=>x.product).filter(Boolean)),prod=choice(product,prods)
 const selectedEns=mode==='ensemble'?(stationRows as Ens[]).find(x=>x.product===prod):undefined
 const events=unique((stationRows as Rel[]).filter(x=>x.product===prod).map(x=>x.event).filter(Boolean)),ev=choice(event,events)
 const selectedRel=mode==='reliability'?(stationRows as Rel[]).find(x=>x.product===prod&&x.event===ev):undefined
 const unit=data?.units[el]??''
 const qChart=selectedQ?.quantiles.map(q=>({p:q.p,ideal:q.p,strict:q.below,inclusive:q.atOrBelow}))??[]
 const rChart=selectedRel?.reliability.map(q=>({p:q.forecastProbability,observed:q.observedFrequency,ideal:q.forecastProbability,n:q.n}))??[]
 return <div className="fx-page">
  <div className="intro"><div className="eyebrow">VERIFICATION SCIENCE · ORIGINAL VINTAGES</div><h1>Beyond <span>average error</span></h1><p>Matched observations, uncertainty, probability calibration and observed-condition performance. Samples and cohorts remain explicit.</p></div>
  {error&&<div role="alert" className="alert warning">Science data unavailable: {error}</div>}{!data&&!error&&<p className="fx-empty">Loading verification science…</p>}
  {data&&<>
   <section className="surface fx-panel"><div className="fx-top"><div><h2>Research sample coverage</h2><p className="fx-muted">Generated {data.generatedAt} UTC · independent observed windows may be fewer than forecast cases.</p></div></div>
    <div className="fx-current">{Object.entries(data.coverage).map(([k,v])=><div className="fx-metric" key={k}><span>{k.replace(/([A-Z])/g,' $1')}</span><strong>{v.toLocaleString()}</strong></div>)}</div>
   </section>
   <div className="fx-tabs" role="group" aria-label="Science tools">{modes.map(([id,label])=><button key={id} type="button" aria-pressed={mode===id} className={mode===id?'active':''} onClick={()=>setMode(id)}>{label}</button>)}</div>
   <section className="surface fx-panel"><h2>{modes.find(m=>m[0]===mode)?.[1]}</h2>
    <div className="fx-controls">
    {!!datasets.length&&<Select label="Dataset" id="science-dataset" value={ds} values={datasets} onChange={setDataset}/>}
    <Select label="Weather element" id="science-element" value={el} values={elements} onChange={setElement}/>
    <Select label="Lead" id="science-lead" value={l} values={leads} onChange={setLead}/>
    <Select label="Station" id="science-station" value={s} values={stations} onChange={setStation}/>
    {mode==='deterministic'&&<Select label="Observed condition" id="science-regime" value={rg} values={regimes} onChange={setRegime}/>}
    {(mode==='ensemble'||mode==='reliability')&&<Select label="Product" id="science-product" value={prod} values={prods} onChange={setProduct}/>}
    {mode==='reliability'&&<Select label="Event" id="science-event" value={ev} values={events} onChange={setEvent}/>}
    </div>
    {mode==='deterministic'&&<><p className="fx-muted">MAE difference is model minus its paired baseline; negative favors the model. Do not rank different pair cohorts. Intervals use three-day UTC blocks, not independently resampled stations. Sparse samples are exploratory.</p>
     {!selectedDet.length?<p className="fx-empty">No cases for this selection.</p>:<div className="fx-scroll"><table className="fx-table"><thead><tr><th>Product / cohort</th><th>Cases / windows</th><th>MAE ({unit})</th><th>Bias</th><th>RMSE</th><th>90th abs. error</th><th>Baseline / MAE</th><th>MAE difference</th><th>95% paired interval</th><th>Days / blocks</th></tr></thead><tbody>{selectedDet.map((d,i)=><tr key={d.product+'-'+d.cohort+'-'+i}><td>{d.product}<br/><small>{d.cohort}</small></td><td>{d.n} / {d.windows}</td><td>{fmt(d.mae)}</td><td>{fmt(d.bias)}</td><td>{fmt(d.rmse)}</td><td>{fmt(d.p90AbsError)}</td><td>{d.baselineProduct??'—'} / {fmt(d.baselineMAE)}</td><td>{fmt(d.maeDifference)}</td><td>{d.deltaCI?ci(d.deltaCI):'No paired baseline'}</td><td>{d.maeCI.days} / {d.maeCI.blocks}</td></tr>)}</tbody></table></div>}
     <h3>Threshold verification</h3><div className="fx-scroll"><table className="fx-table"><thead><tr><th>Product / event</th><th>Hits</th><th>Misses</th><th>False alarms</th><th>Correct negatives</th><th>POD</th><th>FAR</th><th>CSI</th></tr></thead><tbody>{selectedDet.flatMap((d,i)=>d.events.map(e=><tr key={i+'-'+e.event}><td>{d.product} · {e.event}</td><td>{e.hits}</td><td>{e.misses}</td><td>{e.falseAlarms}</td><td>{e.correctNegatives}</td><td>{pct(e.pod)}</td><td>{pct(e.far)}</td><td>{pct(e.csi)}</td></tr>))}</tbody></table></div>
    </>}
    {mode==='quantile'&&(selectedQ?<><p>{selectedQ.n} forecast cases / {selectedQ.windows} distinct windows · WIS {fmt(selectedQ.wis)} {unit} · median MAE {fmt(selectedQ.medianMAE)} {unit}</p><p>Central 50% interval coverage: {pct(selectedQ.coverage50)} (width {fmt(selectedQ.width50)} {unit}); central 80%: {pct(selectedQ.coverage80)} (width {fmt(selectedQ.width80)} {unit}).</p><div className="fx-chart"><ResponsiveContainer width="100%" height={320}><LineChart data={qChart}><CartesianGrid strokeDasharray="3 4"/><XAxis dataKey="p" type="number" domain={[0,1]} tickFormatter={x=>pct(x)}/><YAxis domain={[0,1]} tickFormatter={x=>pct(x)}/><Tooltip formatter={(v)=>pct(Number(v))}/><Legend/><Line name="Ideal" dataKey="ideal" stroke="#738696" strokeDasharray="4 4" isAnimationActive={false}/><Line name="Observed strictly below" dataKey="strict" stroke="#167f83" isAnimationActive={false}/><Line name="Observed at or below" dataKey="inclusive" stroke="#b36b4b" isAnimationActive={false}/></LineChart></ResponsiveContainer></div><p className="fx-muted">Ties produce a strict/inclusive range. No probabilities outside the available quantiles are invented.</p></>:<p className="fx-empty">No complete monotone quantile cases yet.</p>)}
    {mode==='ensemble'&&(selectedEns?<><p>{selectedEns.n} cases / {selectedEns.windows} distinct windows · {selectedEns.memberCount} perturbed members</p><p>CRPS {fmt(selectedEns.crps)} {unit} · ensemble mean RMSE {fmt(selectedEns.ensembleMeanRMSE)} {unit} · RMS spread {fmt(selectedEns.rmsSpread)} {unit}</p><div className="fx-chart"><ResponsiveContainer width="100%" height={310}><BarChart data={selectedEns.rankHistogram.map((n,rank)=>({rank,n}))}><CartesianGrid strokeDasharray="3 4"/><XAxis dataKey="rank"/><YAxis/><Tooltip/><ReferenceLine y={selectedEns.n/51} stroke="#738696" strokeDasharray="4 4"/><Bar dataKey="n" name="Rank count" fill="#167f83" isAnimationActive={false}/></BarChart></ResponsiveContainer></div><p className="fx-muted">Rank ties distribute mass uniformly across tied ranks. Rank counts are not independent across time or stations; small samples are not reliable calibration evidence.</p></>:<p className="fx-empty">No complete 50-member verifying cases yet.</p>)}
    {mode==='reliability'&&(selectedRel?<><p>{selectedRel.n} cases · {selectedRel.events} observed events · Brier score {fmt(selectedRel.brier,3)} · sample-climatology Brier skill {fmt(selectedRel.descriptiveBSS,3)}</p><div className="fx-chart"><ResponsiveContainer width="100%" height={310}><LineChart data={rChart}><CartesianGrid strokeDasharray="3 4"/><XAxis dataKey="p" type="number" domain={[0,1]} tickFormatter={x=>pct(x)}/><YAxis domain={[0,1]} tickFormatter={x=>pct(x)}/><Tooltip/><Legend/><Line name="Ideal" dataKey="ideal" stroke="#738696" strokeDasharray="4 4" isAnimationActive={false}/><Line name="Observed event frequency" dataKey="observed" stroke="#167f83" isAnimationActive={false}/></LineChart></ResponsiveContainer></div><div className="fx-scroll"><table className="fx-table"><thead><tr><th>Forecast probability</th><th>Observed frequency</th><th>Cases</th></tr></thead><tbody>{selectedRel.reliability.map(b=><tr key={b.bin}><td>{pct(b.forecastProbability)}</td><td>{pct(b.observedFrequency)}</td><td>{b.n}</td></tr>)}</tbody></table></div><p className="fx-muted">Brier skill against this sample's event frequency is descriptive, not independent out-of-sample skill. Empty probability bins stay empty.</p></>:<p className="fx-empty">No complete event-probability cases yet.</p>)}
   </section>
   <section className="surface fx-panel"><h2>Extended element source coverage</h2><p className="fx-muted">{data.extendedHealth.forecastRows} actual forecast rows · {data.extendedHealth.observationRows} actual observation rows. Missing products do not imply zero error.</p><div className="fx-scroll"><table className="fx-table"><thead><tr><th>Source / element</th><th>Rows</th></tr></thead><tbody>{Object.entries(data.extendedHealth.sourceCounts).map(([k,v])=><tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table></div>{!!data.extendedHealth.warnings.length&&<details><summary>{data.extendedHealth.warnings.length} source warnings</summary><ul>{data.extendedHealth.warnings.map((w,i)=><li key={i}>{w}</li>)}</ul></details>}</section>
   <section className="surface fx-panel"><h2>Scientific limitations</h2>{data.methodNotes.map(x=><p key={x} className="fx-muted">{x}</p>)}<p className="fx-muted">Ceiling and visibility are capped at 5000 ft and 10 mi, respectively. Six-hour precipitation and 18-hour Tmin use near-synoptic METAR remarks, not CLI daily extremes. Period-maximum gust verification requires a suitable observation series.</p></section>
  </>}
 </div>
}
