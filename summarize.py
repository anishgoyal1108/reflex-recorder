"""Turn one chunk of `perf script` output into 10-second TSV lines.

    perf script -i chunk.data -F comm,tid,time,event,trace | summarize.py <pid> <process start, epoch seconds> >> session.tsv

Input lines look like
    <comm> <tid> <seconds.micros>: probe_winevulkan:<event>: (<address>) key=value ...
with the events reflex-recorder.sh defines: lsleep, wsem, wsemret__return, marker, presentid, submit2, submit2khr, sleepmode.
A Reflex sleep is a vkLatencySleepNV call followed within 0.5 ms by a vkWaitSemaphores; its length is
the time until that wait returns. Sleeps of 60 ms or more are "long"; their count for the whole chunk goes to the file
named by REFLEX_LONG_FILE, which the recorder uses to notice a stall starting. Columns are described in the README.
"""
import re,sys,collections,time,os
P=sys.argv[1]; start=float(sys.argv[2])   # main tid, process start (epoch)
off=time.time()-time.clock_gettime(time.CLOCK_MONOTONIC)   # perf records with -k CLOCK_MONOTONIC; uptime would add suspend time
ev=re.compile(r'^\s*(.+?)\s+(\d+)\s+(\d+\.\d+):\s+probe_winevulkan:(\w+):\s*\([^)]*\)\s*(.*)$')
B=10
def nb(): return dict(sub=0,sub0=0,subcur=0,suboth=0,q=collections.defaultdict(lambda:[0,0]),m0=0,fid=0,n=0,slept=0.0,h=collections.Counter(),pres=0,g40=0,chain=collections.Counter(),pidn=0,piddelta=collections.Counter(),modes=[])
bk=collections.defaultdict(nb); t_in=None; last_ls=None; pp=None; lastfid=0
for l in sys.stdin:
    m=ev.match(l)
    if not m: continue
    tid,t,e,rest=m.group(2),float(m.group(3)),m.group(4),m.group(5)
    b=bk[int(t//B)]
    kv=dict(x.split('=',1) for x in rest.split() if '=' in x)
    if e=='marker':
        if kv.get('m')=='0': b['m0']+=1; lastfid=int(kv['pid']); b['fid']=lastfid
    elif e=='lsleep': last_ls=t
    elif e=='wsem':
        if last_ls is not None and t-last_ls<0.0005: t_in=t
    elif e=='wsemret__return':
        if t_in is not None:
            d=(t-t_in)*1000; t_in=None; b['n']+=1; b['slept']+=d
            b['h']['a' if d<1 else 'b' if d<12 else 'c' if d<40 else 'd' if d<60 else 'e' if d<110 else 'f']+=1
    elif e=='presentid':
        b['pres']+=1
        if pp is not None and (t-pp)>=0.040: b['g40']+=1
        pp=t
        ss=[int(kv.get(k,0)) for k in('s1','s2','s3')]; ids=[int(kv.get(k,0)) for k in('id1','id2','id3')]
        b['chain']['+'.join(str(s-1000000000) for s in ss if s)]+=1
        for s,i in zip(ss,ids):
            if s in(1000294000,1000479000): b['pidn']+=1; b['piddelta'][i-lastfid]+=1
    elif e.startswith('submit2'):
        i=int(kv.get('id1',0)); b['sub']+=1; q=b['q'][tid]; q[1]+=1
        if kv.get('s1')!='1000505005' or i==0: b['sub0']+=1; q[0]+=1
        elif -3<=i-lastfid<=1: b['subcur']+=1
        else: b['suboth']+=1
    elif e=='sleepmode': b['modes'].append(f"{kv.get('mode')}/{kv.get('boost')}/{kv.get('minint')}us")
for k in sorted(bk):
    b=bk[k]; w=k*B+off
    print('\t'.join(map(str,[time.strftime('%H:%M:%S',time.localtime(w)), int(w-start), b['m0'], b['fid'], b['n'], f"{b['slept']/(B*10):.1f}",
        b['h']['a'],b['h']['b'],b['h']['c'],b['h']['d'],b['h']['e'],b['h']['f'], b['pres'], b['g40'],
        ','.join(f"{c}:{n}" for c,n in b['chain'].most_common(3)) or '-', b['pidn'], ','.join(f"{d}:{n}" for d,n in b['piddelta'].most_common(3)) or '-', ' '.join(collections.Counter(b['modes']).keys()) or '-', b['sub'], b['sub0'], b['subcur'], b['suboth'], ' '.join(f"{t}:{z}/{n}" for t,(z,n) in sorted(b['q'].items())) or '-'])))

if os.environ.get('REFLEX_LONG_FILE'):
    open(os.environ['REFLEX_LONG_FILE'],'w').write(str(sum(b['h']['e']+b['h']['f'] for b in bk.values())))
