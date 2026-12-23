"""Render the project's simple draw.io diagrams to PNG using Pillow.

The editable source is the .drawio XML. For faithful editing/export in draw.io,
open the source and use its own export; this renderer is a portable fallback.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import math
import sys
import xml.etree.ElementTree as ET

folder = Path(__file__).parent / 'images'
S = 2
for path in folder.glob('*.drawio'):
    # These screenshots were supplied by the user and must not be replaced by
    # an automatic rendering unless explicitly requested.
    if path.stem in {'01-tong-quan', '02-ket-noi', '04-luu-do'} and '--overwrite-user-images' not in sys.argv:
        print('Skipped user-provided image',path.stem)
        continue
    root = ET.parse(path).getroot()
    model = root.find('.//mxGraphModel')
    width, height = int(model.get('pageWidth')), int(model.get('pageHeight'))
    image = Image.new('RGB', (width*S, height*S), '#e2e3e6')
    draw = ImageDraw.Draw(image)
    cells = root.findall('.//mxCell')
    nodes = {}
    for cell in cells:
        g = cell.find('mxGeometry')
        if cell.get('vertex') == '1' and g is not None:
            nodes[cell.get('id')] = tuple(float(g.get(a)) for a in ('x','y','width','height'))
    for cell in cells:
        if cell.get('edge') != '1':
            continue
        x,y,w,h = nodes[cell.get('source')]
        a,b,v,z = nodes[cell.get('target')]
        sx,sy,tx,ty = x+w/2,y+h/2,a+v/2,b+z/2
        if path.stem == '03-bo-tri' and cell.get('id') in ('b','c'):
            # Diagonal sight axes, not a right-angle indication of 45 degrees.
            sx = x if cell.get('id') == 'b' else x+w
            sy = y+130
            tx = a+v if cell.get('id') == 'b' else a
            ty = b+z
            points = [(sx,sy),(tx,ty)]
        elif abs(tx-sx) > abs(ty-sy):
            sx = x+w if tx > sx else x
            tx = a if tx > sx else a+v
            mid = (sx+tx)/2
            points = [(sx,sy),(mid,sy),(mid,ty),(tx,ty)]
        else:
            sy = y+h if ty > sy else y
            ty = b if ty > sy else b+z
            if cell.get('target') == 'motion':
                tx = max(a+25,min(a+v-25,sx))
            mid = (sy+ty)/2
            points = [(sx,sy),(sx,mid),(tx,mid),(tx,ty)]
        points = [(round(px*S),round(py*S)) for px,py in points]
        draw.line(points, fill='#f0444c', width=4, joint='curve')
        x0,y0 = points[-2]; x1,y1 = points[-1]
        angle = math.atan2(y1-y0,x1-x0)
        corners = [(x1-15*math.cos(angle-d),y1-15*math.sin(angle-d)) for d in (0.45,-0.45)]
        draw.polygon([(x1,y1),*corners],fill='#f0444c')
        if 'startArrow=block' in cell.get('style',''):
            x0,y0 = points[0]; x1,y1 = points[1]
            angle = math.atan2(y1-y0,x1-x0)
            corners = [(x0+15*math.cos(angle-d),y0+15*math.sin(angle-d)) for d in (0.45,-0.45)]
            draw.polygon([(x0,y0),*corners],fill='#f0444c')
        label = cell.get('value','')
        if label:
            font = ImageFont.truetype('C:/Windows/Fonts/arial.ttf',23)
            px,py = points[len(points)//2]; bb = draw.textbbox((px,py),label,font=font,anchor='mm')
            draw.rectangle((bb[0]-4,bb[1]-2,bb[2]+4,bb[3]+2),fill='#e2e3e6')
            draw.text((px,py),label,font=font,fill='#111111',anchor='mm')
    for cell in cells:
        key = cell.get('id'); style = cell.get('style',''); text = cell.get('value','')
        if cell.get('vertex') != '1' or key == 'background' or key not in nodes:
            continue
        x,y,w,h = nodes[key]
        box = (int(x*S),int(y*S),int((x+w)*S),int((y+h)*S))
        if key not in ('title','subtitle'):
            color = '#f0444c' if 'strokeColor=#f0444c' in style else '#202124'
            draw.rounded_rectangle(box,radius=16,fill='#d6d7dc',outline=color,width=4)
        size = 48 if key == 'title' else 26 if key == 'subtitle' else 33
        face = 'arialbd.ttf' if key == 'title' else 'arial.ttf'
        font = ImageFont.truetype('C:/Windows/Fonts/'+face,size)
        if key in ('title','subtitle'):
            draw.text((int(x*S),int((y+h/2)*S)),text,font=font,fill='#111111' if key == 'title' else '#333333',anchor='lm')
        else:
            lines = text.split('\n'); center = (y+h/2)*S
            for i,line in enumerate(lines):
                draw.text((int((x+w/2)*S),int(center+(i-(len(lines)-1)/2)*size*1.25)),line,font=font,fill='#111111',anchor='mm')
    image.save(path.with_suffix('.png'))
    print('Rendered',path.stem)
