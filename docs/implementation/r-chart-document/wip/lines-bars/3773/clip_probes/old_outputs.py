import copy, hashlib, importlib.util,sys
from pathlib import Path
from tests.test_chart_clipped_text import _model,BAR_FRAME,svgchart,chartprofile
base=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('tavotto.engine._archived_chart',base/'svgchart_6bc.py')
before=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=before
spec.loader.exec_module(before)
total=0
proof=[]
for i in range(3):
 for state in ['normal','rotated','offset','axes','multiline']:
  model=_model()
  text=model["texts"][0]
  if state=='rotated': text['text']='upper'
  if state=='offset': text.update(x=3.25,y=-2.55)
  if state=='axes':text['data_anchor'].update(x=.2,y=.95,space='axes')
  if state=='multiline':text['text']='first\nsecond'
  given=[]
  if i>=1 and state!='axes':given.append(dict(gid='fig.texts_0',prop='pos_data',value=[2.5,35]))
  if i>=1:given.append(dict(gid='fig.texts_0',prop='fontsize',value=21))
  if state=='rotated':given.append(dict(gid='fig.texts_0',prop='rotation',value=33))
  if i==2:
   model['axes'][0].update(rect=[35,36,210,120],invert_y=True)
   given.append(dict(gid='fig.texts_0',prop='color',value='#765A91'))
  def draw(module,m):
   return module.scaffold_fragment(copy.deepcopy(m),copy.deepcopy(BAR_FRAME),render_profile=chartprofile.NATIVE_PROFILE,patches=copy.deepcopy(given))['fragment']
  old=draw(before,model)
  assert old==draw(svgchart,model)
  text['clip_to_axes']=False
  assert old==draw(svgchart,model)
  proof.append([state,i,len(old),hashlib.sha256(old).hexdigest()])
  total+=len(old)
print(*proof,sep='\n')
print('model without field / disabled vs 6bc', len(proof)*2, 'identical', total,'bytes in previous output')
