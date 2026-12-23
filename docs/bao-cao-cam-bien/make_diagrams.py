"""Create editable draw.io diagrams for the sensor report."""
from pathlib import Path
import xml.etree.ElementTree as ET

OUT = Path(__file__).parent / 'images'
OUT.mkdir(exist_ok=True)

def diagram(name, title, subtitle, nodes, edges, width=1100, height=560):
    mx = ET.Element('mxfile', host='app.diagrams.net', version='26.0.0')
    page = ET.SubElement(mx, 'diagram', name=title)
    model = ET.SubElement(page, 'mxGraphModel', dx=str(width), dy=str(height), grid='1', gridSize='10', page='1', pageWidth=str(width), pageHeight=str(height), background='#0b0c0f')
    root = ET.SubElement(model, 'root')
    ET.SubElement(root, 'mxCell', id='0')
    ET.SubElement(root, 'mxCell', id='1', parent='0')
    def vertex(key, text, x, y, w, h, style):
        c = ET.SubElement(root, 'mxCell', id=key, value=text, style=style, vertex='1', parent='1')
        ET.SubElement(c, 'mxGeometry', x=str(x), y=str(y), width=str(w), height=str(h), **{'as':'geometry'})
    vertex('background','',0,0,width,height,'rounded=0;strokeColor=none;fillColor=#0b0c0f;html=1;')
    vertex('title',title,35,22,width-70,36,'text;html=1;align=left;fontColor=#ffffff;fontSize=24;fontStyle=1;')
    vertex('subtitle',subtitle,35,57,width-70,25,'text;html=1;align=left;fontColor=#c7cbd1;fontSize=13;')
    for key,text,x,y,w,h,kind in nodes:
        style=('rounded=1;arcSize=10;whiteSpace=wrap;html=1;fillColor=#17191f;strokeColor='+('#f0444c' if kind=='red' else '#eceff2')+';strokeWidth=2;fontColor=#ffffff;fontSize=17;align=center;verticalAlign=middle;spacing=8;')
        if kind=='label': style='text;html=1;whiteSpace=wrap;align=center;verticalAlign=middle;fontColor=#ffffff;fontSize=15;'
        if kind=='diamond': style='rhombus;whiteSpace=wrap;html=1;fillColor=#17191f;strokeColor=#f0444c;strokeWidth=2;fontColor=#ffffff;fontSize=15;'
        vertex(key,text,x,y,w,h,style)
    for key,source,target,label,extra in edges:
        c=ET.SubElement(root,'mxCell',id=key,value=label,style='edgeStyle=orthogonalEdgeStyle;rounded=1;orthogonalLoop=1;jettySize=auto;html=1;strokeColor=#f0444c;strokeWidth=2;endArrow=block;endFill=1;fontSize=13;fontColor=#ffffff;labelBackgroundColor=#0b0c0f;'+extra,edge='1',parent='1',source=source,target=target)
        ET.SubElement(c,'mxGeometry',relative='1',**{'as':'geometry'})
    ET.indent(mx,space='  ')
    ET.ElementTree(mx).write(OUT/(name+'.drawio'),encoding='utf-8',xml_declaration=True)

diagram('01-tong-quan','AW-CAR  |  TỔNG QUAN HỆ CẢM BIẾN','Mũi tên thể hiện luồng dữ liệu; không thay thế sơ đồ đấu dây.',[
 ('web','ĐIỆN THOẠI\nDashboard',30,115,190,74,'white'),('brain','ESP32-S3 BRAIN\nÂm thanh · AI',30,250,190,74,'white'),
 ('sensors','CẢM BIẾN\n3 HC-SR04 · VL53L0X · MPU',30,390,250,82,'red'),('motion','ESP32-S3 MOTION\nĐọc mẫu · phân xử\nPhản xạ né',350,245,220,95,'red'),
 ('tang','TANG NANO 9K\nSPI · PWM · encoder',665,245,190,95,'white'),('drv','DRV8833\nTrái / phải',925,245,150,95,'white'),
 ('enc','ENCODER BÁNH\nXung OUT',665,410,190,72,'white')],
 [('a','web','motion','WebSocket',''),('b','brain','motion','UART hai chiều','startArrow=block;startFill=1;'),('c','sensors','motion','GPIO / I²C',''),('d','motion','tang','SPI hai chiều','startArrow=block;startFill=1;'),('e','tang','drv','PWM / chiều',''),('f','enc','tang','xung','')])

