"""Exact binary64 regression for the actual DTF C implementation, not a proxy."""
import ctypes as ct
import math
import random
from fractions import Fraction as F
from pathlib import Path
from reference_checks import case, rect, fraction_pixel, reversed_case
from verify import run_scan


def numeric_cases(functions):
    near = [math.nextafter(.5, 0.), .5, math.nextafter(.5, 1.)]
    values = near + [math.ulp(0.), math.nextafter(1., 0.)]
    samples = []
    for a in values:
        for b in values:
            samples.append(case([dict(id=1, parent_id=None, operation='PAINT', class_id=1,
                                      points=[[0.,0.],[1.,b],[a,1.],[0.,1.]])],1,1))
    for v in near:
        samples.extend([case([rect(1,1,0,0,v,1)],1,1), case([rect(1,1,v,0,1,1)],1,1),
                        case([rect(1,1,0,0,1,v)],1,1), case([rect(1,1,0,v,1,1)],1,1),
                        case([dict(id=1,parent_id=None,operation='PAINT',class_id=1,
                                   points=[[0.,0.],[v,0.],[v,1.],[0.,.25]])],1,1)])
    # A sloping edge through the center with a one-ULP vertex perturbation.
    for v in [math.nextafter(1.,0.), 1., math.nextafter(1.,2.)]:
        samples.append(case([dict(id=1,parent_id=None,operation='PAINT',class_id=1,
                                   points=[[0.,0.],[v,0.],[0.,1.]])],2,1))
    for c in samples:
        ref=[fraction_pixel(c,x,y) for y in range(c['image_height']) for x in range(c['image_width'])]
        for sample in (c,reversed_case(c)):
            for fn in functions:
                if run_scan(fn,sample,pad=3,initialize=True)!=ref:
                    raise AssertionError(('DTF binary64 case mismatch',sample))
    print(f'DTF exact binary64: PASS ({len(samples)} cases including original 25, reversed input, padding)',flush=True)


def crossing_keys(path):
    fn=ct.CDLL(str(Path(path).resolve())).dtf_test_crossing_key
    fn.argtypes=[ct.c_double]*5+[ct.c_size_t,ct.POINTER(ct.c_int)]
    fn.restype=ct.c_size_t
    W=2**52
    sub=math.ulp(0.)
    def test(a,b,Y,width):
        ax,ay=map(F,a);bx,by=map(F,b);y=F(Y)
        xi=ax+(y-ay)*(bx-ax)/(by-ay)
        key=max(0,min(width,math.ceil(xi-F(1,2))))
        hit=key<width and xi==F(2*key+1,2)
        flag=ct.c_int()
        got=fn(*a,*b,Y,width,ct.byref(flag))
        if (got,bool(flag.value))!=(key,hit):
            raise AssertionError(('DTF crossing key',a,b,Y,width,got,flag.value,key,hit))
    count=0
    for a in [0.,sub,.5,math.nextafter(.5,0.),math.nextafter(.5,1.),float(W),math.nextafter(float(W),0.),float(W)-.5]:
        for b in [0.,.5,float(W),math.nextafter(float(W),0.)]:
            for y in [.5,float(W)-.5]:
                test((a,0.),(b,float(W)),y,W); count+=1
    rng=random.Random(20261129)
    for _ in range(2000):
        width=rng.choice([1,2,17,2**20,2**52]);height=rng.choice([1,2,17,2**20,2**52])
        y=rng.randrange(height)+.5
        def coord(limit):
            v=rng.choice([0.,sub,float(limit),math.nextafter(float(limit),0.),rng.random()*limit,
                          rng.randrange(limit)+.5, math.ldexp(rng.random(),-rng.randrange(1,1075))])
            return min(float(limit),max(0.,v))
        ay=min(y,coord(height));by=max(y,coord(height))
        if ay==by: ay,by=0.,float(height)
        test((coord(width),ay),(coord(width),by),y,width);count+=1
    print(f'DTF exact crossing keys: PASS ({count} cases; no large raster allocation)',flush=True)
