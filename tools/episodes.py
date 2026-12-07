"""List stall episodes in session logs, and what the game was doing in the minute before each.

    episodes.py reflex-onset-<launch time>.tsv ...

An episode is a run of 10-second lines with 3 or more long sleeps (60 ms or more), with gaps of up to 90 s bridged.
Each line before it is labelled idle, hidden, menu, play+FG or play(noFG) from its frame, present and sleep-mode counts.
"""
import csv,sys
def load(f):
    R=[]
    for r in list(csv.reader(open(f),delimiter='\t'))[1:]:
        try:
            age=int(r[1])
            R.append(dict(w=r[0],age=age,fr=int(r[2]),fid=int(r[3]),pct=float(r[5]),L=int(r[10])+int(r[11]),pres=int(r[12]),g=int(r[13]),modes=r[17],sub=int(r[18]) if len(r)>18 else 0,oth=int(r[21]) if len(r)>21 else 0))
        except Exception: pass
    return R
def kind(r):
    if r['fr']<30: return 'idle'
    if r['pres']==0: return 'hidden'
    if r['modes']!='-': return 'menu'
    ratio=r['pres']/max(r['fr'],1)
    return 'play+FG' if ratio>1.6 else 'play(noFG)'
for f in sys.argv[1:]:
    R=load(f)
    if not R: continue
    a0=min(r['age'] for r in R if r['age']>=0) if any(r['age']>=0 for r in R) else R[0]['age']
    ep=[];cur=None
    for i,r in enumerate(R):
        if r['L']>=3:
            if cur and i-cur[1]<=9: cur[1]=i
            else: cur=[i,i]; ep.append(cur)
    tot=sum(r['L'] for r in R)
    print(f"\n== {f}: {R[0]['w']}..{R[-1]['w']} ({(R[-1]['age']-R[0]['age'])/60:.0f} min), long sleeps total={tot}, episodes={len(ep)}")
    for s,e in ep:
        n=sum(R[i]['L'] for i in range(s,e+1))
        before=[kind(R[i]) for i in range(max(0,s-6),s)]
        bs=[]
        for k in before:
            if not bs or bs[-1][0]!=k: bs.append([k,1])
            else: bs[-1][1]+=1
        after=[kind(R[i]) for i in range(e+1,min(len(R),e+4))]
        peak=max(R[i]['pct'] for i in range(s,e+1))
        print(f"   {R[s]['w']} +{(R[s]['age']-R[0]['age'])/60:5.1f}min frame={R[s]['fid']:>8}: {n:4d} long sleeps over {(e-s+1)*10:4d}s, peak {peak:4.0f}% asleep | previous 60s: {' > '.join(f'{k}x{c}' for k,c in bs)} | then: {','.join(after) or 'END'}")