diagram('02-ket-noi','AW-CAR  |  ĐƯỜNG TÍN HIỆU','Luồng dữ liệu theo nhóm: ba ECHO tách biệt; VL và MPU dùng các cặp I²C riêng.',[
 ('sonar','BA HC-SR04\nU19  ·  TRIG1 / ECHO15\nU20  ·  TRIG2 / ECHO16\nU21  ·  TRIG21 / ECHO4\nTRIG nối GPIO trực tiếp',25,170,275,160,'red'),
 ('divider','BA BỘ CHIA ÁP\n10 kΩ / 15 kΩ\nMỗi ECHO một bộ',365,190,220,115,'white'),
 ('motion','ESP32-S3 MOTION\nGPIO + I²C',690,200,220,100,'red'),('vl','VL53L0X · SAU\nSDA11 / SCL12',640,390,210,75,'white'),('mpu','MPU · 6 TRỤC\nSDA6 / SCL7',880,390,185,75,'white'),
 ('enc','ENCODER → TANG\nĐếm xung · SPI về Motion',640,100,300,75,'white')],
 [('a','sonar','divider','',''),('d','divider','motion','ECHO ×3',''),('e','vl','motion','I²C',''),('f','mpu','motion','I²C',''),('g','enc','motion','SPI qua Tang','')])

diagram('03-bo-tri','AW-CAR  |  BỐ TRÍ HƯỚNG NHÌN','Góc trục cảm biến theo hướng tiến; hình chỉ minh họa, chưa biểu diễn vùng phủ đo thực.',[
 ('front','U19 · 0°\nPHÍA TRƯỚC',440,100,220,65,'red'),('left','U20 · +45°\nTRÁI',80,140,220,70,'white'),('right','U21 · −45°\nPHẢI',800,140,220,70,'white'),
 ('car','THÂN XE 4WD\nDài ≈ 26 cm\nRộng ≈ 13 cm\nTiến hướng lên',450,230,200,225,'red'),('rear','VL53L0X\nHƯỚNG VỀ SAU',440,480,220,65,'white')],
 [('a','car','front','0°',''),('b','car','left','','edgeStyle=none;'),('c','car','right','','edgeStyle=none;'),('d','car','rear','phía sau','')])

diagram('04-luu-do','AW-CAR  |  TỪ CẢM BIẾN ĐẾN PHẢN XẠ','Sơ đồ rút gọn; STOP, mất quyền giữ hoặc lỗi ACK đều ưu tiên dừng.',[
 ('sample','LẤY MẪU\nSiêu âm · VL · MPU',30,130,185,80,'white'),('quality','KIỂM TRA MẪU\nGiá trị · tuổi · trạng thái',265,130,200,80,'white'),
 ('decide','MOTION\nSo ngưỡng theo\nhướng di chuyển',515,130,200,80,'red'),('command','TANG + DRIVER\nNhận lệnh · PWM',790,130,215,80,'white'),
 ('blocked','GẶP VẬT CẢN\nĐưa lệnh về 0',515,310,200,80,'red'),('survey','ĐO LẠI · TÌM HƯỚNG\nXoay từng bước hoặc lùi\nKhi có điều kiện phù hợp',785,310,235,95,'white'),
 ('display','DASHBOARD\nTrạng thái và khoảng cách',30,350,230,80,'white')],
 [('a','sample','quality','',''),('b','quality','decide','mẫu mới',''),('c','decide','command','không chặn',''),('d','decide','blocked','bị chặn',''),('e','blocked','survey','',''),('f','quality','display','hiển thị','')])

print('Generated draw.io files in', OUT)
