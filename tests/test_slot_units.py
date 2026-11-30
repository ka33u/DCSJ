"""Synthetic cross-module identities; no private motor data or native kernels."""
import copy

import pytest

from dcsj import slots,slot_identity as ids,slot_units as units,library


def tx_input(code=3):
    return {'D1':20.,'D3':12.,'G':.05,'D4':3.,'Q1':36,'Q2':30,
            'b01':.2,'Hs0':.1,'DXJJ':30,'bs1':.4,'bs2':.6,'hs12':1.4,
            'M2':code,'b02':.1,'hr0':.07,'ZXJJ':30,'br1':.6,'br2':.4,
            'br3':.65 if code==3 else 0,'br4':.3 if code==3 else 0,
            'hr12':1.,'hr3':.8 if code==3 else 0,'D6':.85,'SR':.12}


def main_input(code=4):
    return {'D1':200.,'Di1':120.,'g':.5,'Di2':30.,'Q1':36,'Q2':30,
            'b01':2.,'hs0':1.,'zs1':30,'bs1':4.,'bs2':6.,'hs12':14.,
            'zc':code,'bc02':1.,'hr0':.7,'zs2':30,'br1':6.,'br2':4. if code==4 else 4.2,
            'br3':6.5 if code==4 else 0,'br4':3. if code==4 else 0,
            'hr12':10.,'hr3':8. if code==4 else 0,'hr4':0}


def save(p,module,side='rotor',name='Shared',drawing='SYN-1'):
    doc=slots.capture(p,side,module);doc['drawing']=drawing
    return ids.save_profile(name,doc)


@pytest.fixture(autouse=True)
def no_private_resources(monkeypatch):
    monkeypatch.setattr(slots,'resource_entries',lambda:[])


@pytest.mark.parametrize('side',['stator','rotor'])
@pytest.mark.parametrize('source',['main','tx'])
def test_equivalent_profiles_recognize_both_directions_and_preserve_documents(client,side,source):
    p,q=(main_input(),tx_input()) if source=='main' else (tx_input(),main_input())
    target='tx' if source=='main' else 'main';before=copy.deepcopy((p,q))
    entry=save(p,source,side);document=copy.deepcopy(entry['document'])
    result=ids.recognize(q,target)['entries'][side=='rotor']
    assert result['status']=='recognized' and result['drawing']=='SYN-1'
    assert result['recognition']['cross_module'] and result['recognition']['matched_modules']==[source]
    assert ids.signature(slots.capture(p,side,source))==ids.signature(slots.capture(q,side,target))
    assert slots.get(entry['reference'])['document']==document
    assert (p,q)==before
    assert ids.profiles(module=target)['items'][0]['id']==entry['id']


@pytest.mark.parametrize('tx_code,main_code',[(1,1),(2,2),(3,4)])
def test_rotor_codes_map_by_physical_family_not_equal_numeric_codes(client,tx_code,main_code):
    p=tx_input(tx_code);save(main_input(main_code),'main')
    result=ids.recognize(p,'tx')['entries'][1]
    assert result['status']=='recognized'
    if tx_code in (1,2):
        assert result['recognition']['derived']['br2']=={'input_mm':4.,'effective_mm':4.2}
        assert result['recognition']['derived']['bottom_radius_mm']==(2.1 if tx_code==2 else 0)
    wrong={**p,'M2':4}
    assert ids.recognize(wrong,'tx')['entries'][1]['status']=='unrecognized'


def test_tx_round_radius_and_floor_width_must_both_agree(client):
    p={**tx_input(2),'D3':9.,'Q2':20,'hr12':1.4,'br1':.7,'br2':.3}
    profile,_=units.shared_profile(slots.capture(p,'rotor','tx'))
    assert profile['values']['bottom_width_mm']==3.1
    assert profile['values']['bottom_radius_mm']==1.57
    q={**main_input(2),'Di1':90.,'Q2':20,'br1':7.,'hr12':14.,'br2':3.1}
    save(q,'main')
    assert ids.recognize(p,'tx')['entries'][1]['status']=='unrecognized'
    save(p,'tx',name='Native rounding')
    assert ids.recognize(p,'tx')['entries'][1]['name']=='Native rounding'


