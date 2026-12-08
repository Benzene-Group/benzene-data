"""Benzene check engine: data room check, portfolio date check, due diligence register check.

Usage: python3 -I scripts/check.py LIST.csv OUTDIR [CLIENT]
LIST.csv columns (header names are matched loosely): name (required), site, mw, date (the date the seller
or client claims), gate (claimed). Extra columns are kept.
Writes OUTDIR/check.csv (one row per project, every field) and OUTDIR/check.md (findings, ordered by value at
risk, ready to paste into the report). Data: docs/api/queue.json and history/events.csv in this repo, so run the
data refresh first. Every figure carries its source.
"""
import csv, json, os, re, sys, collections, datetime as dt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIST, OUT = sys.argv[1:3]
CLIENT = sys.argv[3] if len(sys.argv) > 3 else 'the client'
Q = json.load(open(os.path.join(ROOT, 'docs/api/queue.json'), encoding='utf-8'))
REG = Q['register_date']
PFL = open(os.path.join(ROOT, 'data/planning_flags_label.txt')).read().strip() if os.path.exists(os.path.join(ROOT, 'data/planning_flags_label.txt')) else ''
STOP = {'limited', 'ltd', 'llp', 'plc', 'the', 'and', 'project', 'farm', 'park', 'energy', 'solar', 'wind', 'bess', 'battery',
        'storage', 'pv', 'substation', 'kv', 'gsp', 'of', 'phase', 'ext', 'extension'}


def toks(s):
    return {w for w in re.findall(r'[a-z0-9]+', (s or '').lower()) if w not in STOP and not re.fullmatch(r'\d+kv', w)}


def pdate(s):
    s = (s or '').strip()
    for f in ('%Y-%m-%d', '%d/%m/%Y', '%d/%m/%y', '%d %B %Y', '%d %b %Y', '%B %Y', '%b %Y', '%Y'):
        try: return dt.datetime.strptime(s, f).date()
        except ValueError: pass
    return None


def months(a, b):
    return round((b - a).days / 30.44, 1)


def fd(d):
    return f'{d.day} {d.strftime("%b %Y")}' if d else 'none'


def col(row, *keys):
    for k in row:
        kk = k.strip().lower()
        if any(kk == x or x in kk for x in keys):
            return (row[k] or '').strip()
    return ''


# Register projects, with their site
reg = []
for s in Q['sites']:
    for p in s['projects']:
        reg.append(dict(p, site=s['name'], site_short=s['short'], site_url=s['url'], to=s['to'],
                        _t=toks(p['project']), _c=toks(p['customer'])))
by_site = collections.defaultdict(list)
for p in reg: by_site[p['site']].append(p)

# Date history per (site, project)
hist = collections.defaultdict(list)
for r in csv.DictReader(open(os.path.join(ROOT, 'history/events.csv'), encoding='utf-8')):
    if r['kind'] == 'date' and r['months'] and abs(float(r['months'])) >= 1:
        hist[(r['site'], r['name'])].append(r)


def match(name, site):
    t = toks(name); st = toks(site)
    best, score = None, 0
    for p in reg:
        sc = len(t & p['_t']) * 2 + len(t & p['_c'])
        if st and st & toks(p['site']): sc += 2
        if (name or '').strip().lower() == p['project'].lower(): sc += 10
        if sc > score: best, score = p, sc
    return (best, score) if score >= 3 else (None, score)


