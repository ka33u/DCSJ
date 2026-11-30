"""Physical slot identities in mm; native documents remain unchanged.

Only verified equivalent contours share a family. Other variants retain their
native-module identity instead of inferring equivalence from numeric type codes.
"""
import math

LENGTH_TOLERANCE_MM = .01
ANGLE_TOLERANCE_DEG = .1
TX_PI = 3.1415926


def dimensions_mm(doc):
    """Convert lengths only. Geometry already uses mm, angles use degrees."""
    from .tx_parameters import CM
    return {k:float(v)*(10 if doc['module']=='tx' and k in CM else 1)
            for k,v in doc['parameters'].items() if isinstance(v,(int,float)) and math.isfinite(v)}


def native_vector(doc):
    from .slot_identity import required
    p=dimensions_mm(doc);g=doc['geometry'];side=doc['side']
    values={k:p[k] for k in required(doc)}
    values.update({k:float(g[k]) for k in
                   (['stator_outer_mm','bore_mm'] if side=='stator' else ['rotor_inner_mm'])})
    if side=='rotor':values['neck_diameter_mm']=g['rotor_outer_mm']-2*values.pop('hr0')
    return values


def shared_profile(doc):
    """Return a verified physical contour, or a reason to keep native matching.

    TX M2=1/2 derives br2 from tooth pitch even when br2 was entered. Its bottom
    radius is independently truncated for M2=2. Both dimensions must match;
    merely mapping M2=2 to zc=2 can therefore assign a wrong drawing.
    """
    p=dimensions_mm(doc);g=doc['geometry'];module=doc['module'];side=doc['side']
    if side=='stator':
        b,h,a,w1,w2,depth=(p[k] for k in
            (('b01','Hs0','DXJJ','bs1','bs2','hs12') if module=='tx' else
             ('b01','hs0','zs1','bs1','bs2','hs12')))
        if not (b>0 and h>=0 and w1>=b and w2>0 and depth>0 and 0<a<90):
            return None,'定子特殊槽口、槽底或槽角仅在原参数格式内识别'
        shoulder=(w1-b)*math.tan(math.radians(a))/2
        if shoulder>depth:return None,'定子槽肩高度超过槽身高度'
        return {'family':'stator-round-bottom','values':{
            'slots':p['Q1'],'stator_outer_mm':g['stator_outer_mm'],'bore_mm':g['bore_mm'],
            'opening_mm':b,'neck_mm':h,'angle_deg':a,'upper_width_mm':w1,
            'bottom_width_mm':w2,'body_height_mm':depth,'bottom_radius_mm':w2/2},
            'derived':{}},''

    code=p['M2' if module=='tx' else 'zc']
    mapping={1:'rotor-flat-bottom',2:'rotor-round-bottom',3:'rotor-two-stage'} if module=='tx' else {
        1:'rotor-flat-bottom',2:'rotor-round-bottom',4:'rotor-two-stage'}
    family=mapping.get(code)
    if family is None:return None,'该转子槽型尚无已验证的跨程序对应轮廓'
    b,h,a,w1,w2,depth=(p[k] for k in
        (('b02','hr0','ZXJJ','br1','br2','hr12') if module=='tx' else
         ('bc02','hr0','zs2','br1','br2','hr12')))
    if not (b>0 and h>=0 and w1>=b and depth>0 and 0<a<90):
        return None,'闭口、零角或负角转子槽仅在原参数格式内识别'
    if module=='main' and p['hr4']!=0:return None,'额外槽高 hr4 没有对应的 TX 尺寸'
    shoulder=(w1-b)*math.tan(a*(TX_PI if module=='tx' else math.pi)/180)/2
    if shoulder>depth:return None,'转子槽肩高度超过槽身高度'
    values={'slots':p['Q2'],'rotor_inner_mm':g['rotor_inner_mm'],
            'neck_diameter_mm':g['rotor_outer_mm']-2*h,'opening_mm':b,'angle_deg':a,
            'upper_width_mm':w1,'body_height_mm':depth}
    derived={}
    if family=='rotor-two-stage':
        if min(w2,p['br3'],p['br4'],p['hr3'])<=0:return None,'两段转子槽尺寸不完整'
        values.update(bottom_width_mm=w2,lower_upper_width_mm=p['br3'],
                      lower_bottom_width_mm=p['br4'],lower_height_mm=p['hr3'],bottom_radius_mm=0)
    else:
        if p['hr3']!=0:return None,'单段槽存在额外槽高，不能与常规单段槽互认'
        radius=w2/2 if family=='rotor-round-bottom' else 0
        if module=='tx':
            if p['br3']!=0 or p['br4']!=0:return None,'单段槽存在额外槽宽，需在原参数格式内识别'
            # Reproduce native cm arithmetic and Int truncation, not UI rounding.
            raw=doc['parameters'];q=raw['Q2'];a=raw['ZXJJ']
            shoulder_cm=(raw['br1']-raw['b02'])/2*math.tan(a*TX_PI/180)
            body_cm=raw['hr12']-shoulder_cm
            width_cm=raw['br1']-2*body_cm*TX_PI/q
            w2=math.floor(width_cm*100)/10
            radius=math.floor(width_cm*500)/100 if code==2 else 0
            derived={'br2':{'input_mm':p['br2'],'effective_mm':w2},'bottom_radius_mm':radius}
        if w2<=0 or radius<0:return None,'原核派生的转子槽底宽或半径无效'
        values.update(bottom_width_mm=w2,bottom_radius_mm=radius)
    return {'family':family,'values':values,'derived':derived},''


def describe(doc):
    from .slot_identity import issues
    problems=issues(doc)
    if problems:return {'unit':'mm','scope':'incomplete','modules':[], 'reason':'；'.join(problems)}
    shared,reason=shared_profile(doc)
    return {'unit':'mm','scope':'shared' if shared else 'native',
            'modules':['main','tx'] if shared else [doc['module']],
            'family':shared['family'] if shared else None,'reason':reason,
            'dimensions_mm':dimensions_mm(doc),'geometry_mm':dict(doc['geometry']),
            'derived':shared['derived'] if shared else {}}


def equal_values(actual,expected):
    if actual.keys()!=expected.keys():return False
    from .slot_identity import INTEGER_KEYS,ANGLE_KEYS
    for key,value in expected.items():
        tolerance=(0 if key in INTEGER_KEYS or key=='slots' else
                   ANGLE_TOLERANCE_DEG if key in ANGLE_KEYS or key=='angle_deg' else LENGTH_TOLERANCE_MM)
        if abs(actual[key]-value)>tolerance+1e-9:return False
    return True
