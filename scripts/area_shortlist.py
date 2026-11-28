"""Area shortlist: where in an area is the grid least crowded, before a site is found.

Usage: python3 -I scripts/area_shortlist.py LAT LON RADIUS_KM MW KIND OUTDIR [CLIENT]
KIND: generation (solar, wind, battery export) or demand (data centre, industrial load).
Ranks every transmission connection point within RADIUS_KM by how crowded its queue is, and lists the
local distribution substations with published headroom for that KIND and size. Writes OUTDIR/shortlist.md
and OUTDIR/shortlist.csv. Data: docs/api/queue.json (run the data refresh first).
"""
import csv, json, math, os, sys, datetime as dt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAT, LON, RAD, MW = map(float, sys.argv[1:5])
KIND, OUT = sys.argv[5], sys.argv[6]
CLIENT = sys.argv[7] if len(sys.argv) > 7 else 'the client'
Q = json.load(open(os.path.join(ROOT, 'docs/api/queue.json'), encoding='utf-8'))


def km(la, lo):
    x = math.radians(lo - LON) * math.cos(math.radians((la + LAT) / 2))
    return 6371 * math.hypot(x, math.radians(la - LAT))


tx = []
for s in Q['sites']:
    if s['lat'] is None: continue
    d = km(s['lat'], s['lon'])
    if d > RAD: continue
    ps = s['projects']
    risk = [p for p in ps if p.get('date_risk')]
    hi = sum(p['mw'] for p in risk if p['date_risk']['risk'] == 'High')
    dates = sorted(p['date'] for p in ps if p['date'])
    tx.append(dict(site=s['short'], km=round(d, 1), queued_mw=s['queued_mw'], connected_mw=s['connected_mw'], gate2_mw=s['gate2_mw'],
                   projects=len(ps), high_risk_mw=round(hi), earliest=dates[0] if dates else '', latest=dates[-1] if dates else '', url=s['url']))
# Least crowded first: Gate 2 MW is the firmest competition, then the whole queue, then distance
tx.sort(key=lambda t: (t['gate2_mw'], t['queued_mw'], t['km']))

f = Q['headroom_fields']; gi, di = f.index('generation_headroom_mw'), f.index('demand_headroom_mw')
hcol = gi if KIND == 'generation' else di
dn = []
for r in Q['headroom']:
    d = km(r[4], r[5])
    if d <= RAD and r[hcol] is not None and r[hcol] >= MW:
        dn.append(dict(substation=r[0], operator=r[1], kv=r[3], km=round(d, 1), headroom_mw=r[hcol]))
dn.sort(key=lambda t: (-t['headroom_mw'], t['km']))

os.makedirs(OUT, exist_ok=True)
with open(os.path.join(OUT, 'shortlist.csv'), 'w', newline='', encoding='utf-8') as fh:
    w = csv.DictWriter(fh, list(tx[0].keys()) if tx else ['site']); w.writeheader(); w.writerows(tx)
L = [f'# Area shortlist for {CLIENT}', '',
     f'{dt.date.today():%d %B %Y}. Area: {RAD:g} km around {LAT:.4f}, {LON:.4f}. Looking for {MW:g} MW of {KIND}. '
     f'NESO TEC register of {Q["register_date"]}; network operators\' published headroom data.', '',
     '## Transmission connection points, least crowded first', '',
     '| Connection point | Distance | Gate 2 MW queued | All MW queued | Projects | MW at high date risk | Queue dates |', '|---|---|---|---|---|---|---|']
for t in tx[:15]:
    L.append(f'| [{t["site"]}]({t["url"]}) | {t["km"]} km | {t["gate2_mw"]:,.0f} | {t["queued_mw"]:,.0f} | {t["projects"]} | {t["high_risk_mw"]:,} | {t["earliest"][:4]} to {t["latest"][:4]} |')
L += ['', f'## Local substations with at least {MW:g} MW of published {KIND} headroom', '']
if dn:
    L += ['| Substation | Operator | Voltage | Distance | Headroom MW |', '|---|---|---|---|---|']
    L += [f'| {d["substation"]} | {d["operator"]} | {d["kv"]:g} kV | {d["km"]} km | {d["headroom_mw"]:,.1f} |' for d in dn[:20]]
else:
    L.append(f'None found within {RAD:g} km in the operators\' published data we hold. Check the operator\'s own map; a project this size may need a transmission connection or reinforcement.')
L += ['', '## How to read this', '',
      '- Gate 2 MW is the firmest competition: those projects have passed NESO\'s readiness test. A busy queue of Gate 1 or ungated projects may thin out.',
      '- High date risk: projects whose similar peers mostly moved later (method at https://grid.benzene-group.com/method/).',
      '- Headroom figures are the operators\' own published estimates, change often, and are not an offer of connection. Confirm with the operator.',
      '- Distances are straight lines. Information, not engineering, planning or investment advice.']
open(os.path.join(OUT, 'shortlist.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
print(f'{len(tx)} connection points, {len(dn)} local substations with headroom -> {OUT}/shortlist.md')
