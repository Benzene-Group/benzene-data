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
    m = re.fullmatch(r'(?i)q([1-4])\s*(\d{4})', s)
    if m: return dt.date(int(m.group(2)), 3 * int(m.group(1)) - 2, 1)
    for f in ('%Y-%m-%d', '%d/%m/%Y', '%d/%m/%y', '%d %B %Y', '%d %b %Y', '%B %Y', '%b %Y', '%Y'):
        try: return dt.datetime.strptime(s, f).date()
        except ValueError: pass
    return None


def precision(s):
    """How exact a claimed date is: 'day', 'month' or 'year'."""
    s = (s or '').strip()
    if re.fullmatch(r'(?i)q[1-4]\s*\d{4}', s): return 'quarter'
    for f, pr in (('%Y-%m-%d', 'day'), ('%d/%m/%Y', 'day'), ('%d/%m/%y', 'day'), ('%d %B %Y', 'day'), ('%d %b %Y', 'day'),
                  ('%B %Y', 'month'), ('%b %Y', 'month'), ('%Y', 'year')):
        try: dt.datetime.strptime(s, f); return pr
        except ValueError: pass
    return 'day'


def claim_gap(cdate, prec, rd):
    """Months between the register date and the claimed period (0 if the register date falls inside it)."""
    if prec == 'year':
        lo, hi = dt.date(cdate.year, 1, 1), dt.date(cdate.year, 12, 31)
    elif prec == 'quarter':
        lo = cdate.replace(day=1)
        hi = (dt.date(lo.year + (lo.month + 3 > 12), (lo.month + 2) % 12 + 1, 1)) - dt.timedelta(days=1)
    elif prec == 'month':
        lo = cdate.replace(day=1)
        hi = (lo.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    else:
        lo = hi = cdate
    if lo <= rd <= hi: return 0.0
    return months(hi, rd) if rd > hi else months(lo, rd)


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

# Date history per (site, project). history/full/ covers every register copy we hold (Dec 2024 on);
# history/ alone covers the weekly window used by the public pages. Prefer the full one.
HFILE = os.path.join(ROOT, 'history/full/events.csv')
if not os.path.exists(HFILE): HFILE = os.path.join(ROOT, 'history/events.csv')
hist, hist_nc = collections.defaultdict(list), collections.defaultdict(list)
HWEEKS = set()
for r in csv.DictReader(open(HFILE, encoding='utf-8')):
    HWEEKS.add(r['week'])
    if r['kind'] == 'date' and r['months'] and abs(float(r['months'])) >= 1:
        hist[(r['site'], r['name'])].append(r)
        hist_nc[(r['name'].lower(), r['cust'].lower())].append(r)
ARC = sorted(f[13:23] for f in os.listdir(os.path.join(ROOT, 'archive/tec-weekly')) if re.match(r'tec-register-\d{4}-\d{2}-\d{2}\.csv$', f))
FIRST_COPY = dt.date.fromisoformat(ARC[0]) if ARC else None
WEEKLY_FROM = next((dt.date.fromisoformat(a) for a, b in zip(ARC, ARC[1:]) if (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days <= 14), FIRST_COPY)
HIST_FROM = min(HWEEKS) if HWEEKS else ''
# Matches below this score, or matched without any shared project-name word, go on the review list.
CONFIRM_BELOW = 8


def compact(x):
    return re.sub(r'[^a-z0-9]', '', (x or '').lower())


def score(p, name, site, mw, cdate):
    """Evidence that register entry p is the seller's project. Returns (total, name_evidence, parts)."""
    t, st = toks(name), toks(site)
    nm = len(t & p['_t']) * 2 + len(t & p['_c'])
    cn = compact(name)
    if not (t & p['_t']) and any(len(w) >= 6 and w in compact(p['project']) for w in [cn] + [compact(a + b) for a, b in zip(name.split(), name.split()[1:])]):
        nm += 2   # "Windy Hill" vs "WindyHill"
    sc, parts = nm, []
    if st and st & toks(p['site']): sc += 2; parts.append('site')
    if cn and cn == compact(p['project']): sc += 4; parts.append('exact name')
    if mw:
        d = abs(mw - p['mw']) / max(p['mw'], 1)
        if d <= 0.05: sc += 4; parts.append('MW')
        elif d <= 0.25: sc += 2; parts.append('MW close')
        elif d > 1: sc -= 2; parts.append('MW far apart')
    rd = pdate(p['date'])
    if cdate and rd and abs(months(cdate, rd)) <= 6: sc += 1; parts.append('date')
    return sc, nm, parts


def match(name, site, mw=None, cdate=None):
    ranked = sorted(((score(p, name, site, mw, cdate), p) for p in reg), key=lambda x: -x[0][0])
    (best_sc, best_nm, parts), best = ranked[0]
    # A match needs some name evidence, plus either the site or the size agreeing.
    if best_nm < 2 or best_sc < 5 or not ({'site', 'MW', 'MW close'} & set(parts)):
        return None, best_sc, [], []
    alts = [p for (sc, nm, _), p in ranked[1:6] if sc >= best_sc - 2 and nm >= 1]
    return best, best_sc, parts, alts


rows = []
for r in csv.DictReader(open(LIST, encoding='utf-8-sig')):
    name, site = col(r, 'name', 'project'), col(r, 'site', 'substation', 'connection')
    cmw, cdate, cgate = col(r, 'mw', 'capacity'), pdate(col(r, 'date', 'connection date', 'cod')), col(r, 'gate')
    try: cmw_f = float(cmw) if cmw else None
    except ValueError: cmw_f = None
    pin = col(r, 'confirmed match', 'confirmed_match')
    if pin:
        # A person has confirmed the register entry (exact project name, as on the review list).
        cand = [q for q in reg if q['project'].strip().lower() == pin.strip().lower()]
        if len(cand) > 1 and site: cand = [q for q in cand if toks(site) & toks(q['site'])] or cand
        p, sc, why_match, alts = (cand[0], 99, ['confirmed by a person'], []) if cand else (None, 0, [], [])
    else:
        p, sc, why_match, alts = match(name, site, cmw_f, cdate)
    o = dict(input_name=name, input_site=site, input_mw=cmw, input_date=cdate.isoformat() if cdate else '', input_gate=cgate)
    _pr = precision(col(r, 'date', 'connection date', 'cod'))
    o['input_date_shown'] = '' if not cdate else {'year': str(cdate.year), 'month': cdate.strftime('%b %Y'), 'quarter': f'Q{(cdate.month - 1) // 3 + 1} {cdate.year}'}.get(_pr, fd(cdate))
    flags = []
    if not p:
        flags.append(('red', f'Not found on NESO\'s TEC register of {REG}. Embedded projects may sit only on the network operator\'s register: ask the seller for the connection offer.'
                      + (' The seller describes it as a distribution connection, so this is expected.' if re.search(r'(?i)distribution|dno|33 ?kv|11 ?kv|ukpn|nged|northern powergrid|ssen dist|enwl|electricity north west', site) else '')))
        o.update(flags=flags, value_mw=float(cmw or 0), match_score=sc, needs_confirmation='yes'); rows.append(o); continue
    rd = pdate(p['date'])
    o.update(register_project=p['project'], register_customer=p['customer'], register_site=p['site'], site_url=p['site_url'],
             register_mw=p['mw'], register_date=p['date'], register_gate=p['gate'] or 'not stated', stage=p['stage'], type=p['type'],
             match_score=sc, value_mw=p['mw'])
    prec = precision(col(r, 'date', 'connection date', 'cod'))
    gap = claim_gap(cdate, prec, rd) if cdate and rd else 0
    if abs(gap) >= 1:
        shown = {'year': str(cdate.year), 'month': cdate.strftime('%b %Y'), 'quarter': f'Q{(cdate.month - 1) // 3 + 1} {cdate.year}'}.get(prec, fd(cdate))
        flags.append(('red' if gap > 0 else 'amber', f'Claimed date {shown}; register says {fd(rd)} ({gap:+.0f} months).'))
    if cgate and p['gate'] and re.sub(r'\D', '', cgate) != str(p['gate']):
        flags.append(('red', f'Claimed Gate {cgate}; register says Gate {p["gate"]}.'))
    if cgate and not p['gate']:
        flags.append(('amber', f'Claimed Gate {cgate}; the register does not state a Gate for this project.'))
    if cmw:
        try:
            if abs(float(cmw) - p['mw']) > max(1, 0.05 * p['mw']):
                flags.append(('amber', f'Claimed {cmw} MW; register shows {p["mw"]:g} MW queued.'))
        except ValueError: pass
    mv = hist.get((p['site'], p['project'])) or hist_nc.get((p['project'].lower(), p['customer'].lower()), [])
    mv = sorted({(e['week'], e['old'], e['new']): e for e in mv}.values(), key=lambda e: e['week'])
    o['date_moves'] = '; '.join(f'{e["week"]}: {e["old"]} to {e["new"]} ({float(e["months"]):+.0f} months)' for e in mv)
    # A move undone in the very next copy may be a register correction rather than a real change.
    undone = [b for a, b in zip(mv, mv[1:]) if a['old'] == b['new'] and a['new'] == b['old']
              and (dt.date.fromisoformat(b['week']) - dt.date.fromisoformat(a['week'])).days <= 10]
    o['moves_undone_next_copy'] = len(undone)
    if mv:
        gap = any(WEEKLY_FROM and dt.date.fromisoformat(e['week']) <= WEEKLY_FROM for e in mv)
        flags.append(('amber', f'Date moved {len(mv)} time{"s" if len(mv) > 1 else ""} in our register copies since {fd(FIRST_COPY)}: ' + o['date_moves'] + '.'
                      + (f' Copies before {fd(WEEKLY_FROM)} are months apart, so an earlier move may combine several.' if gap else '')
                      + (f' {len(undone)} of these {"was" if len(undone) == 1 else "were"} reversed in the next weekly copy, which may be a register correction rather than a real move.' if undone else '')))
    dr = p.get('date_risk')
    if dr:
        o.update(date_risk=dr['risk'], likely_date=dr['likely'], risk_basis=f'{round(dr["later_share"] * 100)}% of {dr["basis"]} moved a month or more later, typically by {dr["median_later_months"]:.0f} months; {round(dr["left_share"] * 100)}% left the register ({dr["sample"]} projects, our register copies {fd(FIRST_COPY)} to {REG})')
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
    o['match_basis'] = ', '.join(why_match)
    o['alternatives'] = '; '.join(f'{a["project"]} ({a["customer"]}, {a["mw"]:g} MW, {a["date"]})' for a in alts)
    weak_name = bool(toks(name)) and not (toks(name) & p['_t']) and 'exact name' not in why_match
    if 'confirmed by a person' not in why_match and (weak_name or sc < CONFIRM_BELOW or alts):
        o['needs_confirmation'] = 'yes'
        why = (f'other register entries fit almost as well: {o["alternatives"]}' if alts else
               'matched on site and customer, not on project name' if weak_name else f'match score {sc} (below {CONFIRM_BELOW}: little shared evidence)')
        flags.append(('amber', f'Needs confirmation: {why}. Register entry "{p["project"]}" ({p["customer"]}, {p["site"]}). Confirm with the seller that this is the same project before relying on any figure below.'))
    else:
        o['needs_confirmation'] = 'no'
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
     f'Checked {dt.date.today():%d %B %Y} against NESO\'s TEC register of {REG}, Benzene\'s register copies since {fd(FIRST_COPY)} (weekly since {fd(WEEKLY_FROM)}), '
     f'and the government\'s Renewable Energy Planning Database ({PFL}). Projects in order of what needs asking first.', '']
c = collections.Counter('red' if any(x == 'red' for x, _ in o['flags']) else ('amber' if o['flags'] else 'green') for o in rows)
REVIEW = [o for o in rows if o.get('needs_confirmation') == 'yes' or 'register_project' not in o]
PINNED = [o for o in rows if o.get('match_basis') == 'confirmed by a person']
L += [f'{len(rows)} projects: {c["red"]} red, {c["amber"]} amber, {c["green"]} green. {len(REVIEW)} need a person to confirm the match (see the review list at the end).', '',
      '| Project | Register match | MW | Claimed date | Register date | Likely date | Gate (claimed / register) | Planning | RAG |',
      '|---|---|---|---|---|---|---|---|---|']
for o in sorted(rows, key=rank):
    rag = 'Red' if any(x == 'red' for x, _ in o['flags']) else ('Amber' if o['flags'] else 'Green')
    L.append(f'| {o["input_name"]} | {o.get("register_project", "not found")}{" (" + o["register_site"] + ")" if o.get("register_site") else ""} | {o.get("register_mw", o["input_mw"])} | '
             f'{o.get("input_date_shown", "")} | {fd(pdate(o.get("register_date", "")))} | '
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
L += ['## Review list (internal: clear before sending)', '']
for o in REVIEW:
    if 'register_project' not in o:
        L.append(f'- {o["input_name"]}: not found on the register (best score {o.get("match_score", 0)}). Search the register by hand; if absent, ask for the network operator connection offer.')
    else:
        L.append(f'- {o["input_name"]}: matched to "{o["register_project"]}" ({o["register_customer"]}, {o["register_site"]}, {o["register_mw"]:g} MW), score {o["match_score"]}, on {o.get("match_basis") or "name only"}.'
                 + (f' Also possible: {o["alternatives"]}.' if o.get('alternatives') else '') + ' Confirm or correct.')
if not REVIEW: L.append('- None.')
if PINNED: L.append(f'- Confirmed by a person before this run: ' + ', '.join(o['input_name'] for o in PINNED) + '.')
L += ['']
L += ['## Sources and limits', '',
      f'- NESO Transmission Entry Capacity register, {REG} (NESO Open Data Licence). Embedded projects appear only if they hold a transmission agreement.',
      f'- Date history and realistic dates: Benzene\'s copies of the register since {fd(FIRST_COPY)}, weekly since {fd(WEEKLY_FROM)}; method at https://grid.benzene-group.com/method/. Realistic dates are a statistical view of similar projects, not a forecast for any one project.',
      f'- Planning: DESNZ Renewable Energy Planning Database ({PFL}), matched by name and by location. "None found" means none of that technology and a similar size within 20 km; the database lags, so confirm with the council.',
      '- Fee figures follow Ofgem\'s CMP470 decision of 1 December 2026: £3,000/MW rising to a £25,000/MW cap, from Gate 2 acceptance to energisation, after the security freeze ends on 31 March 2027.',
      '- Information, not legal, engineering, planning or investment advice.',
      '', '## Keeping watch', '',
      'Registers change twice a week. We can watch every project on this list and tell you within a day of each new register if a date, Gate status or queue position changes: £99 per project a month, or £1,300 a month for a whole portfolio. Founding clients who start by 18 December 2026 pay £950 a month, fixed for 12 months (first five only).']
open(os.path.join(OUT, 'check.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
print(f'{len(rows)} projects checked: {dict(c)} -> {OUT}/check.md')
