import test from 'node:test'
import assert from 'node:assert/strict'
import {departures,threshold,selectVintage,nearestStation,chartRows} from '../src/forecastLogic.ts'
const init='2026-12-24T12:00:00Z', older='2026-12-24T06:00:00Z', valid='2026-12-25T00:00:00Z'
const row=(product,cycle=init,v=70)=>({product,init:cycle,valid,lead:cycle===init?12:18,values:{tmp:v},receivedAt:null})
test('same valid time and initialization required, no interpolation',()=>{
 const a=row('HRRR'), b=row('NBM_CORE',older,65)
 assert.equal(departures([a],[b],'tmp',true).length,0)
 assert.equal(departures([a],[b],'tmp',false)[0].values.tmp,5)
 assert.equal(departures([a],[{...b,valid:'2026-12-25T01:00:00Z'}],'tmp',false).length,0)
 assert.deepEqual(selectVintage([a,row('HRRR',older)],'HRRR',init),[a])
})
test('period maxima need matching support',()=>{
 const a={...row('IFS'),values:{gstmax:35},gustPeriodStart:'2026-12-24T18:00:00Z',gustPeriodEnd:valid}
 const b={...a,product:'NBM_CORE',gustPeriodStart:'2026-12-24T21:00:00Z',values:{gstmax:30}}
 assert.equal(departures([a],[b],'gstmax',true).length,0)
})
test('threshold counts zero and missing correctly',()=>{
 const a=row('HRRR',init,32)
 const b={...a,valid:'2026-12-25T06:00:00Z',values:{tmp:35}}
 const missing={...a,valid:'2026-12-25T12:00:00Z',values:{}}
 const q=threshold([a,b,missing],'tmp',32,'le',Date.parse(init),Date.parse('2026-12-26T00:00:00Z'))
 assert.equal(q.n,2);assert.equal(q.hits,1);assert.equal(q.first,valid)
 assert.equal(threshold([missing],'tmp',32,'le',0,Infinity).n,0)
})
test('location tool never invents an arbitrary station',()=>{
 const stations=[{id:'KBTR',lat:30.533,lon:-91.15},{id:'KHDC',lat:30.521,lon:-90.418}]
 assert.equal(nearestStation(stations,30.52,-90.42).station.id,'KHDC')
 assert.equal(nearestStation(stations,91,0),null)
})
test('meteogram only emits sampled values and observation times',()=>{
 const rows=chartRows([{id:'HRRR',label:'HRRR',color:'blue',rows:[row('HRRR')]}],[{valid:init,values:{tmp:65}}],'tmp',0,Infinity)
 assert.deepEqual(rows,[{time:Date.parse(init),observed:65},{time:Date.parse(valid),HRRR:70}])
})
