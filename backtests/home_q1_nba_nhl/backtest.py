"""Backtest: bet the HOME team in the 1st quarter (NBA) / 1st period (NHL).
Data: sportsdataverse (ESPN NBA schedules w/ quarter linescores + pbp pregame spread;
NHL schedules + full play-by-play). No historical 1Q/1P odds exist in this data, so bets are
priced at flat -110. The NBA '~25% of game spread' 1Q line is a derived proxy, not a real line.
NHL has no odds at all in this data, so no favorite/underdog split or derived line is possible.
Usage: pip install pandas pyarrow && python backtest.py [data_dir]   (downloads ~1.2GB)
"""
import os, sys, re, glob, subprocess, datetime
import numpy as np, pandas as pd

D = sys.argv[1] if len(sys.argv) > 1 else 'data'
B = 'https://github.com/sportsdataverse/sportsdataverse-data/releases/download'
SRC = {'nba/sched': 'espn_nba_schedules/nba_schedule', 'nba/pbp': 'espn_nba_pbp/play_by_play',
       'nhl/sched': 'nhl_schedules/nhl_schedule', 'nhl/pbp': 'nhl_pbp_full/play_by_play'}
for lg in ('nba', 'nhl'): os.makedirs(f'{D}/{lg}', exist_ok=True)
for y in range(2002, datetime.date.today().year + 2):
    for k, u in SRC.items():
        p = f'{D}/{k}_{y}.parquet'
        if not os.path.exists(p):
            if subprocess.run(['curl', '-sSfL', '-o', p, f'{B}/{u}_{y}.parquet'], capture_output=True).returncode:
                if os.path.exists(p): os.remove(p)

WIN = 100 / 110  # -110: risk 1u to win 0.909u
def settle(m):   # m = home margin vs line: >0 win, <0 loss, 0 push
    return np.where(m > 0, WIN, np.where(m < 0, -1.0, 0.0))

def stats(d, pnl):
    d = d.assign(pnl=pnl)
    w, l, p = (d.pnl > 0).sum(), (d.pnl < 0).sum(), (d.pnl == 0).sum()
    gw, gl = d.pnl[d.pnl > 0].sum(), -d.pnl[d.pnl < 0].sum()
    day = d.groupby('date').pnl.agg(['sum', 'size'])
    return dict(bets=len(d), W=w, L=l, P=p, WR=w / (w + l), PF=gw / gl, exp_u=d.pnl.mean(),
                units=d.pnl.sum(), roc_day=(day['sum'] / day['size']).mean(), days=len(day))

def show(rows):
    r = pd.DataFrame(rows)
    for c in ['WR', 'roc_day']: r[c] = (r[c] * 100).map('{:.2f}%'.format)
    r['PF'] = r.PF.map('{:.3f}'.format); r['exp_u'] = r.exp_u.map('{:+.4f}'.format); r['units'] = r.units.map('{:+.1f}'.format)
    print(r.to_string(index=False))

def outcome_line(lab, m):
    print(f"{lab}: home win {np.mean(m>0):.2%}  tie {np.mean(m==0):.2%}  loss {np.mean(m<0):.2%}  "
          f"avg margin {m.mean():+.3f}  n={len(m)}")

pd.set_option('display.width', 250)
# ---------------------------------------------------------------- NBA
num = re.compile(r"'value':\s*([-\d.]+)")
def ls(s): return [float(x) for x in num.findall(s)] if isinstance(s, str) else []
def sched(f):   # quarter linescores only exist in 2020+ files
    cols = ['game_id', 'season', 'neutral_site', 'status_type_completed', 'date', 'home_score', 'away_score']
    have = pq.read_schema(f).names
    return pd.read_parquet(f, columns=cols + [c for c in ('home_linescores', 'away_linescores') if c in have])
import pyarrow.parquet as pq
nba = pd.concat([sched(f) for f in sorted(glob.glob(f'{D}/nba/sched_*.parquet'))]).drop_duplicates('game_id')
nba = nba[nba.status_type_completed == True].copy()
# 1Q + final score from pbp: score on the LAST play (by play order) of period 1 / of the game (scores get corrected mid-game)
pb = []
for f in sorted(glob.glob(f'{D}/nba/pbp_*.parquet')):
    p = pd.read_parquet(f, columns=['game_id', 'game_play_number', 'period_number', 'home_score', 'away_score',
                                    'home_team_spread', 'game_spread_available']).sort_values(['game_id', 'game_play_number'])
    q1 = p[p.period_number == 1].groupby('game_id')[['home_score', 'away_score']].last().add_prefix('q1_')
    fin = p.groupby('game_id')[['home_score', 'away_score']].last().add_prefix('pfin_')
    s = p[p.game_spread_available].groupby('game_id').home_team_spread.first()
    pb.append(q1.join(fin).join(s))
pb = pd.concat(pb).reset_index().drop_duplicates('game_id')
nba = nba.merge(pb, on='game_id', how='inner')
hl, al = nba.home_linescores.map(ls), nba.away_linescores.map(ls)
has_ls = (hl.map(len) >= 4) & (al.map(len) >= 4)
ls_q1_bad = has_ls & ((hl.map(lambda x: x[0] if x else -1) != nba.q1_home_score) | (al.map(lambda x: x[0] if x else -1) != nba.q1_away_score))
fin_bad = (nba.pfin_home_score != nba.home_score) | (nba.pfin_away_score != nba.away_score)
neu = nba.neutral_site.astype(bool)
print(f"NBA merged={len(nba)}  pbp final != official final: {fin_bad.sum()}  "
      f"pbp 1Q != ESPN linescore 1Q (2020+, {has_ls.sum()} checked): {ls_q1_bad.sum()}  neutral: {neu.sum()}")
