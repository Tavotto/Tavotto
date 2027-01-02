from pathlib import Path
from PIL import Image
import sys
d=Path(__file__).parent
for tag in sys.argv[1:]:
 im=Image.open(d/(tag+'.png')).convert('RGB')
 print(tag,[im.getpixel(p) for p in [(120,190),(130,181),(180,143),(195,131),(300,48),(123,210)]])
