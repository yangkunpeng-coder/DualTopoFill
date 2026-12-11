"""人工期望、独立有理数交叉验证及固定数据参考掩码。"""
import math
from fractions import Fraction as F

from reference_rasterizer import rasterize, little_endian_bytes, Ring
from input_types import bind, run_case


def rect(pid,label,x0,y0,x1,y1,parent=None,op='PAINT'):
    return dict(id=pid,class_id=label,parent_id=parent,operation=op,
                points=[[x0,y0],[x1,y0],[x1,y1],[x0,y1]])


def case(polys,w,h):
    return dict(polygons=polys,image_width=w,image_height=h)


def fraction_pixel(c,x,y):
    """独立路径：Fraction 精确射线交点除法 + 偶奇规则。"""
    px,py=F(2*x+1,2),F(2*y+1,2)
    parents={p['id']:p['parent_id'] for p in c['polygons']}
    candidates=[]
    for p in c['polygons']:
        pts=[(F(float(a)),F(float(b))) for a,b in p['points']]
        inside=boundary=False
        for (ax,ay),(bx,by) in zip(pts,pts[1:]+pts[:1]):
            if not min(ay,by)<=py<=max(ay,by): continue
            if ay==by:
                if min(ax,bx)<=px<=max(ax,bx): boundary=True;break
                continue
            xx=ax+(py-ay)*(bx-ax)/(by-ay)
            if xx==px: boundary=True;break
            if py<max(ay,by) and xx>px: inside=not inside
        if inside or boundary:
            depth=0; parent=p['parent_id']
            while parent is not None:
                depth+=1;parent=parents[parent]
            hole=p['operation']=='HOLE'
            candidates.append((-depth,not hole,p['id'],0 if hole else p['class_id']))
    return min(candidates)[3] if candidates else 0


def reversed_case(c):
    return {**c,'polygons':[dict(p,points=list(reversed(p['points']))) for p in reversed(c['polygons'])]}


def manual(fn):
    def check(name,c,expected):
        status,err=run_case(fn,c)
        if status != 0: raise AssertionError((name,'validator',status,err.code))
        actual=list(rasterize(c));wanted=[int(v) for row in expected for v in row]
        if actual!=wanted: raise AssertionError((name,actual,wanted))
        other=[fraction_pixel(c,x,y) for y in range(c['image_height']) for x in range(c['image_width'])]
        if other!=wanted: raise AssertionError((name,'fraction',other,wanted))
        if list(rasterize(reversed_case(c)))!=wanted: raise AssertionError((name,'reverse'))
    check('empty',case([],3,2),['000','000'])
    check('closed rectangle',case([rect(1,1,.5,.5,2.5,2.5)],4,4),['1110','1110','1110','0000'])
    check('vertical shared edge',case([rect(9,1,0,0,1.5,3),rect(2,2,1.5,0,3,3)],3,3),['122']*3)
    check('horizontal shared edge',case([rect(9,1,0,0,3,1.5),rect(2,2,0,1.5,3,3)],3,3),['111','222','222'])
    check('vertex contact',case([rect(1,1,0,0,1.5,1.5),rect(2,2,1.5,1.5,3,3)],3,3),['110','112','022'])
    check('child touches parent',case([rect(1,1,.5,.5,3.5,3.5),rect(2,2,.5,1.5,2.5,2.5,1)],4,4),['1111','2221','2221','1111'])
    check('hole island',case([rect(1,1,0,0,5,5),rect(2,9,.5,.5,3.5,3.5,1,'HOLE'),rect(3,2,1.5,1.5,2.5,2.5,2)],5,5),['00001','02201','02201','00001','11111'])
    check('hole wins sibling boundary',case([rect(1,1,0,0,5,4),rect(2,2,2.5,.5,4.5,2.5,1),rect(9,9,.5,.5,2.5,2.5,1,'HOLE')],5,4),['00022','00022','00022','11111'])
    check('depth wins across branches',case([rect(1,1,0,0,1.5,3),rect(2,2,1.5,0,3,3),rect(3,3,.5,.5,1.5,2.5,1)],3,3),['332','332','332'])
    check('triangle diagonal',case([dict(id=1,class_id=1,parent_id=None,operation='PAINT',points=[[0,0],[3,0],[0,3]])],3,3),['111','110','100'])
    check('concave L',case([dict(id=1,class_id=1,parent_id=None,operation='PAINT',points=[[0,0],[3,0],[3,1],[1,1],[1,3],[0,3]])],3,3),['111','100','100'])
    check('one ulp outside',case([rect(1,1,math.nextafter(.5,1),0,2,2)],2,2),['01','01'])
    check('one ulp inside',case([rect(1,1,math.nextafter(.5,0),0,2,2)],2,2),['11','11'])
    check('thin subpixel',case([rect(1,1,.125,.125,.25,.25)],2,2),['00','00'])
    check('T contact',case([rect(1,1,0,0,1.5,3),dict(id=2,class_id=2,parent_id=None,operation='PAINT',points=[[1.5,1.5],[3,0],[3,3]])],3,3),['112','112','112'])
    r=Ring(rect(1,1,math.ulp(0.0),0,2,2),0)
    if r.locate(0,0) != 1:
        raise AssertionError("Point classification mismatch")
    r=Ring(rect(1,1,.5,.5,2.5,2.5),0)
    if [r.locate(3,3),r.locate(1,1),r.locate(0,0)] != [0,1,2]:
        raise AssertionError("Point classification mismatch")
    print('Manual reference regression: PASS (15 masks + point classification)',flush=True)