rows = []
for r in csv.DictReader(open(LIST, encoding='utf-8-sig')):
    name, site = col(r, 'name', 'project'), col(r, 'site', 'substation', 'connection')
    cmw, cdate, cgate = col(r, 'mw', 'capacity'), pdate(col(r, 'date', 'connection date', 'cod')), col(r, 'gate')
    p, sc = match(name, site)
    o = dict(input_name=name, input_site=site, input_mw=cmw, input_date=cdate.isoformat() if cdate else '', input_gate=cgate)
    flags = []
    if not p:
        flags.append(('red', f'Not found on NESO\'s TEC register of {REG}. Embedded projects may sit only on the network operator\'s register: ask the seller for the connection offer.'))
        o.update(flags=flags, value_mw=float(cmw or 0)); rows.append(o); continue
    rd = pdate(p['date'])
    o.update(register_project=p['project'], register_customer=p['customer'], register_site=p['site'], site_url=p['site_url'],
             register_mw=p['mw'], register_date=p['date'], register_gate=p['gate'] or 'not stated', stage=p['stage'], type=p['type'],
             match_score=sc, value_mw=p['mw'])
    if cdate and rd and abs(months(cdate, rd)) >= 1:
        flags.append(('red' if rd > cdate else 'amber', f'Claimed date {fd(cdate)}; register says {fd(rd)} ({months(cdate, rd):+.0f} months).'))
    if cgate and p['gate'] and re.sub(r'\D', '', cgate) != str(p['gate']):
        flags.append(('red', f'Claimed Gate {cgate}; register says Gate {p["gate"]}.'))
    if cgate and not p['gate']:
        flags.append(('amber', f'Claimed Gate {cgate}; the register does not state a Gate for this project.'))
    if cmw:
        try:
            if abs(float(cmw) - p['mw']) > max(1, 0.05 * p['mw']):
                flags.append(('amber', f'Claimed {cmw} MW; register shows {p["mw"]:g} MW queued.'))
        except ValueError: pass
    mv = sorted(hist.get((p['site'], p['project']), []), key=lambda e: e['week'])
    o['date_moves'] = '; '.join(f'{e["week"]}: {e["old"]} to {e["new"]} ({float(e["months"]):+.0f} months)' for e in mv)
    if mv:
        flags.append(('amber', f'Date moved {len(mv)} time{"s" if len(mv) > 1 else ""} since June 2026: ' + o['date_moves'] + '.'))
    dr = p.get('date_risk')
    if dr:
        o.update(date_risk=dr['risk'], likely_date=dr['likely'], risk_basis=f'{round(dr["later_share"] * 100)}% of {dr["basis"]} moved a month or more later, typically by {dr["median_later_months"]:.0f} months; {round(dr["left_share"] * 100)}% left the register ({dr["sample"]} projects, register copies Dec 2024 to Nov 2026)')
        if dr['risk'] == 'High':
            flags.append(('amber', f'High date risk: {o["risk_basis"]}. Realistic planning date {fd(pdate(dr["likely"]))}.'))
    pr = p.get('planning_record')
    o['planning_record'] = pr or 'not checked'
    if pr in ('None found', 'Record says refused or withdrawn'):
        flags.append(('red' if pr.startswith('Record says') else 'amber', f'Planning record: {pr.lower()} in the government\'s Renewable Energy Planning Database ({PFL}). Ask the seller for the planning reference.'))
    fee = p.get('proposed_battery_fee_gbp')
    if fee:
        o['proposed_fee_gbp'] = f'{fee[0]:,} to {fee[1]:,}'
        flags.append(('amber', f'Ofgem\'s battery commitment fee (CMP470, approved 1 Dec 2026; due to switch on after 31 Mar 2027): £{fee[0] / 1e6:,.2f}m at the starting rate, up to £{fee[1] / 1e6:,.2f}m at the cap.'))
    ahead = [q for q in by_site[p['site']] if q is not p and q['date'] and rd and pdate(q['date']) and pdate(q['date']) <= rd]
    o['ahead_mw'] = round(sum(q['mw'] for q in ahead), 1)
    o['ahead_n'] = len(ahead)
    if p['customer'] and toks(name) and not (toks(name) & p['_t']):
        flags.append(('amber', 'Matched on site and customer, not on project name: confirm with the seller that this is the same project.'))
    o['flags'] = flags
    rows.append(o)

os.makedirs(OUT, exist_ok=True)
keys = []
for o in rows:
    for k in o:
        if k not in keys and k != 'flags': keys.append(k)
