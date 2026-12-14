"""Real Kalshi prices: buy YES on "<home team> wins 1Q/1P" at the pre-game MID (resting maker order, assumed filled).
Series: KXNFL1Q(+WINNER), KXNBA1Q(+WINNER), KXNHL1P. Each game has 3 markets: home / away / TIE (tie => home YES loses).
Home team + scheduled start come from the schedule data (nflverse / sportsdataverse); Kalshi gives the settled result.
Mid = (yes_bid + yes_ask)/2 from the last 1-minute candle at or before (start - 5 min) within the prior 24h.
Fee: maker 0.0175 * C * P * (1-P) rounded up per 100-contract order. Stake $1 per game.
Usage: python kalshi_real.py <data_root>   (data_root as for backtest.py; caches Kalshi pulls in <data_root>/kalshi)
"""
import os, sys, json, time, math, glob, datetime as dt, urllib.request, urllib.parse
import numpy as np, pandas as pd

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else 'data')
KD = f'{ROOT}/kalshi'; os.makedirs(KD, exist_ok=True)
API = 'https://api.elections.kalshi.com/trade-api/v2'
FEE_K, ORDER_C, LEAD_S, LOOKBACK_S = 0.0175, 100, 300, 24 * 3600
SERIES = {'NFL': ['KXNFL1Q', 'KXNFL1QWINNER'], 'NBA': ['KXNBA1Q', 'KXNBA1QWINNER'], 'NHL': ['KXNHL1P']}

def get(path, **q):
    url = f"{API}{path}?{urllib.parse.urlencode({k: v for k, v in q.items() if v is not None})}"
    for i in range(7):
        try:
            with urllib.request.urlopen(url, timeout=60) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500: time.sleep(2 ** i); continue
            if e.code == 404: return None
            raise
    raise RuntimeError(url)

def markets(series):
    out = []
    for path in ('/markets', '/historical/markets'):
        cur = None
        while True:
            d = get(path, series_ticker=series, limit=1000, cursor=cur)
            if not d: break
            out += d.get('markets', []); cur = d.get('cursor')
            if not cur: break
    return out

def num(x): return float(x) if x not in (None, '') else np.nan

def quote_at(series, ticker, t_end, historical):
    """(bid, ask, volume_in_window) from the last candle with end_period_ts <= t_end."""
    cache = f'{KD}/c_{ticker}.json'
    if os.path.exists(cache): c = json.load(open(cache))
    else:
        path = f'/historical/markets/{ticker}/candlesticks' if historical else f'/series/{series}/markets/{ticker}/candlesticks'
        d = get(path, start_ts=t_end - LOOKBACK_S, end_ts=t_end, period_interval=1)
        c = (d or {}).get('candlesticks', []); json.dump(c, open(cache, 'w')); time.sleep(0.05)
    c = [x for x in c if x['end_period_ts'] <= t_end]
    if not c: return np.nan, np.nan, 0.0
    last = c[-1]
    bid = num(last['yes_bid'].get('close_dollars', last['yes_bid'].get('close')))
    ask = num(last['yes_ask'].get('close_dollars', last['yes_ask'].get('close')))
    vol = sum(num(x.get('volume_fp', x.get('volume', 0))) for x in c)
    return bid, ask, vol

# ---------------- schedules: (league, local date, home, away, start_utc, neutral)
ALIAS = {  # schedule abbreviation -> Kalshi code
    'NFL': {'LA': 'LAR', 'JAX': 'JAC'},
    'NBA': {'GS': 'GSW', 'NY': 'NYK', 'SA': 'SAS', 'NO': 'NOP', 'UTAH': 'UTA', 'WSH': 'WAS', 'BKN': 'BKN', 'PHX': 'PHX'},
    'NHL': {'LAK': 'LA', 'NJD': 'NJ', 'SJS': 'SJ', 'TBL': 'TB'},
}
def sched():
    rows = []
    g = pd.read_csv(f'{ROOT}/nfl/data/games.csv')
    g = g[g.season >= 2025]
    st = pd.to_datetime(g.gameday + ' ' + g.gametime.fillna('13:00')).dt.tz_localize('America/New_York').dt.tz_convert('UTC')
    for r, s in zip(g.itertuples(), st):
        rows.append(('NFL', r.gameday, r.home_team, r.away_team, s, r.location == 'Neutral'))
    for f in sorted(glob.glob(f'{ROOT}/nba/sched_202[6-9].parquet')):
        n = pd.read_parquet(f, columns=['date', 'home_abbreviation', 'away_abbreviation', 'neutral_site'])
        s = pd.to_datetime(n.date, utc=True)
        loc = s.dt.tz_convert('America/New_York').dt.strftime('%Y-%m-%d')
        rows += [('NBA', d, h, a, t, bool(ns)) for d, h, a, t, ns in zip(loc, n.home_abbreviation, n.away_abbreviation, s, n.neutral_site)]
    for f in sorted(glob.glob(f'{ROOT}/nhl/sched_202[6-9].parquet')):
        h = pd.read_parquet(f, columns=['game_date', 'game_time', 'home_team_abbr', 'away_team_abbr', 'venue'])
        s = pd.to_datetime(h.game_time, utc=True)
        rows += [('NHL', str(d)[:10], hm, aw, t, False) for d, t, hm, aw in zip(h.game_date, s, h.home_team_abbr, h.away_team_abbr)]
    df = pd.DataFrame(rows, columns=['league', 'date', 'home', 'away', 'start', 'neutral'])
    for lg, m in ALIAS.items():
        k = df.league == lg
        df.loc[k, 'home'] = df.loc[k, 'home'].replace(m); df.loc[k, 'away'] = df.loc[k, 'away'].replace(m)
    df['date'] = pd.to_datetime(df.date)
    return df

