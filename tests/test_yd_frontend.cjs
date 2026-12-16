const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), {JSDOM}=require('jsdom');
const source=file=>fs.readFileSync(path.join(__dirname,'..','frontend',file),'utf8');

function schema() {
  const fields=(...keys)=>keys.map(key=>({key,label:key,unit:''}));
  return {groups:{aa:fields('频率'),bb:fields('外径'),bb_extended:fields('外径','扩展项'),
    cc:fields('跨距'),dd:fields('额定功率','极数','相电压')}};
}
const design={id:'model-a',package_id:'a'.repeat(64),name:'合成双速',parameters:{name:'合成双速',aa:[50],bb:[265],
  windings:[{cc:[4],speeds:[{dd:[5,4,220]},{dd:[2,8,220]}]}]}};
const date='2026-01-01T00:00:00Z';

async function workbench(t,{hash='',engine=true,firstCalculationError=null,scan=false}={}) {
  const dom=new JSDOM(source('yd.html'),{runScripts:'outside-only',url:'https://dcsj.invalid/yd'+hash});
  t.after(()=>dom.window.close());
  const w=dom.window,d=w.document,calls=[],records=[];
  w.DCSJAuth={ready:Promise.resolve({username:'张工'})};w.confirm=()=>true;
  w.fetch=async(raw,options={})=>{
    const url=new URL(raw,w.location.origin),route=url.pathname.replace('/api/v1/yd','');
    const body=options.body?JSON.parse(options.body):undefined;
    calls.push({route,body,q:url.searchParams.get('q')});
    let data;
    switch(route) {
      case '/status':data={available:engine,engine:'yd-python',engine_available:engine,message:engine?'':'YD 常数表 CONST 校验失败'};break;
      case '/schema':data=schema();break;
      case '/example':case '/models/model-a':data=design;break;
      case '/models':data={total:1,items:[{id:design.id,name:design.name,speeds:[{poles:8,power_kw:2},{poles:4,power_kw:5}]}]};break;
      case '/calculate':
        if (firstCalculationError) {
          const detail=firstCalculationError; firstCalculationError=null;
          return {ok:false,status:422,json:async()=>({detail})};
        }
        data={id:'run-a',name:body.parameters.name,parameters:body.parameters,author:'张工',created_at:date,result:{engine:'yd-python',package_id:'b'.repeat(64),source:{id:body.base_model_id,package_id:body.base_package_id},
          speeds:[{label:'低速',phase_voltage_v:220,metrics:{efficiency:.86},targets:{efficiency:.88},
            details:{bar_current_density_a_mm2:3.2,rotor_current_density_a_mm2:2.4}},
                  {label:'高速',phase_voltage_v:220,metrics:{efficiency:.91},targets:{efficiency:.90}}]}};
        if (scan) data.result.variants=[
          {length_mm:80,conductors_per_slot:32,speeds:data.result.speeds},
          {length_mm:85,conductors_per_slot:34,speeds:[{label:'低速',metrics:{efficiency:.87}},{label:'高速',metrics:{efficiency:.92}}]},
        ];
        records.push(data);break;
      case '/calculations':data={total:records.length,items:records};break;
      case '/calculations/run-a':data=records[0];break;
      default:throw new Error('Unexpected path '+route);
    }
    return {ok:true,json:async()=>JSON.parse(JSON.stringify(data))};
  };
  w.eval(source('yd.js'));
  const settle=async()=>{for(let i=0;i<4;i++)await new Promise(r=>setImmediate(r));};
  await settle();
  return {w,d,calls,settle,by:id=>d.getElementById(id)};
}