with open(os.path.join(OUT, 'check.csv'), 'w', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, keys + ['rag', 'flags'], extrasaction='ignore'); w.writeheader()
    for o in rows:
        rag = 'red' if any(c == 'red' for c, _ in o['flags']) else ('amber' if o['flags'] else 'green')
        w.writerow(dict(o, rag=rag, flags=' | '.join(t for _, t in o['flags'])))


def rank(o):
    return (-sum(c == 'red' for c, _ in o['flags']), -len(o['flags']), -float(o.get('value_mw') or 0))


L = [f'# Grid register check for {CLIENT}', '',
     f'Checked {dt.date.today():%d %B %Y} against NESO\'s TEC register of {REG}, Benzene\'s register copies since December 2024, '
     f'and the government\'s Renewable Energy Planning Database ({PFL}). Projects in order of what needs asking first.', '']
c = collections.Counter('red' if any(x == 'red' for x, _ in o['flags']) else ('amber' if o['flags'] else 'green') for o in rows)
L += [f'{len(rows)} projects: {c["red"]} red, {c["amber"]} amber, {c["green"]} green.', '',
      '| Project | Register match | MW | Claimed date | Register date | Likely date | Gate (claimed / register) | Planning | RAG |',
      '|---|---|---|---|---|---|---|---|---|']
for o in sorted(rows, key=rank):
    rag = 'Red' if any(x == 'red' for x, _ in o['flags']) else ('Amber' if o['flags'] else 'Green')
    L.append(f'| {o["input_name"]} | {o.get("register_project", "not found")} ({o.get("register_site", "")}) | {o.get("register_mw", o["input_mw"])} | '
             f'{fd(pdate(o["input_date"])) if o["input_date"] else ""} | {fd(pdate(o.get("register_date", "")))} | '
             f'{fd(pdate(o.get("likely_date", ""))) if o.get("likely_date") else ""} | {o["input_gate"] or "-"} / {o.get("register_gate", "")} | {o.get("planning_record", "")} | {rag} |')
L += ['', '## Findings', '']
for o in sorted(rows, key=rank):
    if not o['flags']: continue
    L.append(f'**{o["input_name"]}**' + (f' ([site page]({o["site_url"]}))' if o.get('site_url') else ''))
    for colr, t in sorted(o['flags'], key=lambda x: x[0] != 'red'):
        L.append(f'- {colr.title()}: {t}')
    if o.get('ahead_n'):
        L.append(f'- Context: {o["ahead_n"]} other project{"s" if o["ahead_n"] != 1 else ""}, {o["ahead_mw"]:,.0f} MW, at the same substation with the same or an earlier date.')
    L.append('')
L += ['## Sources and limits', '',
      f'- NESO Transmission Entry Capacity register, {REG} (NESO Open Data Licence). Embedded projects appear only if they hold a transmission agreement.',
      '- Date history and realistic dates: Benzene\'s weekly copies of the register, method at https://grid.benzene-group.com/method/. A statistical view of similar projects, not a forecast for any one project.',
      f'- Planning: DESNZ Renewable Energy Planning Database ({PFL}), matched by name and by location. "None found" means none of that technology and a similar size within 20 km; the database lags, so confirm with the council.',
      '- Fee figures follow Ofgem\'s CMP470 decision of 1 December 2026: £3,000/MW rising to a £25,000/MW cap, from Gate 2 acceptance to energisation, after the security freeze ends on 31 March 2027.',
      '- Information, not legal, engineering, planning or investment advice.',
      '', '## Keeping watch', '',
      'Registers change twice a week. We can watch every project on this list and tell you within a day of each new register if a date, Gate status or queue position changes: £99 per project a month, or £1,300 a month for a whole portfolio. Founding clients who start by 18 December 2026 pay £950 a month, fixed for 12 months (first five only).']
open(os.path.join(OUT, 'check.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
print(f'{len(rows)} projects checked: {dict(c)} -> {OUT}/check.md')