def test_gap_and_hr0_link_in_mm_across_programs_and_original_area_units(client):
    save(main_input(),'main');p={**tx_input(),'G':.08,'hr0':.04}
    result=ids.snapshot(p,'tx',details={'stator_slot_area_mm2':37.25})
    assert result['entries'][1]['status']=='recognized'
    link=next(c for c in result['geometry_check']['checks'] if c['key']=='matched_hr0_link')
    assert link['passed'] and link['expected_hr0_mm']==pytest.approx(.4)
    assert result['geometry_check']['hr0_reference_available']
    assert result['entries'][0]['area']['value_mm2']==37.25  # Already mm², never multiply again.
    assert ids.recognize({**p,'hr0':.07},'tx')['entries'][1]['status']=='unrecognized'
    assert ids.recognize({**p,'D4':3.1},'tx')['entries'][1]['status']=='unrecognized'


def test_unit_tolerances_are_identical_and_topology_counts_are_exact(client):
    save(main_input(),'main','stator')
    assert ids.recognize({**tx_input(),'bs1':.4009,'DXJJ':30.09},'tx')['entries'][0]['status']=='recognized'
    for key,value in [('bs1',.4011),('DXJJ',30.11),('Q1',37),('D1',20.002),('D3',12.002)]:
        assert ids.recognize({**tx_input(),key:value},'tx')['entries'][0]['status']=='unrecognized',key
    doc=ids.from_parameters(tx_input(),'rotor','tx')
    converted=units.dimensions_mm(doc)
    assert converted['hr12']==10 and converted['M2']==3 and converted['ZXJJ']==30
    assert 'D6' not in converted and 'SR' not in converted


@pytest.mark.parametrize('change',[{'zc':3},{'zs2':-30},{'zs2':0},{'hr4':1}])
def test_unverified_rotor_shapes_remain_native_and_never_guess_a_cross_match(client,change):
    p={**main_input(),**change};save(p,'main')
    result=ids.recognize(p,'main')['entries'][1]
    assert result['status']=='recognized' and result['recognition']['scope']=='native'
    assert result['recognition']['reason']
    assert ids.recognize(tx_input(),'tx')['entries'][1]['status']=='unrecognized'


def test_flat_stator_and_incomplete_profiles_do_not_acquire_cross_names(client):
    save({**main_input(),'bs2':-6},'main','stator')
    assert ids.recognize(tx_input(),'tx')['entries'][0]['status']=='unrecognized'
    p=tx_input();p.pop('bs1')
    assert ids.recognize(p,'tx')['entries'][0]['recognition']['scope']=='incomplete'


def test_ambiguous_names_archived_entries_and_personal_ownership_stay_separate(client):
    one=save(main_input(),'main','stator',name='Drawing A',drawing='A')
    two=save(tx_input(),'tx','stator',name='Drawing B',drawing='B')
    assert ids.profiles()['total']==2
    result=ids.recognize(tx_input(),'tx')['entries'][0]
    assert result['status']=='ambiguous' and {p['drawing'] for p in result['identities']}=={'A','B'}
    library.archive('slots',two['id'],1,True)
    assert ids.recognize(tx_input(),'tx')['entries'][0]['drawing']=='A'
    assert slots.get(one['reference'])['document']['module']=='main'


def test_equivalent_resources_deduplicate_but_keep_paired_names_and_raw_values(client,monkeypatch):
    a={'id':'one','name':'Main','reference':'resource:one','origin':'resource','document':slots.capture(main_input(),'stator')}
    b={'id':'two','name':'TX','reference':'resource:two','origin':'resource','document':slots.capture(tx_input(),'stator','tx')}
    a['document']['drawing']='A';b['document']['drawing']='B';before=copy.deepcopy([a,b])
    monkeypatch.setattr(slots,'resource_entries',lambda:[a,b])
    result=ids.profiles()
    assert result['total']==1 and len(ids.identities(result['items'][0]))==2
    assert [a,b]==before


def test_main_result_cross_identity_is_frozen_and_does_not_mutate_calculation(client,monkeypatch,parameters,snapshot):
    import dcsj.api as api
    saved=save(tx_input(),'tx','stator',name='Before')
    p={**parameters,**main_input()};snapshot={**snapshot,'inputs':p}
    monkeypatch.setattr(api,'compute',lambda _:copy.deepcopy(snapshot))
    r=client.post('/api/v1/calculate',json={'parameters':p,'persist':True})
    assert r.status_code==200,r.text
    result=r.json();assert result['slots']['entries'][0]['name']=='Before'
    assert result['inputs']==p and result['values']==snapshot['values']
    ids.save_profile('After',saved['document'],saved['id'],1)
    assert client.get('/api/v1/calculations/'+result['calculation_id']).json()['slots']==result['slots']