nba = nba[~fin_bad & ~ls_q1_bad & ~neu].copy()
nba['q1m'] = nba.q1_home_score - nba.q1_away_score
# ESPN date is UTC; shift to US Eastern so a night's slate is one betting day
nba['date'] = pd.to_datetime(nba.date, utc=True).dt.tz_convert('America/New_York').dt.tz_localize(None).dt.normalize()
print(f"NBA usable games={len(nba)} seasons {nba.season.min()}-{nba.season.max()}; with pregame spread={nba.home_team_spread.notna().sum()} "
      f"(seasons {nba.dropna(subset=['home_team_spread']).season.min()}-{nba.season.max()})")
# derived 1Q line = k * game spread, rounded to 0.5 (home favored -> home must win 1Q by > line).
# Books use roughly 25-30%; this data's empirical slope of 1Q margin on spread is ~0.32.
for k in (0.25, 0.30): nba[f'q1_line_{k}'] = np.round(nba.home_team_spread * k * 2) / 2

rows = []
eras = lambda d, lo: {f'{lo}-{d.season.max()} all': d, f'2015-{d.season.max()}': d[d.season >= 2015], f'2020-{d.season.max()}': d[d.season >= 2020]}
for en, d in eras(nba, nba.season.min()).items():
    rows.append(dict(bet='NBA 1Q ML (tie=push) @-110', era=en, **stats(d, settle(d.q1m))))
sp = nba.dropna(subset=['home_team_spread'])
for k in (0.25, 0.30):
    for en, d in eras(sp, sp.season.min()).items():
        rows.append(dict(bet=f'NBA 1Q spread {k:.0%} of game line @-110', era=en, **stats(d, settle(d.q1m - d[f'q1_line_{k}']))))
show(rows)
outcome_line('NBA 1Q', nba.q1m)
for lab, m in [('home fav', sp.home_team_spread > 0), ('home dog', sp.home_team_spread < 0)]:
    d = sp[m]; s = stats(d, settle(d.q1m))
    print(f"  NBA 1Q ML {lab}: n={s['bets']} WR={s['WR']:.2%} PF={s['PF']:.3f} exp={s['exp_u']:+.4f}")

# ---------------------------------------------------------------- NHL
sch = pd.concat([pd.read_parquet(f, columns=['game_id', 'season', 'game_type', 'game_date', 'home_score', 'away_score', 'game_state', 'venue'])
                 for f in sorted(glob.glob(f'{D}/nhl/sched_*.parquet'))]).drop_duplicates('game_id')
sch = sch[sch.game_type.isin(['R', 'P']) & sch.game_state.isin(['OFF', 'FINAL'])].copy()
g = []
for f in sorted(glob.glob(f'{D}/nhl/pbp_*.parquet')):
    p = pd.read_parquet(f, columns=['game_id', 'event_type', 'event_team_type', 'period', 'period_type'])
    goals = p[(p.event_type == 'GOAL') & (p.period_type != 'SHOOTOUT')]
    t = goals.assign(h=goals.event_team_type == 'home', a=goals.event_team_type == 'away', p1=goals.period == 1)
    agg = t.groupby('game_id').apply(lambda x: pd.Series({'h1': (x.h & x.p1).sum(), 'a1': (x.a & x.p1).sum(),
                                                          'hg': x.h.sum(), 'ag': x.a.sum()}), include_groups=False)
    maxp = p.groupby('game_id').agg(maxper=('period', 'max'), so=('period_type', lambda s: (s == 'SHOOTOUT').any()))
    g.append(maxp.join(agg).fillna(0))
g = pd.concat(g).reset_index()
nhl = sch.merge(g, on='game_id', how='inner')
# validation: non-shootout games -> pbp goal totals must equal official final
chk = nhl[~nhl.so.astype(bool)]
bad = chk[(chk.hg != chk.home_score) | (chk.ag != chk.away_score)]
# venues hosting <10 games in the dataset = international / outdoor / neutral -> drop
vc = nhl.venue.value_counts(); neutral = nhl.venue.map(vc) < 10
print(f"\nNHL merged={len(nhl)}  pbp-vs-final mismatches dropped={len(bad)}  rare-venue (neutral/outdoor) dropped={(neutral & ~nhl.game_id.isin(bad.game_id)).sum()}")
nhl = nhl[~nhl.game_id.isin(bad.game_id) & ~neutral].copy()
nhl['p1m'] = nhl.h1 - nhl.a1
nhl['date'] = pd.to_datetime(nhl.game_date)
print(f"NHL usable games={len(nhl)} seasons {nhl.season.min()}-{nhl.season.max()}")
rows = [dict(bet='NHL 1P ML (tie=push) @-110', era=en, **stats(d, settle(d.p1m))) for en, d in eras(nhl, nhl.season.min()).items()]
show(rows)
outcome_line('NHL 1P', nhl.p1m)
