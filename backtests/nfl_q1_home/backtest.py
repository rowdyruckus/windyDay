"""Backtest: bet the HOME team in the NFL 1st quarter (1999-present).
Data: nflverse schedules (closing full-game lines) + play-by-play (1Q scores).
No historical 1Q odds exist in free data, so 1Q bets are priced at flat -110;
the '~25% of game line' 1Q spread is a derived proxy, not a real closing line.
Usage: pip install pandas pyarrow && python backtest.py   (downloads ~480MB to ./data)
"""
import os, subprocess
os.makedirs('data',exist_ok=True)
BASE='https://github.com/nflverse/nflverse-data/releases/download'
def fetch(url,path):
    if not os.path.exists(path): subprocess.run(['curl','-sSfL','-o',path,url],check=True)
fetch(f'{BASE}/schedules/games.csv','data/games.csv')
import datetime
for y in range(1999, datetime.date.today().year+1):
    try: fetch(f'{BASE}/pbp/play_by_play_{y}.parquet',f'data/pbp_{y}.parquet')
    except subprocess.CalledProcessError: print('no pbp for',y)
import pandas as pd, glob
rows=[]
for f in sorted(glob.glob('data/pbp_*.parquet')):
    d=pd.read_parquet(f,columns=['game_id','qtr','total_home_score','total_away_score'])
    q1=d[d.qtr==1].groupby('game_id')[['total_home_score','total_away_score']].max().add_prefix('q1_')
    fin=d.groupby('game_id')[['total_home_score','total_away_score']].max().add_prefix('fin_')
    rows.append(q1.join(fin,how='right'))
out=pd.concat(rows).reset_index()
q=out

import numpy as np
g=pd.read_csv('data/games.csv'); 
df=g.merge(q,on='game_id',how='inner')
# --- validation: pbp final scores must match schedule final scores
done=df.dropna(subset=['home_score'])
mism=done[(done.fin_total_home_score!=done.home_score)|(done.fin_total_away_score!=done.away_score)]
print(f"games merged={len(df)}  final-score mismatches={len(mism)}")
assert (df.q1_total_home_score<=df.fin_total_home_score).all()
df=df.drop(mism.index)  # corrupt pbp (2001-02 JAX home, 2011 DET@NO)
df=df[(df.location!='Neutral')].dropna(subset=['home_score']).copy()
print('after cleaning:',len(df),'games; seasons',df.season.min(),'-',df.season.max(),'; 2026 games:',(df.season==2026).sum())
df['q1m']=df.q1_total_home_score-df.q1_total_away_score   # home 1Q margin
df['date']=pd.to_datetime(df.gameday)
WIN=100/110  # -110: risk 1 to win 0.909

def settle(margin_vs_line):
    # >0 win, <0 loss, ==0 push
    return np.where(margin_vs_line>0,WIN,np.where(margin_vs_line<0,-1.0,0.0))

def stats(d,pnl):
    d=d.assign(pnl=pnl)
    w=(d.pnl>0).sum(); l=(d.pnl<0).sum(); p=(d.pnl==0).sum()
    gw=d.pnl[d.pnl>0].sum(); gl=-d.pnl[d.pnl<0].sum()
    day=d.groupby('date').agg(p=('pnl','sum'),n=('pnl','size'))
    roc=(day.p/day.n).mean()   # daily P&L / daily capital staked (1u per bet)
    return dict(bets=len(d),W=w,L=l,P=p,WR=w/(w+l),PF=gw/gl if gl else np.inf,
                exp_u=d.pnl.mean(),units=d.pnl.sum(),roc_day=roc,days=len(day))

# derived 1Q spread: ~25% of closing full-game spread, rounded to 0.5 (spread_line >0 = home favored)
df['q1_line']=(np.round(df.spread_line*0.25*2)/2)
bets={
 '1Q ML (tie=push) @-110':  lambda d: settle(d.q1m),
 '1Q -0.5 @-110 (tie=loss)':lambda d: settle(d.q1m-0.5),
 '1Q spread ~25% of game line @-110': lambda d: settle(d.q1m-d.q1_line),
}
eras={'1999-2026 all':df,'2015-2026':df[df.season>=2015],'2020-2026':df[df.season>=2020]}
res=[]
for bn,f in bets.items():
    for en,d in eras.items():
        dd=d.dropna(subset=['q1_line']) if 'spread' in bn else d
        res.append(dict(bet=bn,era=en,**stats(dd,f(dd))))
r=pd.DataFrame(res)
pd.set_option('display.width',250)
fmt=r.copy()
for c in ['WR','roc_day']: fmt[c]=(fmt[c]*100).map('{:.2f}%'.format)
fmt['PF']=fmt.PF.map('{:.3f}'.format); fmt['exp_u']=fmt.exp_u.map('{:+.4f}'.format); fmt['units']=fmt.units.map('{:+.1f}'.format)
print(fmt.to_string(index=False))
# raw outcome rates
o=df.q1m; print(f"\nHome 1Q: win {np.mean(o>0):.3%}  tie {np.mean(o==0):.3%}  loss {np.mean(o<0):.3%}  avg margin {o.mean():+.3f}  n={len(df)}")
# split by full-game favorite status (ML tie=push)
for lab,m in [('home fav',df.spread_line>0),('home dog',df.spread_line<0),('pick',df.spread_line==0)]:
    d=df[m]; s=stats(d,settle(d.q1m)); print(f"  ML {lab:9s} n={s['bets']:5d} WR={s['WR']:.2%} PF={s['PF']:.3f} exp={s['exp_u']:+.4f}")
