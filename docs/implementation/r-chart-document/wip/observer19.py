import subprocess,os
from audit import RUNNER
def redrawn_capture(src,target):
    script=r'''
a <- commandArgs(TRUE)
suppressPackageStartupMessages(library(ggplot2))
suppressPackageStartupMessages(library(svglite))
draw <- utils::getS3method("print", "ggplot2::ggplot", envir=asNamespace("base"))
seen <- list()
observe <- function(x, ...) {
  seen[[length(seen)+1L]] <<- x
  draw(x,...)
}
registerS3method("print","ggplot2::ggplot",observe,envir=asNamespace("base"))
pdf.options(width=5,height=4)
pdf(NULL,width=5,height=4)
source(a[1],local=new.env(parent=globalenv()),encoding=a[3],chdir=TRUE)
invisible(dev.off())
stopifnot(length(seen)==1L)
svglite::svglite(a[2],width=5,height=4)
draw(seen[[1L]])
invisible(dev.off())
'''
    encoding="UTF-8-BOM" if src.read_bytes().startswith(b"\xef\xbb\xbf") else "UTF-8"
    p=subprocess.run([RUNNER,'--vanilla','-e',script,str(src.resolve()),str(target.resolve()),encoding],cwd=src.parent,capture_output=True,timeout=180,env=dict(os.environ,LANG='en_US.UTF-8'))
    if p.returncode or not target.exists() or not target.stat().st_size:
        raise ValueError(("observer",p.returncode,p.stderr.decode(errors="replace")[-350:]))
