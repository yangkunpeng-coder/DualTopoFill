#!/usr/bin/env python3
"""TRSB v1.0 deterministic generator and independent exact rational oracle."""
import argparse,gzip,hashlib,heapq,json,math,random,struct
from fractions import Fraction as Q
from pathlib import Path
from collections import defaultdict,Counter
COUNTS={'S01':60,'S02':144,'S03':96,'S04':120,'S05':96,'S06':20000}
NAMES=dict(zip(COUNTS,['complexity','coverage','topology','scalability','computational','reliability']))
SEED=20261201

def encoded(v): return (json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)+'\n').encode()
def sha(b): return hashlib.sha256(b).hexdigest()
def rect(l,r,t,b,s=0): return [[l,t],[r,t],[r+s,b],[l+s,b]]
def poly(i,par,pts,label=None,op='PAINT'): return dict(id=i,parent_id=par,operation=op,class_id=(i if label is None else label) if op=='PAINT' else 0,points=pts)
def case(cid,s,f,w,h,ps,**meta): return dict(case_id=cid,suite=s,family=f,image_width=w,image_height=h,polygons=ps,total_vertex_count=sum(len(p['points']) for p in ps),expected_status='accept',parameters=meta)
def chain(n,w,h,margin=.125,step=1,shear=0,x=0,y=0,first=1,parent=None,span=None):
    b=w if span is None else span
    return [poly(first+i,parent if i==0 else first+i-1,rect(x+margin+i*step,x+b-margin-i*step,y,y+h,shear)) for i in range(n)]
def groups(p,k,w,h,span=4,shear=0,wide=False):
    out=[];g=(p+k-1)//k;block=w//g;assert block>=2
    for j in range(g):
        c=min(k,p-len(out));b=block-.25 if wide else min(span,block-.25)
        out.extend(chain(c,w,h,.125,1/(16*2**math.ceil(math.log2(c))),shear,j*block,first=len(out)+1,span=b))
    return out

