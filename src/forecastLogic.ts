export type Element='tmp'|'dpt'|'wsp'|'gst'|'gstmax'
export type Values=Partial<Record<Element,number>>
export type Forecast={product:string;init:string;valid:string;lead:number;values:Values;receivedAt:string|null;sourceRef?:string|null;gridDistanceKm?:number;memberCount?:number;spread?:Values;gustPeriodStart?:string;gustPeriodEnd?:string}
export type Observation={valid:string;values:Values}
export type Station={id:string;name:string;lat:number;lon:number;forecastCount:number;observationCount:number;lastObservation:string|null}
export type Product={id:string;label:string;family:string;kind:string;source:string}
export type Index={schemaVersion:number;generatedAt:string;cycleDays:number;observationHours:number;horizonHours:number;stations:Station[];products:Product[]}
export type StationData={schemaVersion:number;station:string;generatedAt:string;forecasts:Forecast[];observations:Observation[];latestCycles:Record<string,string>}
export type Series={id:string;label:string;rows:Forecast[];color:string;dash?:string}
export const ELEMENTS:Record<Element,{label:string;unit:string;threshold:number}>={tmp:{label:'Temperature',unit:'°F',threshold:32},dpt:{label:'Dew point',unit:'°F',threshold:60},wsp:{label:'Sustained wind',unit:'kt',threshold:20},gst:{label:'Instantaneous gust',unit:'kt',threshold:35},gstmax:{label:'Period maximum gust',unit:'kt',threshold:35}}
export const finite=(x:unknown):x is number=>typeof x==='number'&&Number.isFinite(x)
export const cycles=(rows:Forecast[],id?:string)=>[...new Set(rows.filter(r=>!id||r.product===id).map(r=>r.init))].sort().reverse()
export const selectVintage=(rows:Forecast[],product:string,cycle:string|undefined)=>rows.filter(r=>r.product===product&&r.init===cycle).sort((a,b)=>a.valid.localeCompare(b.valid))
export function points(rows:Forecast[],element:Element,start:number,end:number){return rows.filter(r=>finite(r.values[element])&&Date.parse(r.valid)>=start&&Date.parse(r.valid)<=end)}
export function departures(rows:Forecast[],baseline:Forecast[],element:Element,matchCycle:boolean){
 // Period maxima are comparable only for identical temporal support.
 const key=(r:Forecast)=>[r.valid,matchCycle?r.init:'',element==='gstmax'?r.gustPeriodStart:'',element==='gstmax'?r.gustPeriodEnd:''].join('|')
 const by=new Map(baseline.filter(r=>finite(r.values[element])&&(element!=='gstmax'||!!r.gustPeriodStart)).map(r=>[key(r),r]))
 return rows.flatMap(r=>{const b=by.get(key(r)),v=r.values[element],bv=b?.values[element];return b&&finite(v)&&finite(bv)?[{...r,values:{[element]:v-bv},baseline:b,original:v,baselineValue:bv}]:[]})
}
export function threshold(rows:Forecast[],element:Element,limit:number,op:'ge'|'le',start:number,end:number){
 const sample=points(rows,element,start,end)
 const hit=sample.filter(r=>op==='ge'?r.values[element]!>=limit:r.values[element]!<=limit)
 return {n:sample.length,hits:hit.length,first:hit[0]?.valid,last:hit[hit.length-1]?.valid,min:sample.length?Math.min(...sample.map(r=>r.values[element]!)):null,max:sample.length?Math.max(...sample.map(r=>r.values[element]!)):null}
}
export function nearestStation(stations:Station[],lat:number,lon:number){
 if(!finite(lat)||!finite(lon)||Math.abs(lat)>90||Math.abs(lon)>180)return null
 const rad=Math.PI/180
 return stations.map(s=>{const a=Math.sin((s.lat-lat)*rad/2)**2+Math.cos(lat*rad)*Math.cos(s.lat*rad)*Math.sin((s.lon-lon)*rad/2)**2;return {station:s,km:6371*2*Math.asin(Math.sqrt(Math.min(1,a)))}}).sort((a,b)=>a.km-b.km)[0]??null
}
export function chartRows(series:Series[],obs:Observation[],element:Element,start:number,end:number){
 const data=new Map<number,Record<string,number>>()
 const put=(valid:string,id:string,value:unknown)=>{const t=Date.parse(valid);if(!finite(value)||!finite(t)||t<start||t>end)return;const p=data.get(t)??{time:t};p[id]=value;data.set(t,p)}
 for(const s of series)for(const r of s.rows)put(r.valid,s.id,r.values[element])
 for(const r of obs)put(r.valid,'observed',r.values[element])
 return [...data.values()].sort((a,b)=>a.time-b.time)
}
