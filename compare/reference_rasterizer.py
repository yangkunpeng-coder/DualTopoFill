"""P0-4：已验证输入的精确逐像素参考实现。"""
from array import array
import sys


def depths(polygons):
    parents = {p['id']: p['parent_id'] for p in polygons}
    result = {}
    for pid in parents:
        chain = []
        current = pid
        while current is not None and current not in result:
            chain.append(current)
            current = parents[current]
        depth = -1 if current is None else result[current]
        for node in reversed(chain):
            depth += 1
            result[node] = depth
    return result


class Ring:
    def __init__(self, polygon, depth):
        self.label = 0 if polygon['operation'] == 'HOLE' else polygon['class_id']
        self.priority = (-depth, polygon['operation'] != 'HOLE', polygon['id'])
        # 每个环使用共同的二进制分母，至少为 2，以精确表达像素中心。
        ratios = [(float(x).as_integer_ratio(), float(y).as_integer_ratio())
                  for x, y in polygon['points']]
        s = self.scale = max(2, max(d for xy in ratios for _, d in xy))
        points = [(nx * (s // dx), ny * (s // dy)) for (nx, dx), (ny, dy) in ratios]
        # 闭包围盒对应的整数像素中心范围。
        self.x0 = -((s//2 - min(x for x,y in points)) // s)
        self.x1 = (max(x for x,y in points) - s//2) // s
        self.y0 = -((s//2 - min(y for x,y in points)) // s)
        self.y1 = (max(y for x,y in points) - s//2) // s
        self.edges = [(ax, ay, bx, by, bx-ax, by-ay, min(ay,by),max(ay,by),min(ax,bx),max(ax,bx))
                      for (ax,ay),(bx,by) in zip(points, points[1:] + points[:1])]

    def locate(self, x, y):
        """0 外部；1 内部；2 边界。整数叉积，无近似交点。"""
        s = self.scale
        px, py = x*s + s//2, y*s + s//2
        winding = 0
        for ax, ay, bx, by, dx, dy, lo,hi,left,right in self.edges:
            if py < lo or py > hi:
                continue
            cross = dx*(py-ay) - dy*(px-ax)
            if cross == 0 and left <= px <= right:
                return 2
            # 简单环的非零环绕数与偶奇规则等价。
            if ay <= py < by and cross > 0:
                winding += 1
            elif by <= py < ay and cross < 0:
                winding -= 1
        return int(winding != 0)


def rasterize(case):
    """调用方先验证几何；返回行优先 uint32 array。不使用扫描线事件。"""
    width, height = case['image_width'], case['image_height']
    polygons = case['polygons']
    ds = depths(polygons)
    rings = sorted((Ring(p, ds[p['id']]) for p in polygons), key=lambda r: r.priority)
    output = array('I')
    if output.itemsize != 4:
        raise RuntimeError('uint32 array unavailable')
    # 分块仅用于包围盒候选过滤，不改变逐像素判定。
    tile = 16
    for y0 in range(0, height, tile):
        y1 = min(y0 + tile, height)
        band = [r for r in rings if r.y0 < y1 and r.y1 >= y0]
        blocks = []
        for x0 in range(0, width, tile):
            x1 = min(x0 + tile, width)
            blocks.append((x0,x1,[r for r in band if r.x0 < x1 and r.x1 >= x0]))
        for y in range(y0, y1):
            for x0,x1,candidates in blocks:
                row = [r for r in candidates if r.y0 <= y <= r.y1]
                if not row:
                    output.extend([0]*(x1-x0))
                    continue
                for x in range(x0,x1):
                    label = 0
                    for r in row:
                        if r.x0 <= x <= r.x1 and r.locate(x,y):
                            label = r.label
                            break
                    output.append(label)
    return output


def little_endian_bytes(labels):
    if sys.byteorder == 'little':
        return labels.tobytes()
    result = array('I', labels)
    result.byteswap()
    return result.tobytes()