def tree(n,kind,w,h,shear=0):
    par=[]
    for i in range(n):
        if i==0 or kind=='independent': p=None
        elif kind=='chain':p=i-1
        elif kind=='star':p=0
        elif kind=='balanced':p=(i-1)//2
        elif kind=='unbalanced':p=i-1 if i%4 else 0
        else:p=None if i%16==0 else (i//16)*16+(i%16-1)//2
        par.append(p)
    kids=defaultdict(list);sizes=[1]*n
    for i,p in enumerate(par):kids[p].append(i)
    for i in reversed(range(n)):
        if par[i] is not None:sizes[par[i]]+=sizes[i]
    unit=w//n;starts=[0]*n;stack=[];x=0
    for r in kids[None]:starts[r]=x;x+=sizes[r]*unit;stack.append(r)
    while stack:
        i=stack.pop();x=starts[i]+unit
        for ch in kids[i]:starts[ch]=x;x+=sizes[ch]*unit;stack.append(ch)
    return [poly(i+1,None if par[i] is None else par[i]+1,rect(starts[i]+.125,starts[i]+sizes[i]*unit-.125,0,h,shear)) for i in range(n)]

def coverage(p,w,h,rho,profile,tilt):
    b=round(rho*w/p);assert b*p==rho*w;s=.125*tilt
    if b==0:
        if profile==0:return chain(p,w,h,.015625,1/(64*p),s,1,span=.25)
        return [poly(i+1,None,rect(2*i+.03125,2*i+.25,0,h,s)) for i in range(p)]
    d=min(b-1,w-b-2,127) if profile else 0
    plus=[round(d*(p//2-1-i)/max(1,p//2-1)) for i in range(p//2)]
    widths=[b+a for a in plus]+[b-a for a in reversed(plus)];out=[]
    for i,bi in enumerate(widths):
        left=(w-bi)//2;eps=.125+i/(16*p);out.append(poly(i+1,i or None,rect(left+eps,left+bi-eps,0,h,s)))
    return out

def legacy(path):
    if path.is_dir():
        lines=[]
        for f in sorted(path.glob('S*/cases.jsonl.gz')):
            with gzip.open(f,'rb') as fp: lines.extend(x for x in fp if json.loads(x)['case_id'].startswith('D3-'))
        # Restore original NRCB order so regenerated gzip files are deterministic.
        order={ 'A':0,'B':1,'C':2,'D':3 }
        def legacy_order(x):
            c=json.loads(x);cid=c['case_id'];parts=cid.split('-');f=parts[1]
            if f=='A':return (0 if int(parts[2])<=1024 else 3,int(parts[2]),0,0)
            if f=='B':return (1,0 if parts[2]=='quarter' else int(parts[2]),0,0)
            if f=='C':return (2,int(parts[2]),0 if parts[3]=='zero' else 1,0 if parts[4]=='vertical' else 1)
            return (4,int(parts[2]),0 if parts[3]=='vertical' else 1,0)
        lines.sort(key=legacy_order)
    else:lines=path.read_bytes().splitlines()
    for line in lines:
        c=json.loads(line);cid=c['case_id'];f=cid[3]
        yield case(cid,{'A':'S01','B':'S02','C':'S05','D':'S01'}[f],'legacy_'+f,c['image_width'],c['image_height'],c['polygons'],source='NRCB_v1.1')

def performance():
    for v in range(4):
        for n in (8,16,24,32,48,64,96,128,192,256,512):
            h=(8,8,32,16)[v];w=8*n+8;s=.125 if v else 0
            if v==3:
                ps=[poly(1,None,rect(.125,w-.125,0,h))]
                for j in range(2):ps.extend(chain(n,w,h,.25,1,0,j*(4*n+2)+1,first=len(ps)+1,parent=1,span=4*n))
            else:ps=chain(n,w,h,.125,1,s)
            yield case(f'S01-{v}-{n:04d}','S01',['wide_vertical','wide_slanted','tall_slanted','two_branches'][v],w,h,ps,n=n,variant=v)
    for h in (32,128,512):
        for rho in (0,.125,.5,1,2,4,8,16,64,128):
            for pr in (0,1):
                for t in (0,1):
                    # At one-column coverage there is no width variation; offset profile by 1 column.
                    ps=coverage(256,2048,h,rho,pr,t)
                    if rho==.125 and pr:
                        for p in ps:
                            for pt in p['points']:pt[0]+=1
                    yield case(f'S02-{h}-{rho}-{pr}-{t}','S02','coverage_factorial',2048,h,ps,target_rho=rho,profile=pr,tilt=t)
    for rho in (0,.125,.25,.5,1,2,4,8,32,64):
        yield case(f'S02-extra-{rho}','S02','coverage_low_range',1024,64,coverage(128,1024,64,rho,1,1),target_rho=rho,profile=1,tilt=1)
    for p in (128,256):
        for k in (1,2,4,8,16,32,64,128):
            for wide in (False,True):
                w=4096;h=8
                yield case(f'S03-depth-{p}-{k}-{int(wide)}','S03','depth_variable_coverage' if wide else 'depth_fixed_coverage',w,h,groups(p,k,w,h,wide=wide),depth=k-1,wide=wide)
    for kind in ('independent','chain','star','balanced','unbalanced','mixed'):
        for n in (8,16,24,32,48,64,96,128):
            w=8*n;h=12
            ps=tree(n,kind,w,h)
            # For small n, mixed and balanced can coincide; shift mixed by 1/16 pixel.
            if kind=='mixed':
                for p in ps:
                    for pt in p['points']:pt[0]-=.0625
            yield case(f'S03-{kind}-{n}','S03','forest_'+kind,w,h,ps,structure=kind,n=n)
    for n in (32,64,96,128,160,192,224,256):
        for t in (0,1):yield case(f'S03-mix-{n}-{t}','S03','mixed_forest',8*n,24,tree(n,'mixed',8*n,24,.125*t),n=n,tilt=t)
    for n in (8,16,32,64,96,128,256,512,1024,2048):
        for k in (1,2,4,8):yield case(f'S04-P-{n}-{k}','S04','polygon_scale',8192,4,groups(n,k,8192,4,span=2,wide=k>=4),n=n,chain_length=k)
    for m in (2,4,8,16,32,48,64,96,128,256):
        for mode in range(4):
            ps=[];w=2048;h=32+8*(mode//2)
            for j in range(4):
                l=j*512+1;r=l+256+64*(mode//2);t=1;b=h-1
                top=[[l+(r-l)*i/m,t+(.125 if mode%2 and i%2 else 0)] for i in range(m+1)]
                bot=[[l+(r-l)*i/m,b-(.125 if mode%2 and i%2 else 0)] for i in reversed(range(m+1))]
                ps.append(poly(j+1,None,top+bot))
            yield case(f'S04-V-{m}-{mode}','S04','vertex_scale',w,h,ps,segments=m,mode=mode)
    for w,h in ((64,64),(128,128),(256,128),(256,256),(512,256),(512,512),(1024,512),(1024,1024),(2048,1024),(4096,2048)):
        for p in (1,4,16,32):yield case(f'S04-N-{w}-{h}-{p}','S04','raster_scale',w,h,chain(p,w,h,.125,1/(16*p),span=w//2),n=w*h,p=p)
    for n in (8,16,32,64,96,128,256):
        for mode in range(4):
            hh=(8,32,64,128)[mode]
            yield case(f'S05-A-{n}-{mode}','S05','active_edges',1024,128,groups(n,4,1024,hh,shear=.125),n=n,active_height=hh)
    for n in (8,16,32,64,96,128,256):
        for k in (1,2,4,8):yield case(f'S05-G-{n}-{k}','S05','event_distribution',2048,16,groups(n,k,2048,16,shear=.125),n=n,group_size=k)
    for n in (8,16,32,64,96,128,256):
        for mode in range(4):
            w=2048;h=64;ps=[]
            for j in range(n):
                x=j*(w//n);t=(j%8)*2 if mode==3 else 0;hh=h-t if mode!=3 else h-2*t
                s=.125 if mode==2 or (mode==1 and j%2) or mode==3 else 0
                ps.append(poly(j+1,None,rect(x+.125,x+min(4,w//n)-.125,t,t+hh,s)))
            yield case(f'S05-C-{n}-{mode}','S05','coherence',w,h,ps,n=n,mode=mode)

def reliability():
    rng=random.Random(SEED)
    for fam in range(5):
        for i in range(4000):
            w=rng.randrange(12,33);h=rng.randrange(12,33);x=rng.randrange(4)/8;y=rng.randrange(4)/8
            a=rng.randrange(4,w-3);b=rng.randrange(4,h-3);l=1+x;t=1+y;r=a+x;bot=b+y
            label=1+fam*4000+i;ps=[];status='accept';v=i%8
            if fam==0:
                pts=rect(l,r,t,bot)
                if v%4==1:pts=[[l,t],[r,t],[l,bot]]
                if v%4==2:pts=[[l,t],[r,t],[r,(t+bot)/2],[(l+r)/2,(t+bot)/2],[(l+r)/2,bot],[l,bot]]
                if v%4==3:pts=[[l,t],[r,t],[(l+r)/2,bot]]
                if v>=4:pts.reverse()
                ps=[poly(1,None,pts,label)]
            elif fam==1:
                n=2+i%5;ps=chain(n,w,h,.25,1/(8*2**math.ceil(math.log2(n))),.125 if i%2 else 0,x=.25,span=min(w-1,a+1))
                for j,p in enumerate(ps):
                    for pt in p['points']:pt[1]=j/8 if pt[1]==0 else h-j/8
                    if j%2 and i%3:p['operation']='HOLE';p['class_id']=0
                    else:p['class_id']=label+j
                if i%2:ps.reverse()
            elif fam==2:
                m=w//2+.5;yy=h//2+.5
                if v%4==0:ps=[poly(1,None,rect(.5,m,.5,h-.5),label),poly(2,None,rect(m,w-.5,.5,h-.5),label+1)]
                elif v%4==1:ps=[poly(1,None,rect(.5,w-.5,.5,yy),label),poly(2,None,rect(.5,w-.5,yy,h-.5),label+1)]
                elif v%4==2:ps=[poly(1,None,[[.5,.5],[m,yy],[.5,h-.5]],label),poly(2,None,[[w-.5,.5],[w-.5,h-.5],[m,yy]],label+1)]
                else:ps=[poly(1,None,rect(.5,w-.5,.5,h-.5),label),poly(2,1,rect(1.5,w-1.5,1.5 if i%2 else .5,yy),label+1,'HOLE' if i%2 else 'PAINT')]
                if v>=4:ps.reverse()
            elif fam==3:
                center=w//2+.5;z=math.ulp(center)*(1+i%8);yy=h//2+.5
                if v%4==0:ps=[poly(1,None,rect(center-z,center+z,1,h-1),label)]
                elif v%4==1:ps=[poly(1,None,[[1,yy-z],[w-1,yy+z],[w-1,yy+1],[1,yy+1]],label)]
                elif v%4==2:ps=[poly(1,None,rect(1,center+(-1 if i%2 else 1)*z,1,h-1,.125),label)]
                else:ps=[poly(1,None,[[center,yy],[center+z,yy+z],[center-z,yy+z]],label)]
                if v>=4:ps[0]['points'].reverse()
            else:
                status='reject';ps=[poly(1,None,rect(l,r,t,bot),label)]
                if v==0:ps[0]['parent_id']=99
                elif v==1:ps[0]['operation']='HOLE';ps[0]['class_id']=0;ps[0]['id']=label
                elif v==2:ps.append(poly(1,None,rect(l,r,t,bot),label+1))
                elif v==3:ps[0]['points']=[[l,t],[r,bot],[l,bot],[r,t]]
                elif v==4:ps[0]['points'][1]=ps[0]['points'][0][:]
                elif v==5:ps.append(poly(2,None,rect(l+.25,r+.25,t+.25,bot+.25),label+1))
                elif v==6:ps[0]['parent_id']=1
                else:ps.append(poly(2,1,rect(l,r+.25,t,bot),label+1))
            c=case(f'S06-{fam}-{i:04d}','S06',('classification','topology','boundary','numerical','invalid_input')[fam],w,h,ps,variant=v);c['expected_status']=status;yield c
def ceilq(q):return -((-q.numerator)//q.denominator)
def span(lo,hi,w):
    a=max(0,ceilq(lo-Q(1,2)));b=min(w,(hi-Q(1,2)).__floor__()+1)
    return (a,b) if a<b else None

def ring_rows(p,w,h):
    pts=[(Q(x),Q(y)) for x,y in p['points']];half=Q(1,2)
    lo=max(0,ceilq(min(y for x,y in pts)-half));hi=min(h,(max(y for x,y in pts)-half).__floor__()+1)
    edges=list(zip(pts,pts[1:]+pts[:1]));A=sum(max(0,min(h,(max(a[1],b[1])-half).__floor__()+1)-max(0,ceilq(min(a[1],b[1])-half))) for a,b in edges if a[1]!=b[1])
    if len(pts)==4 and pts[0][1]==pts[1][1] and pts[2][1]==pts[3][1] and pts[0][1]<pts[2][1]:
        s0=span(min(pts[0][0],pts[1][0]),max(pts[0][0],pts[1][0]),w);s1=span(min(pts[2][0],pts[3][0]),max(pts[2][0],pts[3][0]),w)
        xs=[x for x,y in pts]
        if s0==s1 and (s0 is not None or span(min(xs),max(xs),w) is None):
            yield lo,hi,[s0] if s0 is not None and lo<hi else [],A;return
    if lo>=hi:yield lo,lo,[],A;return
    for y in range(lo,hi):
        py=Q(2*y+1,2);cross=[];intervals=[]
        for (ax,ay),(bx,by) in edges:
            if ay==by:
                if py==ay:intervals.append(span(min(ax,bx),max(ax,bx),w))
            elif min(ay,by)<=py<=max(ay,by):
                x=ax+(bx-ax)*(py-ay)/(by-ay);intervals.append(span(x,x,w))
                if py<max(ay,by):cross.append(x)
        cross.sort();assert len(cross)%2==0
        intervals.extend(span(a,b,w) for a,b in zip(cross[::2],cross[1::2]));merged=[]
        for a,b in sorted(x for x in intervals if x is not None):
            if merged and a<=merged[-1][1]:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
            else:merged.append((a,b))
        yield y,y+1,merged,A if y==lo else 0

def reference(c):
    w=c['image_width'];h=c['image_height'];ps=c['polygons'];n=w*h
    base=dict(case_id=c['case_id'],suite=c['suite'],family=c['family'],P=len(ps),V=c['total_vertex_count'],W=w,H=h,N=n,input_sha256=sha(encoded(c)),expected_status=c['expected_status'])
    if c['expected_status']=='reject':return base
    parents={p['id']:p['parent_id'] for p in ps};ds={}
    for pid in parents:
        path=[];cur=pid
        while cur is not None and cur not in ds:path.append(cur);cur=parents[cur]
        d=-1 if cur is None else ds[cur]
        for j in reversed(path):d+=1;ds[j]=d
    changes=defaultdict(list);F=A=0
    for p in ps:
        pid=p['id'];prio=(-ds[pid],p['operation']!='HOLE',pid);label=0 if p['operation']=='HOLE' else p['class_id']
        for y0,y1,spans,a in ring_rows(p,w,h):
            A+=a
            for l,r in spans:
                F+=(r-l)*(y1-y0);item=(l,r,prio,label);changes[y0].append((1,item));changes[y1].append((-1,item))
    ys=sorted(set(changes)|{0,h});active=Counter();dig=hashlib.sha256();U=0
    for y,z in zip(ys,ys[1:]):
        for sign,item in changes[y]:
            active[item]+=sign
            if active[item]==0:del active[item]
        events=[]
        for l,r,prio,label in active:events.extend(((l,1,prio,label),(r,-1,prio,label)))
        events.sort();heap=[];live=Counter();row=bytearray();x=0;u=0;j=0
        while j<len(events):
            col=events[j][0]
            if col>x:
                while heap and not live[heap[0]]:heapq.heappop(heap)
                val=heap[0][1] if heap else 0;u+=(col-x) if heap else 0;row.extend(struct.pack('<I',val)*(col-x));x=col
            while j<len(events) and events[j][0]==col:
                _,sg,pr,val=events[j];key=(pr,val);live[key]+=sg
                if sg==1:heapq.heappush(heap,key)
                j+=1
        row.extend(b'\0'*4*(w-x));assert len(row)==4*w
        for _ in range(z-y):dig.update(row)
        U+=u*(z-y)
    return dict(base,D=max(ds.values(),default=-1),F=F,U=U,rho=F/n,A=A,mask_sha256=dig.hexdigest(),spf_pixel_writes=n+F,dtf_pixel_writes=n)

def generate(dest,old):
    if dest.exists() and any(dest.iterdir()):raise FileExistsError(f"Output directory must be empty: {dest}")
    dest.mkdir(parents=True,exist_ok=True);seen=set();entries=Counter();out={};files={};accepted=Counter();families=Counter()
    import itertools
    try:
        for c in itertools.chain(legacy(old),performance(),reliability()):
            key=sha(encoded([c['image_width'],c['image_height'],c['polygons']]))
            if key in seen:raise ValueError(('duplicate input',c['case_id']))
            seen.add(key);s=c['suite'];ref=reference(c)
            if 'target_rho' in c['parameters'] and ref['rho']!=c['parameters']['target_rho']:raise AssertionError((c['case_id'],ref['rho']))
            if s not in out:
                folder=dest/(s+'_'+NAMES[s]);folder.mkdir(exist_ok=True)
                out[s]=[gzip.GzipFile(filename='',fileobj=(folder/f).open('wb'),mode='wb',mtime=0) for f in ('cases.jsonl.gz','expected.jsonl.gz')]
            for fp,v in zip(out[s],(c,ref)):fp.write(encoded(v))
            entries[s]+=1;accepted[s]+=c['expected_status']=='accept';families[s+'/'+c['family']]+=1
            if entries[s]%1000==0 or (s!='S06' and entries[s]%20==0):print(s,entries[s],flush=True)
    finally:
        for fps in out.values():
            for fp in fps:obj=fp.fileobj;fp.close();obj.close()
    assert dict(entries)==COUNTS,(entries,COUNTS)
    for p in sorted(dest.glob('S*/*.gz')):files[p.relative_to(dest).as_posix()]=sha(p.read_bytes())
    manifest=dict(name='Topological Rasterization Synthetic Benchmark (TRSB)',version='1.0',seed=SEED,counts=dict(entries),accepted=dict(accepted),families=dict(families),files=files,unique_records=len(seen),reference='exact rational closed-center membership; row-slab priority maximum; little-endian uint32 SHA256; F counts union per ring')
    (dest/'manifest.json').write_bytes(encoded(manifest));print(manifest,flush=True)
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--legacy',type=Path,required=True);a.add_argument('--out',type=Path,required=True);v=a.parse_args();generate(v.out,v.legacy)
