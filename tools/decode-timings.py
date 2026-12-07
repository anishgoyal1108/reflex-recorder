"""Decode vkGetLatencyTimingsNV dumps (capture-timings.sh) into per-stage timings.

    decode-timings.py <label> <dump.bin> ...

Each dump is an array of VkLatencyTimingsFrameReportNV as the driver filled it in. Frames are merged across dumps by
presentID, keeping the most complete copy of each.
"""
import struct,sys,statistics as st
names=['input','simS','simE','rsubS','rsubE','presS','presE','drvS','drvE','osqS','osqE','gpuS','gpuE']
def load(files):
    F={}
    for fn in files:
        d=open(fn,'rb').read()
        for i in range(len(d)//128):
            v=struct.unpack_from('<14Q',d,i*128+16)
            if v[0]: 
                t=dict(zip(names,v[1:])); 
                # keep the most complete version of a frame
                if v[0] not in F or sum(1 for x in t.values() if x)>sum(1 for x in F[v[0]].values() if x): F[v[0]]=t
    return dict(sorted(F.items()))
def med(x): return st.median(x) if x else float('nan')
def summarize(tag,F):
    ids=list(F); rows=[]
    for k,i in enumerate(ids):
        t=F[i]
        if not all(t[n] for n in('simS','presE','drvS','gpuS','gpuE')): continue
        prev=F.get(i-1)
        dsim=(t['simS']-prev['simS'])/1000 if prev and prev['simS'] else None
        rows.append(dict(id=i,dsim=dsim,sim=(t['simE']-t['simS'])/1000,cpu=(t['presE']-t['simS'])/1000,
            sub2drv=(t['drvS']-t['presE'])/1000, drv=(t['drvE']-t['drvS'])/1000, q=(t['gpuS']-t['osqS'])/1000 if t['osqS'] else None,
            osq=(t['osqE']-t['osqS'])/1000 if t['osqS'] and t['osqE'] else None, gpu=(t['gpuE']-t['gpuS'])/1000, e2e=(t['gpuE']-t['simS'])/1000,
            gpuS=t['gpuS'],gpuE=t['gpuE'],simS=t['simS']))
    print(f"\n===== {tag}: {len(F)} frames in report, {len(rows)} complete, presentID {ids[0]}..{ids[-1]}")
    if not rows: return rows
    def line(name,sel):
        r=[x for x in rows if sel(x)]
        if not r: print(f"  {name}: none"); return
        g=lambda k:[x[k] for x in r if x[k] is not None]
        print(f"  {name} (n={len(r)}): median ms  simStart->presentEnd(CPU)={med(g('cpu')):.1f}  presentEnd->driverStart={med(g('sub2drv')):.1f}  gpuRenderStart->End={med(g('gpu')):.1f}  osRenderQueue={med(g('osq')):.1f}  simStart->gpuEnd={med(g('e2e')):.1f}  simStart gap={med(g('dsim')):.1f}")
    line('all frames',lambda x:True)
    line('frames started normally (gap<40ms)',lambda x:x['dsim'] is not None and x['dsim']<40)
    line('frames started after a long sleep (gap>=40ms)',lambda x:x['dsim'] is not None and x['dsim']>=40)
    # GPU overlap: how many earlier frames are still unfinished on the GPU when this frame's GPU work starts
    depth=[]
    for k,x in enumerate(rows):
        depth.append(sum(1 for y in rows[max(0,k-8):k] if y['gpuE']>x['gpuS']))
    print(f"  frames still unfinished on the GPU when a frame's GPU work starts: median={med(depth)} max={max(depth)}  distribution={ {d:depth.count(d) for d in sorted(set(depth))} }")
    gpu=sorted(x['gpu'] for x in rows)
    print(f"  gpuRenderStart->End percentiles ms: p10={gpu[len(gpu)//10]:.1f} p50={gpu[len(gpu)//2]:.1f} p90={gpu[len(gpu)*9//10]:.1f} max={gpu[-1]:.1f}")
    # true GPU cadence: gaps between consecutive gpuRenderEnd
    ge=sorted(x['gpuE'] for x in rows); gg=[(b-a)/1000 for a,b in zip(ge,ge[1:]) if (b-a)<2e6]
    print(f"  gap between consecutive gpuRenderEnd: median={med(gg):.1f} ms  p90={sorted(gg)[len(gg)*9//10]:.1f}  max={max(gg):.1f}")
    return rows
if __name__=='__main__':
    tag=sys.argv[1]; rows=summarize(tag,load(sys.argv[2:]))
    if '--table' in sys.argv or True:
        F=load(sys.argv[2:]); ids=list(F)[-34:]; b=F[ids[0]]['simS']
        print("  last frames, absolute ms from first shown simStart:  id | simS presE | drvS gpuS gpuE | gpu(ms)")
        for i in ids:
            t=F[i]; f=lambda k:(f"{(t[k]-b)/1000:8.1f}" if t[k] else "       -")
            print(f"   {i} | {f('simS')} {f('presE')} | {f('drvS')} {f('gpuS')} {f('gpuE')} | {((t['gpuE']-t['gpuS'])/1000 if t['gpuE'] and t['gpuS'] else float('nan')):6.1f}")
