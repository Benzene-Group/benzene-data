"""Planning record check: does each queued project have a planning record?

Usage: python3 -I scripts/planning_flag.py OUTDIR REPD.csv REPD_LABEL
OUTDIR holds projects.csv and sites.csv from build.py. Writes OUTDIR/planning_flags.csv and prints a summary.

Rule (public wording is factual, never "zombie"):
  found       the project matched a planning record by name (build.py), or a record of the same
              technology and similar size sits within RADIUS_KM of its connection point and
              shares a word with the customer or project name
  nearby      no name match, but a same-technology record of similar size is within RADIUS_KM
              (could be this project under another name)
  refused     the record matched BY NAME says refused, withdrawn, abandoned or expired, and no live
              record of the same name exists
  none        no planning record of that technology and a similar size within RADIUS_KM
Only projects whose connection point has an accurate location (loc_q 'a') get 'none';
others get 'unknown'. Offshore wind, nuclear, demand and network-only projects are skipped:
the database does not cover them the same way.
"""
import csv, collections, math, re, sys

OUT, REPD, LABEL = sys.argv[1:4]
RADIUS_KM = 20
CAP_LO, CAP_HI = 0.4, 2.5

TECH = {'Solar Photovoltaics': {'Solar', 'Solar + storage', 'Mixed and other'},
        'Battery': {'Battery storage', 'Solar + storage', 'Onshore wind + storage', 'Mixed and other'},
        'Wind Onshore': {'Onshore wind', 'Onshore wind + storage', 'Mixed and other'}}
SKIP = {'Offshore wind', 'Nuclear', 'Demand or network only', 'Hydro, pumped storage and tidal', 'Gas and thermal'}
DEAD = {'Planning Permission Refused', 'Planning Application Withdrawn', 'Abandoned', 'Planning Permission Expired',
        'Appeal Refused', 'Appeal Withdrawn', 'Secretary of State - Refusal'}
GONE = {'Decommissioned', 'Operational'}
STOP = {'limited', 'ltd', 'llp', 'plc', 'energy', 'solar', 'wind', 'farm', 'park', 'storage', 'battery', 'bess', 'power',
        'renewables', 'renewable', 'project', 'the', 'and', 'uk', 'green', 'grid', 'developments', 'development', 'holdings', 'co',
        'north', 'south', 'east', 'west', 'new', 'hill', 'road', 'lane', 'wood', 'moor', 'bryn', 'fen', 'house', 'hall', 'station', 'generation',
        'connection', 'tertiary', 'system', 'systems', 'land', 'site', 'street', 'cross', 'bridge', 'upper', 'lower', 'great', 'little', 'turbine', 'turbines'}


def num(s):
    try: return float(str(s).replace(',', ''))
    except ValueError: return 0.0


def words(s):
    return {w for w in re.findall(r'[a-z]{4,}', s.lower()) if w not in STOP}


repd = []
for r in csv.DictReader(open(REPD, encoding='cp1252')):
    if r['Country'] == 'Northern Ireland' or r['Technology Type'] not in TECH: continue
    if r['Development Status'] in GONE: continue
    x, y = num(r['X-coordinate']), num(r['Y-coordinate'])
    if not x: continue
    repd.append(dict(ref=r['Ref ID'], tech=TECH[r['Technology Type']], mw=num(r['Installed Capacity (MWelec)']), x=x, y=y,
                     status=r['Development Status'], words=words(r['Site Name'] + ' ' + r['Operator (or Applicant)']),
                     site=r['Site Name'], authority=r['Planning Authority'], pref=r['Planning Application Reference']))

sites = {s['site']: s for s in csv.DictReader(open(f'{OUT}/sites.csv', encoding='utf-8'))}
projects = list(csv.DictReader(open(f'{OUT}/projects.csv', encoding='utf-8')))
rows = []
for p in projects:
    if p['built'] == 'True' or p['tech'] in SKIP or not p['first_date']: continue
    s = sites.get(p['site'], {})
    target = num(p['queued_mw']) + num(p['connected_mw'])
    out = dict(name=p['name'], customer=p['customer'], site=p['site'], tech=p['tech'], mw=round(target, 1),
               first_date=p['first_date'], agreement=p['agreement'], flag='', planning_ref='', authority='', record='', basis='')
    if p['repd_ref']:
        dead = p['repd_status'] in DEAD
        if dead:
            # A dead record matched by name only counts if it sits near the connection point
            if s.get('loc_q') != 'a' or not p['x']:
                out.update(flag='unknown', basis=f'name matches a {p["repd_status"].lower()} record, location not checkable')
                rows.append(out); continue
            dd = math.hypot(num(p['x']) - num(s['x']), num(p['y']) - num(s['y'])) / 1000
            if dd > 40:
                out.update(flag='unknown', basis=f'name matches a {p["repd_status"].lower()} record {dd:.0f} km away, probably another site')
                rows.append(out); continue
        out.update(flag='refused' if dead else 'found', planning_ref=p['repd_planning_ref'], authority=p['repd_authority'],
                   record=p['repd_site'], basis=f'name match, {p["repd_status"]}')
        rows.append(out); continue
    if s.get('loc_q') != 'a' or not target:
        out.update(flag='unknown', basis='connection point location not exact'); rows.append(out); continue
    sx, sy = num(s['x']), num(s['y'])
    pw = words(p['name'] + ' ' + p['customer'])
    near = []
    for r in repd:
        if p['tech'] not in r['tech']: continue
        d = math.hypot(r['x'] - sx, r['y'] - sy) / 1000
        if d > RADIUS_KM: continue
        if r['mw'] and not (CAP_LO * target <= r['mw'] <= CAP_HI * target): continue
        near.append((bool(pw & r['words']), r['status'] not in DEAD, -d, r))
    if not near:
        out.update(flag='none', basis=f'no {p["tech"].lower()} planning record of similar size within {RADIUS_KM} km')
    else:
        near.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
        shared, live, negd, r = near[0]
        # A location match is never enough to say refused: only a name match (build.py) can.
        flag = 'found' if shared and live else 'nearby'
        out.update(flag=flag, planning_ref=r['pref'], authority=r['authority'], record=r['site'],
                   basis=f'{"shared name word, " if shared else ""}{-negd:.0f} km from the connection point, {r["status"]}')
    rows.append(out)

with open(f'{OUT}/planning_flags.csv', 'w', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, list(rows[0].keys())); w.writeheader(); w.writerows(rows)

c = collections.Counter(r['flag'] for r in rows)
mw = collections.defaultdict(float)
for r in rows: mw[r['flag']] += r['mw']
print(f'Planning check against REPD {LABEL}: {len(rows)} queued projects checked')
for k in ['found', 'nearby', 'refused', 'none', 'unknown']:
    print(f'  {k:8s} {c[k]:5d} projects  {mw[k] / 1000:6.1f} GW')
by = collections.Counter((r['tech'], r['flag']) for r in rows)
for t in sorted({r['tech'] for r in rows}):
    print('  ', t, {k: by[(t, k)] for k in ['found', 'nearby', 'refused', 'none', 'unknown'] if by[(t, k)]})
