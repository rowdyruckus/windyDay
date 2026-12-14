"""Kalshi-style backtest: buy YES on "home team wins Q1/P1" (tie = NO) as a resting maker order filled at the mid.
No historical Kalshi prices exist here, so the mid is modeled as a FAIR price, fit walk-forward (prior seasons only):
  NFL/NBA: logistic P(home wins 1Q outright | closing full-game spread)
  NHL:     no odds in data -> prior seasons' home 1P win rate (no team strength)
Fee: Kalshi maker fee ceil(0.0175 * C * P * (1-P)) per order, C=100-contract orders. Stake $1 per game (1/P contracts).
Reuses the validated per-sport scripts for game/score data.
Usage: python backtest.py <data_root>   (creates <data_root>/nfl and uses <data_root>/{nba,nhl}; downloads if missing)
"""
import os, sys, io, runpy, contextlib, math
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else 'data')
FEE_K, ORDER_C, MIN_TRAIN = 0.0175, 100, 3

def load(script, cwd, argv):
    os.makedirs(cwd, exist_ok=True); old = os.getcwd(); os.chdir(cwd); sys.argv = argv
    try:
        with contextlib.redirect_stdout(io.StringIO()): return runpy.run_path(os.path.join(HERE, '..', script))
    finally: os.chdir(old)

nfl = load('nfl_q1_home/backtest.py', f'{ROOT}/nfl', ['x'])['df'].rename(columns={'spread_line': 'spread'})
nba = load('home_q1_nba_nhl/backtest.py', ROOT, ['x', ROOT])
nhl = nba['nhl'].rename(columns={'p1m': 'q1m'}); nba = nba['nba'].rename(columns={'home_team_spread': 'spread'})
nfl = nfl[['season', 'date', 'q1m', 'spread']]; nba = nba[['season', 'date', 'q1m', 'spread']].dropna(subset=['spread'])
nhl = nhl[['season', 'date', 'q1m']].assign(spread=np.nan)

def logit_fit(x, y, iters=50):
    X = np.column_stack([np.ones_like(x), x]); b = np.zeros(2)
    for _ in range(iters):   # Newton-Raphson
        p = 1 / (1 + np.exp(-X @ b)); W = p * (1 - p)
        step = np.linalg.solve(X.T @ (X * W[:, None]), X.T @ (y - p)); b += step
        if np.abs(step).max() < 1e-10: break
    return b

def price(d, use_spread):
    d = d.copy(); d['y'] = (d.q1m > 0).astype(float); d['P'] = np.nan
    seasons = sorted(d.season.unique())
    for s in seasons[MIN_TRAIN:]:
        tr, te = d.season < s, d.season == s
        if use_spread:
            b = logit_fit(d.loc[tr, 'spread'].values, d.loc[tr, 'y'].values)
            d.loc[te, 'P'] = 1 / (1 + np.exp(-(b[0] + b[1] * d.loc[te, 'spread'])))
        else:
            d.loc[te, 'P'] = d.loc[tr, 'y'].mean()
    d = d.dropna(subset=['P'])
    d['P'] = (d.P * 100).round().clip(1, 99) / 100          # Kalshi trades in whole cents
    d['fee'] = [math.ceil(round(FEE_K * ORDER_C * p * (1 - p) * 100, 9)) / 100 / ORDER_C for p in d.P]  # $/contract
    return d

def stats(d, fee=True):
    f = d.fee if fee else 0
    pnl = (d.y - d.P - f) / d.P                              # $1 stake -> 1/P contracts
    w, l = pnl > 0, pnl <= 0
    day = pd.DataFrame({'date': d.date, 'pnl': pnl}).groupby('date').pnl.agg(['sum', 'size'])
    return dict(bets=len(d), WR=d.y.mean(), avg_price=d.P.mean(), PF=pnl[w].sum() / -pnl[l].sum(),
                exp_per_dollar=pnl.mean(), roc_day=(day['sum'] / day['size']).mean(), days=len(day),
                total=pnl.sum())

books = {'NFL': price(nfl, True), 'NBA': price(nba, True), 'NHL': price(nhl, False)}
# calibration check: if the model is fair, avg price ~= realized win rate (out of sample)
rows = []
for era, lo in [('all', 0), ('2015+', 2015), ('2020+', 2020)]:
    allg = []
    for lg, d in books.items():
        dd = d[d.season >= lo]; allg.append(dd)
        rows.append(dict(league=lg, era=f"{dd.season.min()}-{dd.season.max()}", fee='maker', **stats(dd)))
        rows.append(dict(league=lg, era=f"{dd.season.min()}-{dd.season.max()}", fee='none', **stats(dd, False)))
    a = pd.concat(allg)
    rows.append(dict(league='ALL 3', era=era, fee='maker', **stats(a)))
    rows.append(dict(league='ALL 3', era=era, fee='none', **stats(a, False)))
r = pd.DataFrame(rows)
for c in ['WR', 'avg_price', 'exp_per_dollar', 'roc_day']: r[c] = (r[c] * 100).map('{:+.2f}%'.format if c in ('exp_per_dollar', 'roc_day') else '{:.2f}%'.format)
r['PF'] = r.PF.map('{:.3f}'.format); r['total'] = r.total.map('{:+.1f}'.format)
pd.set_option('display.width', 250); print(r.to_string(index=False))
print('\navg maker fee as % of $ risked:', {k: f"{(d.fee / d.P).mean():.3%}" for k, d in books.items()})
