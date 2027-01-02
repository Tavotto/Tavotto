def run_case(page,name):
    gid,lg,ids,hidden=page.evaluate("()=>[proof.snap.series,proof.snap.legend,proof.snap.ids,proof.snap.hidden]")
    records={"chart":name,"id":gid,"ids":ids,"hidden":hidden}
    def unique(selector):
        loc=page.locator(selector)
        assert loc.count()==1,(selector,loc.count(),page.evaluate('()=>proof.selected()'))
        return loc
    def select():
        return page.evaluate('()=>proof.selected()')
    def choose_tree(which):
        unique(f'#tree [data-el="{which}"]').click()
        render_wait(page)
        assert select()==[which], (which,select())
    def diagnosis(route):
        here=snapshot(page)
        records[route]=here
        assert here["select"]==[gid]
        hits={row["id"]:row["stack"] for row in here["bars"] if row["id"] in ids}
        bars=[row["box"] for row in here["bars"] if row["id"] in ids]
        assert len(bars)==len(ids)
        left=min(b[0] for b in bars);top=min(b[1] for b in bars)
        right=max(b[0]+b[2] for b in bars);bottom=max(b[1]+b[3] for b in bars)
        assert len(here["outline"])==1,here["outline"]
        rect=here["outline"][0]["box"]
        diff=[round(a-b,3) for a,b in zip(rect,[left,top,right-left,bottom-top])]
        records[route+'Diff']=diff
        log('selected',route,gid,'hits',hits,'box delta px',diff,'targets',here['live'])
        if route=="fromLegend": shot(page,name+"-"+route)
        return here
    first=snapshot(page)
    assert {b["id"] for b in first["bars"] if b["id"].startswith(gid+".") }==set(ids)
    clicks={}
    for key in ids:
        child=unique(f'[data-element-svg="actual"] [id="{key}"] path')
        box=child.bounding_box()
        page.mouse.click(box['x']+box['width']/2,box['y']+box['height']/2)
        render_wait(page)
        clicks[key]=select()
    log("child clicks",clicks)
    records["clicks"]=clicks
    marker=unique(f'[data-element-svg="actual"] [id="{lg}"]')
    tag=marker.evaluate('el=>el.previousElementSibling.id')
    if tag.startswith("patch_"):
        swatch=unique(f'[data-element-svg="actual"] [id="{tag}"] path')
        r=swatch.bounding_box()
    else:
        r=marker.bounding_box()
        records["keyAbsent"]=True
    page.mouse.click(r['x']+r['width']/2,r['y']+r['height']/2)
    render_wait(page)
    records["legendClick"]=select()
    log("legend chip",tag,select(),state(page)["legend"])
    if select()!=[gid]:
        if not page.locator('[data-legend-entry-menu]').count(): choose_tree('axes_0.legend')
        unique(f'[data-legend-entry-menu="{lg}"]').click()
        page.wait_for_selector(f'[data-legend-source="{gid}"]')
        unique(f'[data-legend-source="{gid}"]').click()
        render_wait(page)
    diagnosis('fromLegend')
    choose_tree("axes_0.barseries_0")
    choose_tree(gid)
    before=diagnosis('fromTree')
    log("properties",state(page)['fields'])
    color=unique('#inspector [data-prop=facecolor] input[type=color]')
    color.fill('#ab4c39',force=True)
    render_wait(page)
    after=snapshot(page)
    records['instant']=after
    moved=[]
    origin={b['id']:b['fill'] for b in before['bars']}
    for bar in after['bars']:
        if origin[bar['id']]!=bar['fill']:moved.append(bar['id'])
    records['changed']=moved
    log("changed",moved,"edits",str(after["actions"])[-260:],"rerenders",len(after["renders"]))
    shot(page,name+"-preview")
    (out/(name+'.json')).write_text(json.dumps(records,indent=2))
