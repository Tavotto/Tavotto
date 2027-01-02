from pathlib import Path
import sys
from tavotto import chartdoc
from tavotto.engine import pool
root = Path(__file__).parent
tag = sys.argv[1]
out = root / (tag+".json")
try:
  result = chartdoc.open_source(root/"figure.R",out)
  print("opened",result.get("ok"),result.get("code"),result.get("params"),flush=True)
  if result["ok"]:
    draw = chartdoc.render(out,root/(tag+".svg"))
    print("rendered",draw.get("ok"),draw.get("code"),flush=True)
finally:
  pool.shutdown_all(wait=True)
