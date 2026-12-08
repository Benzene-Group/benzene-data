"""Build docs/calls/index.html: the public record of Benzene's calls and a running score
of the date risk ratings published on the substation pages.

Usage: python3 -I scripts/calls_page.py NEWER_REGISTER "7 December 2026"
  NEWER_REGISTER: a NESO TEC register CSV, or the JSON list of records from api.neso.energy
  datastore_search. The baseline is the register behind docs/api/queue.json (its ratings).
Writes docs/calls/index.html and data/calls_score.json. Refuses em or en dashes.
"""
import os
import csv, collections, datetime as dt, html, json, re, sys

E = html.escape
HOST = 'https://grid.benzene-group.com'
MAIN = 'https://www.benzene-group.com'


def pd(s):
    s = str(s or '').strip()
    for f in ('%d/%m/%Y', '%Y-%m-%d'):
        try:
            return dt.datetime.strptime(s[:10], f).date()
        except ValueError:
            pass
    return None


S = lambda x: str(x if x is not None else '').strip()
key = lambda r: (S(r['Project Number']), S(r['Stage']))


def load(path):
    if path.endswith('.json'):
        return json.load(open(path))
    return list(csv.DictReader(open(path, encoding='utf-8-sig')))


def fd(d):
    d = d if isinstance(d, dt.date) else pd(d)
    return f'{d.day} {d.strftime("%B %Y")}' if d else ''


def score(new_path, new_label):
    # Ratings are scored against a frozen snapshot (data/calls_baseline.json), because
    # substation_pages.py rewrites docs/api/queue.json on every register.
    qpath = 'data/calls_baseline.json' if os.path.exists('data/calls_baseline.json') else 'docs/api/queue.json'
    q = json.load(open(qpath))
    base_label = q['register_date']
    stem = 'tec-register-' + base_label.lower().replace(' ', '-') + '.csv'
    base_file = next((d + stem for d in ('inputs/', 'archive/tec/') if os.path.exists(d + stem)), 'inputs/' + stem)
    old = load(base_file)
    new = load(new_path)
    N = {key(r): r for r in new}
    O = {}
    for r in old:
        O.setdefault((S(r['Project Name']), S(r['Connection Site']), pd(r['MW Effective From'])), []).append(r)
    st = collections.defaultdict(collections.Counter)
    moved = []
    for s in q['sites']:
        for p in s['projects']:
            dr = p.get('date_risk')
            if not dr:
                continue
            rs = O.get((S(p['project']), S(s['name']), pd(p['date'])))
            if not rs:
                st[dr['risk']]['unmatched'] += 1
                continue
            r = rs[0]
            n = N.get(key(r))
            if n is None:
                st[dr['risk']]['left'] += 1
                continue
            a, b = pd(r['MW Effective From']), pd(n['MW Effective From'])
            if a and b and (b - a).days >= 28:
                st[dr['risk']]['later'] += 1
                moved.append([dr['risk'], p['project'], s['short'], str(a), str(b)])
            elif a and b and (a - b).days >= 28:
                st[dr['risk']]['earlier'] += 1
            else:
                st[dr['risk']]['same'] += 1
    return {'baseline': base_label, 'rated_on': q.get('built'), 'compared_with': new_label,
            'by_risk': {k: dict(v) for k, v in st.items()}, 'moved_later': moved}


CSS = re.search(r'CSS = """(.*?)"""', open('scripts/substation_pages.py').read(), re.S).group(1)
CSS += '.st{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:600}.st.Right{background:#dcfae6;color:#067647}.st.Wrong{background:#fee4e2;color:#b42318}.st.open{background:#eef2f6;color:#364152}.st.Partly{background:#fef0c7;color:#93370d}.call{border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:12px 0}.call p{margin:6px 0}'


