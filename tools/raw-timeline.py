"""Rebuild the frame-by-frame timeline before a stall onset from one of the recorder's raw captures.

    raw-timeline.py reflex-onset-<launch time>-raw-<time>.txt.gz [episode number] [detail]

Prints the frames leading up to the chosen long-sleep episode (default 0, the first). A third argument of any value
adds the present gaps before the onset and every sleep, sim start and present around it.
"""
import gzip,re,sys,collections,time
ev=re.compile(r'^\s*(.+?)\s+(\d+)\s+(\d+\.\d+):\s+probe_winevulkan:(\w+):\s*\([^)]*\)\s*(.*)$')
MAIN=None
E=[]
for l in gzip.open(sys.argv[1],'rt',errors='replace'):
    m=ev.match(l)
    if not m: continue
    comm,tid,t,e,rest=m.group(1),int(m.group(2)),float(m.group(3)),m.group(4),m.group(5)
    kv=dict(x.split('=',1) for x in rest.split() if '=' in x)
    E.append((t,comm,tid,e,kv))
E.sort(key=lambda x:x[0])
t0=E[0][0]
off=time.time()-time.clock_gettime(time.CLOCK_MONOTONIC)
wall=lambda t: time.strftime('%H:%M:%S',time.localtime(t+off))+('%.3f'%(t%1))[1:]
print(f"events={len(E)} span={E[-1][0]-t0:.1f}s  {wall(t0)} .. {wall(E[-1][0])}")
# frames
F=collections.OrderedDict(); ls=None; pres=[]; subs=[]; modes=[]
cur=None
for t,comm,tid,e,kv in E:
    if e=='lsleep': ls=t
    elif e=='marker':
        m=int(kv['m']); i=int(kv['pid'])
        f=F.setdefault(i,dict(id=i,m={}))
        f['m'].setdefault(m,t)
        f['m'][('last',m)]=t
        if m==0:
            f['ls']=ls; f['sim']=t; ls=None
    elif e=='presentid': pres.append(t)
    elif e.startswith('submit2'): subs.append(t)
    elif e=='sleepmode': modes.append((t,kv))
ids=[i for i in F if 'sim' in F[i]]
rows=[]
import bisect
for k,i in enumerate(ids):
    f=F[i]; p=F[ids[k-1]] if k else None
    sl=(f['sim']-f['ls'])*1000 if f.get('ls') else None
    d=(f['sim']-p['sim'])*1000 if p else None
    m=f['m']
    g=lambda a,b:((m[b]-m[a])*1000 if a in m and b in m else None)
    nxt=F[ids[k+1]]['sim'] if k+1<len(ids) else f['sim']+0.02
    a=bisect.bisect_left(pres,f['sim']); b=bisect.bisect_left(pres,nxt)
    sa=bisect.bisect_left(subs,f['sim']); sb=bisect.bisect_left(subs,nxt)
    rows.append(dict(id=i,t=f['sim'],dsim=d,sleep=sl,cpu=g(0,3),sim=g(0,1),rs=g(2,3),ps=g(0,4),npres=b-a,nsub=sb-sa))
long=[k for k,r in enumerate(rows) if r['sleep'] and r['sleep']>=40]
print(f"frames={len(rows)} long sleeps={len(long)}; first at {wall(rows[long[0]]['t']) if long else '-'}")
# presents: gaps
pg=[(pres[j],(pres[j+1]-pres[j])*1000) for j in range(len(pres)-1)]
def show(k0,before=45,after=12):
    print("   wall            frameID    dSim  sleep  sim  sim->rsubEnd  presents submits   (ms)")
    for k in range(max(0,k0-before),min(len(rows),k0+after)):
        r=rows[k]; f=lambda v,w=6:(f"{v:{w}.1f}" if v is not None else ' '*(w-1)+'-')
        flag=' <== long sleep' if r['sleep'] and r['sleep']>=40 else (' <-- slow frame' if r['dsim'] and r['dsim']>=20 else '')
        print(f"   {wall(r['t'])} {r['id']:>8} {f(r['dsim'])} {f(r['sleep'])} {f(r['sim'],5)} {f(r['cpu'],8)}      {r['npres']:3d}    {r['nsub']:4d}{flag}")
# episodes of long sleeps separated by >=3 s
eps=[];c=None
for k in long:
    if c and rows[k]['t']-rows[c[-1]]['t']<3: c.append(k)
    else: c=[k]; eps.append(c)
print(f"long-sleep episodes: {[(wall(rows[c[0]]['t']),len(c)) for c in eps]}")
which=int(sys.argv[2]) if len(sys.argv)>2 else 0
if eps:
    c=eps[which]; print(f"\n--- lead-up to episode {which} (first long sleep at {wall(rows[c[0]]['t'])}) ---"); show(c[0])
    # stats of the 5 s before
    k0=c[0]; pre=[r for r in rows[:k0] if rows[k0]['t']-r['t']<=5]
    ds=sorted(r['dsim'] for r in pre if r['dsim']); 
    print(f"   5 s before: frames={len(pre)} dSim median={ds[len(ds)//2]:.1f} p99={ds[int(len(ds)*.99)]:.1f} max={ds[-1]:.1f} ms; sleepmode calls in 10 s before: {sum(1 for t,_ in modes if 0<=rows[k0]['t']-t<=10)}; max present gap in 5 s before: {max((g for t,g in pg if 0<=rows[k0]['t']-t<=5),default=0):.1f} ms")

def around(tc,label,pre=0.32,post=0.14):
    print(f"\n--- every event class near {label} (ms relative to the first long sleep's start) ---")
    # find lsleep start for that frame
    out=[]
    for t,comm,tid,e,kv in E:
        if tc-pre<=t<=tc+post:
            if e=='presentid': out.append((t,'PRESENT',comm,tid,''))
            elif e=='marker' and kv['m'] in('0','4','10','8'): out.append((t,{'0':'sim_start','4':'present_start_marker','10':'oob_present_marker','8':'oob_rendersubmit'}[kv['m']],comm,tid,kv['pid']))
            elif e=='lsleep': out.append((t,'latency_sleep_call',comm,tid,kv.get('val','')))
            elif e=='sleepmode': out.append((t,'SLEEPMODE',comm,tid,str(kv)))
    return out
if eps and len(sys.argv)>3:
    c=eps[which]; k0=c[0]; ts=F[rows[k0]['id']]['ls']
    # present gaps >12ms in the 10 s before
    print("\npresent gaps >= 12 ms in the 10 s before the first long sleep (ms before it : gap ms):")
    print("  ", [(round((ts-t)*1000), round(g,1)) for t,g in pg if 0<=ts-t<=10 and g>=12][-25:])
    # per-thread present counts
    thr=collections.Counter((comm,tid) for t,comm,tid,e,kv in E if e=='presentid' and ts-2<=t<=ts)
    print("   presenting threads in the 2 s before:", dict(thr))
    last=None
    print("\n   ms    event")
    for t,what,comm,tid,x in around(ts,'first long sleep',0.060,0.115):
        if what in('sim_start','latency_sleep_call','PRESENT','SLEEPMODE','oob_present_marker'):
            print(f"  {(t-ts)*1000:7.2f}  {what:22s} {x if what!='PRESENT' else ''} {'['+comm+']' if what=='PRESENT' else ''}")
