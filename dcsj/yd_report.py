"""Render native results in YD engineering notation for saved and printed reports."""
from .yd_math import field, loss, printed


def _row(s, specification):
    cells = []
    for item in specification.split():
        name, digits = item.split('.')
        label, _, attribute = name.partition('=')
        value = printed(getattr(s, attribute or label), int(digits))
        cells.append(f'{label}={value:.{digits}f}')
    return '  '.join(cells)


_SUMMARY = (
    'D1.1 Di1.1 L.3 A=a.0 Z=ZZ.3 Q1.0 Q2.0',
    'N1=jj.0 d1=djj.3 N2=mm.0 d2=dmm.3 Sf.4',
    'bs1.2 bs2.2 Rs.2 hs1.2 hs2.2 hs.2',
    'br1.2 br2.2 br3.2 br4.2 hr1.2 hr2.2',
    'hr3.2 rr.2 hr.2 g.3 Zc.0',
    'S.3 Ty.1 d.1 fd.1 Lz.1 Se.2',
    'SB.2 Sr.1 Dr.1 Di2.1',
    'II1.2 A1.1 J1.2 J2.2 Jr.2',
    'Im.2 Sn.4 R1.3 r1.4',
    'X1.4 X2.4 X.4 X1s.4 X2s.4 Xst.4',
    'Pcu.1 Pal.1 Pfe.1 Ps=PsW.1 Pfw=PfwW.1',
    'Bg.0 Bts.0 Bys.0 Btru.0 Btrl.0 Byr.0',
    'Btrmu.0 Btrml.0 bt1.2 bt2.2 bt3.2',
    'Gcu.2 Gfe.2 Gal.2 Gcukw.2 Gfekw.2',
)
_DETAIL = (
    'D2.2 Leff.2 L1.2 L2.2 zf.2 y1.2',
    'b01.2 b02.2 hs0.2 hr0.2 t1.2 t2.2',
    'hc1.2 hc2.2 Sk=skew_mm.2 HW.2 Si.2 Wi.2',
    'kd.4 kp.4 kdp.4 zfk.1 Kc1.4 Kc2.4',
    'Tp.2 Fs.4 Ft.4 Kc.4 Ft0.4',
    'Ke0=no_load_emf.4 Ke1=Ke0.4 Fa.2',
    'ip.4 im.4 ix.4 ir.4 i1.4 i2.4',
    'Ikw.2 II2.2 Km.4 AT.2 c1.3 c2.3',
    'Ast.1 Lst.2 Hst.2 ATstator.2 pcu1.4',
    'Asc.1 Lsc.2 Hsc.2 ATsc.2 pcu2.4',
    'Art.1 Lrt.2 Hrt.2 ATrt.2 pfe.4',
    'Arl.1 Lrl.2 Hrl.2',
    'Arc.1 Lrc.2 Hrc.2 ATrc.2',
    'Ag.1 Lg.3 ATg.2 pg.4 Pg.1',
    'Bt0.1 Vt.1 Wt.4 Pt.2',
    'Bc0.1 Vc.1 Wc.4 Pc.2',
    'H1.5 H2.5 Cx.5 Ku1.4 KL1.4',
    'Spu1.4 SpL1.4 Sp1.4 rb.4 Rb.3',
    'SpL2.4 re.4 Re.3',
    'Xs1.4 Xs1s.4 Xd1.4 Xd1s.4 Xe1.4',
    'Xs2.4 Xs2s.4 Xd2.4 Xd2s.4 Xe2.4',
    'Xsk.4 Xsks.4 ATst.1 BL.1 kz.4',
    'Cs1.2 Cs2.2 dspu1.4 dspu2.4',
    'sp1s.4 Kcc.3',
    'r2.4 R2.3 r2s.4 rst.4 zst.4',
)


def format_speed(s, row, detailed):
    m = row['metrics']
    # Match the legacy B25 search on the 50 G reporting grid.
    b25 = min(range(14800, 18801, 50), key=lambda b: abs(field(s, b) - 25))
    lines = [
        f"* Power: {row['power_kw']:g} (kw)  P: {row['poles']}  U: {row['phase_voltage_v']:g}"
        f"  F: {row['frequency_hz']:g}  B25: {b25}  P10: {loss(s, 10000)/7.8:.2f}",
        '-' * 74,
        _row(s, 'Eff1.4 Pf1.4 Ist1.2 Tst1.2 Tm1.2 AJ.1'),
        _row(s, 'Eff0=ata.4 Pf0=Pf.4 Ist0=Ist.2 Tst0=Tst.2 Tm0=Tm.2 Fx.1'),
        f"n={m['speed_rpm']:.1f} r/min   HP={s.HP:.0f}   winding={row['winding_index']}",
        *(_row(s, spec) for spec in _SUMMARY),
    ]
    if s.Zc >= 5:
        lines.append(_row(s, 'SB2.2 I2_upper.2 I2_lower.2 J2_lower.2'))
    if detailed:
        rotor = ('Sp_common.4 Xs_common.4 R_upper.4 R_lower.4' if s.Zc >= 5
                 else 'Spu2.4 Sp2.4 sp2s.4 spl2s.4 rro.4 XXo.4')
        lines.extend(['-' * 74, *(_row(s, spec) for spec in _DETAIL), _row(s, rotor)])
    lines.append('#' * 74)
    if 'load_curve' in row:
        lines.append(format_loads(row['load_curve']))
    if 'load_warning' in row:
        lines.append(row['load_warning'])
    return '\n'.join(lines)


def format_inputs(parameters):
    lines = []

    def group(tag, values):
        lines.append(tag + ':')
        for i in range(0, len(values), 8):
            lines.append(' '.join(f'{v:>9.6g}' for v in values[i:i+8]))

    group('AA', parameters['aa'])
    group('BB', parameters['bb'])
    for winding in parameters['windings']:
        group('CC', winding['cc'])
        for speed in winding['speeds']:
            group('DD', speed['dd'])
    return '\n'.join(lines)


_LOAD_FIELDS = (
    ('KKW', 'load_ratio', 2), ('Kw', 'power_kw', 2), ('P1', 'input_kw', 2),
    ('Eff', 'efficiency', 4), ('Pf', 'power_factor', 4), ('Tm', 'maximum_torque_ratio', 2),
    ('I1', 'current_a', 2), ('Sn', 'slip', 4), ('Pfw', 'mechanical_loss_kw', 4),
    ('Pfe', 'iron_loss_kw', 4), ('Pcu', 'stator_copper_loss_kw', 4),
    ('Pal', 'rotor_conductor_loss_kw', 4), ('Pcgm', 'total_loss_kw', 4),
)


def format_loads(points):
    rows = []
    for label, key, digits in _LOAD_FIELDS:
        values = ' '.join(f'{p[key]:8.{digits}f}' for p in points)
        rows.append(f'   {label:4s}: {values}')
    return '\n'.join(rows)