S = sched()
MON = {m: i + 1 for i, m in enumerate(['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'])}
rows, unmatched = [], []
for lg, series_list in SERIES.items():
    for series in series_list:
        mpath = f'{KD}/m_{series}.json'
        if not os.path.exists(mpath): json.dump(markets(series), open(mpath, 'w'))
        ms = [m for m in json.load(open(mpath)) if m['status'] == 'finalized' and m['result'] in ('yes', 'no')]
        ev = {}
        for m in ms: ev.setdefault(m['event_ticker'], {})[m['ticker'].rsplit('-', 1)[1]] = m
        for et, mk in ev.items():
            teams = [k for k in mk if k != 'TIE']
            code = et.split('-')[1]; d = dt.date(2000 + int(code[:2]), MON[code[2:5]], int(code[5:7]))
            if len(teams) != 2 or 'TIE' not in mk: unmatched.append((et, 'not 3 markets')); continue
            c = S[(S.league == lg) & ((S.date - pd.Timestamp(d)).abs() <= pd.Timedelta(days=1))
                  & (((S.home == teams[0]) & (S.away == teams[1])) | ((S.home == teams[1]) & (S.away == teams[0])))]
            if len(c) > 1: c = c[c.date == pd.Timestamp(d)]   # back-to-back vs same opponent -> exact date
            if len(c) != 1: unmatched.append((et, f'{len(c)} schedule matches')); continue
            c = c.iloc[0]
            if c.neutral: unmatched.append((et, 'neutral site')); continue
            res = {k: mk[k]['result'] == 'yes' for k in mk}
            if sum(res.values()) != 1: unmatched.append((et, 'results not exactly one yes')); continue
            t_end = int(c.start.timestamp()) - LEAD_S
            q = {k: quote_at(series, mk[k]['ticker'], t_end, False) for k in mk}
            if all(np.isnan(v[0]) for v in q.values()):   # live endpoint had nothing -> try historical
                for k in mk:
                    p = f"{KD}/c_{mk[k]['ticker']}.json"
                    if os.path.exists(p): os.remove(p)
                    q[k] = quote_at(series, mk[k]['ticker'], t_end, True)
            hb, ha, hv = q[c.home]
            rows.append(dict(league=lg, event=et, date=c.date, home=c.home, away=c.away, start=c.start,
                             y=float(res[c.home]), tie=float(res['TIE']), bid=hb, ask=ha, vol=hv,
                             sum_mids=sum((v[0] + v[1]) / 2 for v in q.values())))
df = pd.DataFrame(rows)
print(f"events usable={len(df)}  skipped={len(unmatched)}: {pd.Series([u[1] for u in unmatched]).value_counts().to_dict()}")
ok = df.bid.notna() & df.ask.notna() & (df.bid > 0) & (df.ask < 1) & (df.ask > df.bid)
print(f"no two-sided pre-game quote (dropped): {(~ok).sum()}")
df = df[ok].copy()
df['P'] = (df.bid + df.ask) / 2
df['width'] = df.ask - df.bid
df['fee'] = [math.ceil(round(FEE_K * ORDER_C * p * (1 - p) * 100, 9)) / 100 / ORDER_C for p in df.P]
print(f"sanity: sum of home+away+tie mids  median={df.sum_mids.median():.3f}  IQR=({df.sum_mids.quantile(.25):.3f},{df.sum_mids.quantile(.75):.3f})")
df.to_csv(f'{KD}/kalshi_home_q1.csv', index=False)

def stats(d, fee=True):
    pnl = (d.y - d.P - (d.fee if fee else 0)) / d.P
    day = pd.DataFrame({'date': d.date, 'pnl': pnl}).groupby('date').pnl.agg(['sum', 'size'])
    se = pnl.std(ddof=1) / np.sqrt(len(pnl))
    return dict(games=len(d), WR=f"{d.y.mean():.2%}", avg_mid=f"{d.P.mean():.3f}", ties=f"{d.tie.mean():.1%}",
                avg_width=f"{d.width.mean()*100:.1f}c", PF=f"{pnl[pnl > 0].sum() / -pnl[pnl <= 0].sum():.3f}",
                exp_per_dollar=f"{pnl.mean():+.2%}", se=f"{se:.2%}", roc_day=f"{(day['sum'] / day['size']).mean():+.2%}",
                days=len(day), total=f"{pnl.sum():+.2f}")
out = []
for lg in ['NFL', 'NBA', 'NHL', 'ALL']:
    d = df if lg == 'ALL' else df[df.league == lg]
    if len(d) == 0: continue
    span = f"{d.date.min():%Y-%m-%d}..{d.date.max():%Y-%m-%d}"
    out.append(dict(league=lg, span=span, fee='maker', **stats(d)))
    out.append(dict(league=lg, span=span, fee='none', **stats(d, False)))
pd.set_option('display.width', 250); print(pd.DataFrame(out).to_string(index=False))