def build(score_d):
    calls = json.load(open('data/calls.json'))
    out = []
    out.append('<h1>Our calls, checked</h1>')
    out.append('<p class="sub">Every call we make in public about grid connection dates, with the date we made it, '
               'and whether the primary source later proved us right. Wrong calls stay on this page.</p>')
    out.append('<h2>Calls</h2>')
    for c in sorted(calls['calls'], key=lambda c: c['made'], reverse=True):
        cls = {'Right': 'Right', 'Wrong': 'Wrong', 'Partly right': 'Partly'}.get(c['status'], 'open')
        src = ' · '.join(f'<a href="{E(u)}">{E(t)}</a>' for t, u in c['sources'])
        out.append(f'<div class="call"><p><span class="st {cls}">{E(c["status"])}</span> '
                   f'<span class="note">Made {fd(c["made"])}, {E(c["where"])}. Checked {fd(c["checked"])}.</span></p>'
                   f'<p><b>The call:</b> {E(c["call"])}</p><p><b>What happened:</b> {E(c["outcome"])}</p>'
                   f'<p class="note">Source: {src}</p></div>')
    b = score_d['by_risk']
    rows = ''
    tot = collections.Counter()
    for r in ('High', 'Medium', 'Low'):
        v = collections.Counter(b.get(r, {}))
        n = v['same'] + v['later'] + v['earlier'] + v['left']
        tot.update(v)
        rows += f'<tr><td>{r}</td><td class="n">{n:,}</td><td class="n">{v["later"]}</td><td class="n">{v["earlier"]}</td><td class="n">{v["left"]}</td></tr>'
    n_all = tot['same'] + tot['later'] + tot['earlier'] + tot['left']
    out.append('<h2>Date risk ratings: running score</h2>')
    out.append(f'<p>Each project on our substation pages carries a date risk rating (High, Medium or Low), based on how often '
               f'similar projects\' dates have moved in our weekly copies of NESO\'s register. The ratings below were set on '
               f'{fd(score_d["rated_on"])} from the register of {E(score_d["baseline"])}. We compare them with each new register. '
               f'A move counts when the contracted date changes by four weeks or more.</p>')
    out.append(f'<div class="tw"><table><thead><tr><th>Rating</th><th class="n">Dates rated</th><th class="n">Moved later</th>'
               f'<th class="n">Moved earlier</th><th class="n">Left the register</th></tr></thead><tbody>{rows}</tbody></table></div>')
    out.append(f'<p class="note">Compared with NESO\'s register of {E(score_d["compared_with"])}: {n_all:,} rated dates, '
               f'{tot["later"]} moved later, {tot["earlier"]} moved earlier, {tot["left"]} left the register. '
               f'Too early to judge: the ratings look years ahead, so the score means more with every register. We update it as each one lands.</p>')
    if score_d['moved_later']:
        out.append('<div class="tw"><table><thead><tr><th>Project</th><th>Site</th><th>Our rating</th><th>Date then</th><th>Date now</th></tr></thead><tbody>' +
                   ''.join(f'<tr><td>{E(m[1])}</td><td>{E(m[2])}</td><td>{E(m[0])}</td><td>{fd(m[3])}</td><td class="late">{fd(m[4])}</td></tr>' for m in score_d['moved_later']) +
                   '</tbody></table></div>')
    out.append('<h2>How we keep score</h2><ul>' + ''.join(f'<li>{E(r)}</li>' for r in calls['rules']) + '</ul>')
    out.append(f'<div class="cta"><h2>Check a date before you rely on it</h2><p>Look up any substation for free, or send us the projects in a deal and we will check every grid claim against the register in one working day. First check free.</p>'
               f'<a class="btn" href="{HOST}/">Look up a substation</a><a class="btn" href="{MAIN}/pricing.html">See the deal check</a></div>')
    body = '\n'.join(out)
    title = 'Our calls, checked | Benzene'
    desc = 'Every public call Benzene makes about UK grid connection dates, with the date made and whether the primary source proved it right.'
    url = HOST + '/calls/'
    page = f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(title)}</title><meta name="description" content="{E(desc)}"><link rel="canonical" href="{url}">
<meta property="og:title" content="{E(title)}"><meta property="og:description" content="{E(desc)}"><meta property="og:url" content="{url}">
<meta property="og:type" content="website"><meta property="og:site_name" content="Benzene"><meta property="og:image" content="{MAIN}/brand/email-mark.png">
<link rel="icon" href="{MAIN}/favicon.svg"><style>{CSS}</style></head><body>
<header><img src="{MAIN}/favicon.svg" alt=""><a class="b" href="{MAIN}/">Benzene</a>
<nav><a href="{HOST}/">All substations</a><a href="{HOST}/calls/">Our calls</a><a href="{MAIN}/changes.html">Register changes</a><a href="{MAIN}/pricing.html">Services and pricing</a></nav></header>
<main>{body}</main>
<footer><p>Benzene: UK grid connection intelligence. <a href="{MAIN}/">benzene-group.com</a> · <a href="mailto:info@benzene-group.com">info@benzene-group.com</a></p>
<p>Queue data: NESO Transmission Entry Capacity (TEC) register, used under the NESO Open Data Licence. This page is information, not engineering, legal or investment advice.</p>
<p>Benzene Company Ltd, registered in England and Wales, company number 17593082.</p></footer></body></html>"""
    assert '—' not in page and '–' not in page, 'em or en dash in page'
    return page


if __name__ == '__main__':
    path, label = sys.argv[1], sys.argv[2]
    sc = score(path, label)
    json.dump(sc, open('data/calls_score.json', 'w'), indent=1)
    import os
    os.makedirs('docs/calls', exist_ok=True)
    open('docs/calls/index.html', 'w', encoding='utf-8').write(build(sc))
    print(json.dumps(sc['by_risk']), len(sc['moved_later']))