test('YD groups preserve winding order, compare both speeds, and reopen a signed calculation',async t=>{
  const {w,d,by,calls,settle}=await workbench(t);
  by('yd-example').click();await settle();
  const groups=[...by('yd-groups').querySelectorAll('button')];
  assert.deepEqual(groups.map(b=>b.textContent),['公共参数 AA','铁心与槽型 BB','绕组 1 CC','高速 4 极 DD','低速 8 极 DD']);
  groups[4].click();
  const poles=by('yd-fields').querySelector('[aria-label=极数]');
  poles.value='6';poles.dispatchEvent(new w.Event('input',{bubbles:true}));
  assert.match(groups[4].textContent,/低速 6 极/);
  by('yd-param-search').value='相电压';by('yd-param-search').dispatchEvent(new w.Event('input'));
  assert.equal(by('yd-fields').querySelectorAll('input').length,2);
  by('yd-calculate').click();await settle();
  const post=calls.find(c=>c.route==='/calculate');
  assert.equal(post.body.base_model_id,design.id);
  assert.equal(post.body.base_package_id,design.package_id);
  assert.deepEqual(post.body.parameters.windings[0].speeds.map(s=>s.dd[1]),[4,6]);
  assert.match(by('yd-result').textContent,/低速高速/);
  assert.match(by('yd-result-info').textContent,/YD 原生 Python 核心/);
  assert.match(by('yd-result').textContent,/导条电流密度 [^0-9]+3\.2/);
  assert.match(by('yd-result').textContent,/端环电流密度 [^0-9]+2\.4/);
  assert.equal(by('yd-result').querySelector('td.yd-fail').textContent,'86≥ 88');
  assert.equal(by('yd-report').getAttribute('href'),'/yd/reports/run-a');
  by('yd-name').value='新名称';by('yd-name').dispatchEvent(new w.Event('input'));
  assert.match(by('yd-result-info').textContent,/上次计算/);
  w.location.hash='history';await settle();
  await new Promise(r=>w.setTimeout(r,10));
  assert.equal(by('yd-workbench').hidden,true);
  by('yd-records').querySelector('button').click();await settle();
  assert.equal(by('yd-name').value,design.name);
  assert.equal(by('yd-workbench').hidden,false);
  assert.match(d.querySelector('#yd-result-info').textContent,/张工/);
  by('yd-calculate').click();await settle();
  assert.equal(calls.filter(c=>c.route==='/calculate').at(-1).body.base_package_id,design.package_id);
});

test('YD catalog supports search and parameter browsing when the calculation engine is unavailable',async t=>{
  const {w,by,calls,settle}=await workbench(t,{hash:'#catalog',engine:false});
  assert.match(by('yd-records').textContent,/8 极 \/ 2 kW/);
  by('yd-query').value='合成';by('yd-list-search').dispatchEvent(new w.Event('submit',{cancelable:true}));await settle();
  assert.equal(calls.at(-1).q,'合成');
  by('yd-records').querySelector('button').click();await settle();
  assert.equal(by('yd-form').hidden,false);
  assert.equal(by('yd-calculate').disabled,true);
  assert.equal(by('yd-export').disabled,false);
  assert.match(by('yd-resource').textContent,/CONST/);
});

test('a solver failure retains edits and allows another calculation with corrected inputs',async t=>{
  const detail='原计算未完成全部工况，请检查绕组切换、槽型和输入参数';
  const {w,by,calls,settle}=await workbench(t,{firstCalculationError:detail});
  by('yd-example').click();await settle();
  const field=by('yd-fields').querySelector('input');
  field.value='58';field.dispatchEvent(new w.Event('input',{bubbles:true}));
  by('yd-calculate').click();await settle();
  assert.equal(by('yd-status').dataset.error,'true');
  assert.match(by('yd-status').textContent,/未完成全部工况/);
  assert.equal(by('yd-report').hidden,true);
  assert.equal(by('yd-editor').disabled,false);
  assert.equal(by('yd-calculate').disabled,false);
  assert.equal(field.value,'58');
  field.value='60';field.dispatchEvent(new w.Event('input',{bubbles:true}));
  by('yd-calculate').click();await settle();
  assert.equal(by('yd-status').dataset.error,'false');
  assert.equal(by('yd-report').hidden,false);
  const posts=calls.filter(c=>c.route==='/calculate');
  assert.deepEqual(posts.map(c=>c.body.parameters.aa[0]),[58,60]);
  assert.equal(posts[1].body.base_model_id,design.id);
});

test('scanned geometries switch both performance columns together on the workbench and in history', async t=>{
  const {w,by,calls,settle}=await workbench(t,{scan:true});
  by('yd-example').click();await settle();by('yd-calculate').click();await settle();
  const selectSecond=()=>{
    const select=by('yd-result').querySelector('select');
    assert.equal(select.options[1].text,'铁心长 85 mm · 每槽导体数 34');
    select.value='1'; select.dispatchEvent(new w.Event('change'));
    assert.deepEqual([...by('yd-result').querySelectorAll('td')].map(cell=>cell.textContent),['87','92']);
  };
  selectSecond();
  w.location.hash='history';await new Promise(r=>w.setTimeout(r,10));await settle();
  by('yd-records').querySelector('button').click();await settle();selectSecond();
  assert.equal(calls.filter(x=>x.route==='/calculate').length,1);
});
