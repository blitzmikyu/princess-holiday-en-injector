"""HARD title/backlog/shortcut graphics renderer for Princess Holiday."""
from __future__ import annotations

import argparse, hashlib, io, json, math, sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .textrender import FontBook, text_bbox
from .render_settingsmusic import parchment_texture, feathered_rectangle_mask
import os as _os
def __windows_fonts_dir__():
    from pathlib import Path as _P
    if _os.name == 'nt':
        return _P(_os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    for cand in (_P('/mnt/c/Windows/Fonts'),):
        if cand.exists():
            return cand
    return _P('/mnt/c/Windows/Fonts')
def __font_path__(name):
    here = _os.path.dirname(_os.path.abspath(__file__))
    cands = [_os.path.join(here, 'fonts', name),
             _os.path.join(here, '..', 'fonts', name)]
    if _os.name == 'nt':
        cands.append(_os.path.join(_os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', name))
    for extra in ('/mnt/c/Windows/Fonts', '/usr/share/fonts/truetype/dejavu',
                  '/usr/share/fonts/truetype/ubuntu', '/usr/share/fonts'):
        cands.append(_os.path.join(extra, name))
    for cand in cands:
        if _os.path.exists(cand):
            return cand
    raise SystemExit('required font not found: ' + name + ' — see README font notes')


ROOT = Path(__file__).resolve().parents[1]
GRAPHICS_EDIT_ROOT = ROOT
WORK = ROOT.parent
SRC = WORK / "graphics-extract"
OUT = ROOT / "replacements"
REPORT = ROOT / "hard_render_report.json"
DEFAULT_SOURCE_DIR = SRC
DEFAULT_OUTPUT_DIR = OUT
DEFAULT_REPORT = REPORT
REPO = GRAPHICS_EDIT_ROOT  # generalized: repo derivation neutralized
TOOLS = Path(__file__).resolve().parent
DATA = Path(_os.environ["KOTOHAKO_GAME_DIR"])

CORE = ["shortcut.jpg","text_back.jpg","title1_1.jpg","title1_2.jpg","title2_1.jpg","title2_2.jpg","title_true_1.jpg","title_true_2.jpg","title_last_1.jpg","title_last_2.jpg","title_omake_1.jpg","title_omake_2.jpg"]
CONSISTENCY = ["kaisou1.jpg","kaisou2.jpg"]
ALL_FILES = CORE + CONSISTENCY
SUBTITLE = "One Thousand and One Nights at the Rolling Apple"
MAIN = ["Start Game","Continue","CG Gallery","Music Mode","Scene Replay","Settings","Exit Game"]
OMAKE = ["The Cat, the Hat, and Me","Miss Flan-New Day","A Light Tryst","No Cat No Cry","Love in the Afternoon","Back to Title"]
LEFT_COLORS=[(40,206,255),(36,195,251),(28,180,246),(21,165,242),(14,152,237),(7,136,232),(1,126,229)]
INACTIVE=(132,132,132); ORANGE=(235,87,13)
RKEYS=["start","continue","cg","music","replay","settings","holiday","extras","exit"]
RNORM={"start":(0,125,228),"continue":(0,125,228),"cg":(7,140,233),"music":(24,172,244),"replay":(39,203,254),"settings":(28,180,247),"holiday":(10,142,234),"extras":(24,172,244),"exit":(0,125,228)}
RHOVER={"start":(246,10,160),"continue":(249,7,188),"cg":(251,5,215),"music":(254,2,240),"replay":(255,0,253),"settings":(254,2,240),"holiday":(251,5,215),"extras":(249,7,188),"exit":(246,10,160)}
WHITE=(255,255,255); GLOW=(215,245,255,80); SHADOW=(32,45,76,116)
LOGO_GREEN=(22,143,78); TILE_GREEN=(119,205,143)
GTOP=(126,199,179); GBOT=(34,134,96); NOTE=(45,38,71)
CACHE={}

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def savejpg(im,p):
    p.parent.mkdir(parents=True,exist_ok=True)
    im.convert('RGB').save(p,format='JPEG',quality=95,subsampling=0,optimize=True)

def arcimg(archive,name):
    key=(archive,name)
    if key in CACHE: return CACHE[key].copy()
    sys.path.insert(0,str(TOOLS))
    from nsa_repack_ph import parse_nsa_archive
    a=parse_nsa_archive(archive,nsa_offset=1)
    e=next(x for x in a.entries if x.name==name)
    im=Image.open(io.BytesIO(a.read_entry_data(e))).convert('RGB')
    CACHE[key]=im
    return im.copy()

def fmask(size,feather):
    w,h=size; a=np.ones((h,w),np.float32)
    if feather:
        for y in range(h):
            for x in range(w): a[y,x]=min(1,min(x+1,y+1,w-x,h-y)/(feather+1))
    return a

def patch(dst,donor,box,feather=2):
    x0,y0,x1,y1=box; w,h=x1-x0,y1-y0
    d=donor.crop(box).convert('RGB')
    if d.size!=(w,h): d=d.resize((w,h),Image.Resampling.BICUBIC)
    old=dst.crop(box).convert('RGB'); a=fmask((w,h),feather)[:,:,None]
    arr=np.asarray(d).astype(np.float32)*a+np.asarray(old).astype(np.float32)*(1-a)
    dst.paste(Image.fromarray(np.clip(np.rint(arr),0,255).astype(np.uint8),'RGB'),box)

def learn_luts(target,donor,mask):
    T=np.asarray(target.convert('RGB'),np.float32); D=np.asarray(donor.convert('RGB'),np.float32)
    out=[]; bins=np.linspace(0,256,65)
    for c in range(3):
        d=D[:,:,c][mask]; t=T[:,:,c][mask]; ids=np.digitize(d,bins)-1; cs=[]; vs=[]
        for i in range(64):
            q=ids==i
            if q.sum()>=20: cs.append(float(np.median(d[q]))); vs.append(float(np.median(t[q])))
        if len(cs)<2: cs=[0.,255.]; vs=[0.,255.]
        out.append((np.array(cs,np.float32),np.array(vs,np.float32)))
    return out

def apply_luts(im,luts):
    a=np.asarray(im.convert('RGB'),np.float32); o=np.zeros_like(a)
    for c,(xs,ys) in enumerate(luts): o[:,:,c]=np.interp(a[:,:,c],xs,ys,left=ys[0],right=ys[-1])
    return Image.fromarray(np.clip(np.rint(o),0,255).astype(np.uint8),'RGB')

def winter_model(summer):
    target=Image.open(SRC/'title1_1.jpg').convert('RGB'); m=np.zeros((600,800),bool)
    m[140:565,0:95]=1; m[140:330,285:430]=1; m[160:455,85:295]=0
    luts=learn_luts(target,summer,m)
    return apply_luts(summer,luts),{'method':'nonlinear per-channel median LUT winter color transfer','lut_points':[len(x) for x,_ in luts]}

def tavern_model(donor):
    target=Image.open(SRC/'text_back.jpg').convert('RGB'); m=np.zeros((600,800),bool)
    m[25:575,30:770]=1; m[20:155,545:780]=0; m[500:570,555:765]=0
    luts=learn_luts(target,donor,m)
    return apply_luts(donor,luts),{'method':'nonlinear per-channel median LUT dark tavern color transfer','lut_points':[len(x) for x,_ in luts]}

def grad_rgba(size,top,bottom,mask):
    w,h=size; a=np.zeros((h,w,4),np.uint8)
    for y in range(h):
        t=y/max(1,h-1); a[y,:,0:3]=[round(top[c]*(1-t)+bottom[c]*t) for c in range(3)]
    a[:,:,3]=np.asarray(mask)
    return Image.fromarray(a,'RGBA')

def sprite_text(text,font,fill,stroke=4,xscale=1,gradient=None):
    bb=text_bbox(font,text,stroke); x0,y0,x1,y1=bb; pad=12
    w,h=x1-x0+pad*2,y1-y0+pad*2; org=(pad-x0,pad-y0)
    lay=Image.new('RGBA',(w,h),(0,0,0,0))
    z=Image.new('RGBA',(w,h),(0,0,0,0)); ImageDraw.Draw(z).text(org,text,font=font,fill=GLOW,stroke_width=stroke+1,stroke_fill=GLOW)
    lay.alpha_composite(z.filter(ImageFilter.GaussianBlur(1.5)))
    z=Image.new('RGBA',(w,h),(0,0,0,0)); ImageDraw.Draw(z).text((org[0]+2,org[1]+2),text,font=font,fill=SHADOW,stroke_width=stroke,stroke_fill=SHADOW)
    lay.alpha_composite(z.filter(ImageFilter.GaussianBlur(.65)))
    z=Image.new('RGBA',(w,h),(0,0,0,0)); ImageDraw.Draw(z).text(org,text,font=font,fill=(255,255,255,255),stroke_width=stroke,stroke_fill=(255,255,255,255))
    lay.alpha_composite(z)
    z=Image.new('RGBA',(w,h),(0,0,0,0))
    if gradient is None: ImageDraw.Draw(z).text(org,text,font=font,fill=(*fill,255))
    else:
        ma=Image.new('L',(w,h),0); ImageDraw.Draw(ma).text(org,text,font=font,fill=255); mb=ma.getbbox()
        if mb:
            g=grad_rgba((mb[2]-mb[0],mb[3]-mb[1]),gradient[0],gradient[1],ma.crop(mb)); z.alpha_composite(g,(mb[0],mb[1]))
    lay.alpha_composite(z)
    if xscale!=1: lay=lay.resize((max(1,round(w*xscale)),h),Image.Resampling.LANCZOS)
    return lay

def menu_text(im,center,text,font,fill,xscale=.9,gradient=None,stroke=4):
    sp=sprite_text(text,font,fill,stroke,xscale,gradient)
    x=round(center[0]-sp.width/2); y=round(center[1]-sp.height/2)
    r=im.convert('RGBA'); r.alpha_composite(sp,(x,y)); im.paste(r.convert('RGB'),(0,0))
    return {'text':text,'center':list(center),'sprite_xy':[x,y],'sprite_size':list(sp.size),'font_family':'rounded_bold','font_size':font.size,'fill':list(fill),'xscale':xscale}

def subtitle(im,box,font,seam=18,xscale=1.0):
    x0,y0,x1,y1=box; w,h=x1-x0,y1-y0
    rib=Image.new('RGBA',(w,h),(0,0,0,0)); d=ImageDraw.Draw(rib)
    d.rounded_rectangle((0,0,w-1,h-1),radius=max(3,h//5),fill=(*TILE_GREEN,255),outline=(245,255,245,255),width=2)
    for x in range(seam,w,seam): d.line((x,3,x,h-4),fill=(73,166,99,140),width=1)
    r=im.convert('RGBA'); r.alpha_composite(rib,(x0,y0)); im.paste(r.convert('RGB'),(0,0))
    keyline=0 if font.size<=8 else 1
    bb=text_bbox(font,SUBTITLE,keyline); pad=3; sw,sh=bb[2]-bb[0]+pad*2,bb[3]-bb[1]+pad*2
    sp=Image.new('RGBA',(sw,sh),(0,0,0,0)); org=(pad-bb[0],pad-bb[1])
    ImageDraw.Draw(sp).text(org,SUBTITLE,font=font,fill=(*LOGO_GREEN,255),stroke_width=keyline,stroke_fill=(245,255,245,255))
    if xscale!=1: sp=sp.resize((max(1,round(sw*xscale)),sh),Image.Resampling.LANCZOS)
    xy=(round((x0+x1-sp.width)/2),round((y0+y1-sp.height)/2+.3))
    r=im.convert('RGBA'); r.alpha_composite(sp,xy); im.paste(r.convert('RGB'),(0,0))
    return {'text':SUBTITLE,'box':list(box),'xy':list(xy),'sprite_size':list(sp.size),'font_family':'compact_bold','font_size':font.size,'xscale':xscale,'recipe':'opaque segmented green ribbon replacing Japanese character tiles'}

def render_initial(src,out,book,summer,winter,wnotes):
    orig=Image.open(src).convert('RGB'); im=orig.copy(); winterflag=src.name.startswith('title1'); hover=src.name.endswith('_2.jpg'); donor=winter if winterflag else summer
    # Logo-preservation policy (suite rule, owner directive 2026-12-22): the
    # original logo lockup — the "Princess Holiday" lettering AND the Japanese
    # subtitle "~Korogaru Ringotei Sen'ya Ichiya~" — must be preserved
    # unmodified. Only the menu text is translated. The subtitle region is
    # therefore neither donor-patched nor re-ribboned; original pixels persist.
    mp=(88,160,290,455); sp=(84,94,485,129); patch(im,donor,mp,10)
    sub={'preserved_original_logo_lockup':True,'note':'subtitle ribbon not replaced; original logo artwork unmodified per policy'}
    font=book.font('rounded_bold',27); rows=[]
    for i,(t,cy) in enumerate(zip(MAIN,[195.5,234.5,273.5,312.5,351,390.5,429.5])):
        fill=ORANGE if hover else (INACTIVE if winterflag and i in (2,3,4) else LEFT_COLORS[i])
        rows.append(menu_text(im,(192.5,cy),t,font,fill,.9))
    savejpg(im,out)
    return {'file':src.name,'family':'initial title menu','script_tag':':c opaque JPEG','source_size':list(orig.size),'output_size':list(im.size),'output_sha256':sha(out),'restoration':{'donor':'arc7 title.jpg winter LUT' if winterflag else 'arc7 title.jpg exact summer donor','winter_model':wnotes if winterflag else None,'menu_box':list(mp),'subtitle_box':list(sp)},'logo_subtitle':sub,'text':{'menu_rows':rows,'hover':hover,'inactive_rows_gray':winterflag and not hover}}

def right_rows(name):
    rows=[('start','Start Game',59.5),('continue','Continue',97),('cg','CG Gallery',135.5),('music','Music Mode',172.5),('replay','Scene Replay',210.5),('settings','Settings',248),('holiday',"Lettie's Holiday",286)]
    if 'last' in name or name.endswith('_2.jpg'): rows.append(('extras','Extras',323.5))
    rows.append(('exit','Exit Game',361.5)); return rows

def render_right(src,out,book,donor):
    orig=Image.open(src).convert('RGB'); im=orig.copy(); hover=src.name.endswith('_2.jpg')
    mp=(500,30,770,386); sp=(100,508,605,555); patch(im,donor,mp,3)
    sub={'preserved_original_logo_lockup':True,'note':'subtitle ribbon not replaced; original logo artwork unmodified per policy'}
    font=book.font('rounded_bold',27); rows=[]
    for k,t,cy in right_rows(src.name): rows.append(menu_text(im,(635.5,cy),t,font,(RHOVER if hover else RNORM)[k],.9))
    savejpg(im,out)
    return {'file':src.name,'family':'true/last title menu','script_tag':':c opaque JPEG','source_size':list(orig.size),'output_size':list(im.size),'output_sha256':sha(out),'restoration':{'donor':'arc4 eve_172.jpg exact donor','menu_box':list(mp),'subtitle_box':list(sp)},'logo_subtitle':sub,'text':{'menu_rows':rows,'hover':hover,'extras_row_in_true_hover_asset':src.name=='title_true_2.jpg'}}

def render_omake(src,out,book,donor):
    orig=Image.open(src).convert('RGB'); im=orig.copy(); hover=src.name.endswith('_2.jpg')
    mp=(450,30,800,310); npatch=(520,330,735,396); sp=(100,508,605,555)
    patch(im,donor,mp,3); patch(im,donor,npatch,10)
    sub={'preserved_original_logo_lockup':True,'note':'subtitle ribbon not replaced; original logo artwork unmodified per policy'}
    font=book.font('rounded_bold',27); rows=[]
    keys=['start','continue','cg','music','replay','holiday']
    for k,t,cy in zip(keys,OMAKE,[59.5,97,135.5,172.5,210.5,286]): rows.append(menu_text(im,(635.5,cy),t,font,(RHOVER if hover else RNORM)[k],.9))
    nf=book.font('compact_bold',12); nt='Bonus mode is not fully voiced.'; bb=text_bbox(nf,nt,1); nx=round(718-bb[2]); ny=round(364-(bb[1]+bb[3])/2)
    ImageDraw.Draw(im).text((nx,ny),nt,font=nf,fill=NOTE,stroke_width=1,stroke_fill=(245,245,255))
    savejpg(im,out)
    return {'file':src.name,'family':'omake/bonus title menu','script_tag':':c opaque JPEG','source_size':list(orig.size),'output_size':list(im.size),'output_sha256':sha(out),'restoration':{'donor':'arc4 eve_172.jpg exact donor','menu_box':list(mp),'note_box':list(npatch),'subtitle_box':list(sp)},'logo_subtitle':sub,'voice_note':{'text':nt,'xy':[nx,ny],'font_size':12},'text':{'menu_rows':rows,'hover':hover}}

def render_textback(src,out,book,model,mnotes):
    orig=Image.open(src).convert('RGB'); im=orig.copy()
    hp=(548,20,774,162); spatch=(560,543,758,567); patch(im,model,hp,10); patch(im,model,spatch,4)
    hf=book.font('rounded_bold',40)
    rows=[menu_text(im,(676,64),'Text',hf,GBOT,1,(GTOP,GBOT)),menu_text(im,(676,116),'Backlog',hf,GBOT,.84,(GTOP,GBOT))]
    sub=subtitle(im,(570,548,750,562),book.font('compact_bold',8),7,1.0)
    savejpg(im,out)
    return {'file':src.name,'family':'backlog background','script_tag':':c opaque JPEG','source_size':list(orig.size),'output_size':list(im.size),'output_sha256':sha(out),'restoration':{'donor':'arc1 bg_081.jpg dark tavern LUT','color_model':mnotes,'heading_box':list(hp),'subtitle_box':list(spatch)},'logo_subtitle':sub,'text':{'heading_rows':rows}}

def shortcut_panel(size,donor):
    w,h=size; donor=donor.resize((w,h),Image.Resampling.BICUBIC).convert('RGB')
    paper=parchment_texture(size,1209,(146,165,124),(119,141,103),1.15).convert('RGB')
    a=np.asarray(donor,np.float32)*.2+np.asarray(paper,np.float32)*.8
    yy,xx=np.indices((h,w),dtype=np.float32); fiber=2.4*np.sin((xx*.055-yy*.105)*math.pi)+1.3*np.sin((xx*.021-yy*.047)*math.pi)
    return Image.fromarray(np.clip(np.rint(a+fiber[:,:,None]),0,255).astype(np.uint8),'RGB')

def white_row(im,xy,text,font):
    r=im.convert('RGBA'); sh=Image.new('RGBA',im.size,(0,0,0,0)); ImageDraw.Draw(sh).text((xy[0]+2,xy[1]+2),text,font=font,fill=(24,76,43,150))
    r.alpha_composite(sh.filter(ImageFilter.GaussianBlur(.35))); ImageDraw.Draw(r).text(xy,text,font=font,fill=(255,255,255,255)); im.paste(r.convert('RGB'),(0,0))

def render_shortcut(src,out,book,donor):
    orig=Image.open(src).convert('RGB'); im=orig.copy(); box=(31,22,774,578); x0,y0,x1,y1=box
    pan=shortcut_panel((x1-x0,y1-y0),donor.crop(box)); im.paste(pan,(x0,y0),feathered_rectangle_mask((x1-x0,y1-y0),2,0))
    hf=book.font('rounded_bold',42); head=menu_text(im,(400,64),'Shortcut Keys',hf,GBOT,1,(GTOP,GBOT))
    keys=['Enter','Space','Ctrl','Tab','Esc','F1','F2','F3','F4','F5','F6','F7','F8','F12','Mouse wheel','Arrow keys']
    desc=['Confirm choices / advance text','Same as left or right click (configurable)','Skip regardless of read status','Toggle auto mode','Minimize the game window (can be disabled)','Open the system screen','Open the save screen','Open the load screen','Replay the current voice line','Toggle auto mode (same as Tab)','Hide the message window','Toggle fullscreen/windowed mode','Same as the skip button','Show this shortcut list','Scroll backward/forward through the backlog','Select choices (up/down only)']
    font=book.font('rounded_bold',20); rows=[]
    for i,(k,v) in enumerate(zip(keys,desc)):
        cy=130+i*27.2
        for x,t,role in ((55,k,'key'),(202,'....','leader'),(262,v,'description')):
            bb=text_bbox(font,t); xy=(round(x-bb[0]),round(cy-(bb[1]+bb[3])/2)); white_row(im,xy,t,font); rows.append({'row':i+1,'role':role,'text':t,'xy':list(xy),'center_y':cy,'font_size':20})
    savejpg(im,out)
    return {'file':src.name,'family':'shortcut help screen','script_tag':':c opaque JPEG','source_size':list(orig.size),'output_size':list(im.size),'output_sha256':sha(out),'restoration':{'method':'deliberate green parchment rebuild; 20% bg_061 donor ghost plus deterministic fiber/grain; original frame preserved','panel_box':list(box)},'text':{'heading':head,'rows':rows}}

def render_kaisou(out,book):
    if not out.exists(): return None
    orig=Image.open(out).convert('RGB'); im=orig.copy(); box=(85,78,390,106)
    # The replacement ribbon is intentionally opaque and is slightly larger
    # than the original per-character tile row, so no uncertain reconstruction
    # of the hidden bed is needed.  Everything outside that brand lockup is
    # the validated gallery-wave replacement pixel data.
    sub=subtitle(im,box,book.font('compact_bold',11),12)
    savejpg(im,out)
    return {'file':out.name,'family':'scene replay logo consistency pass','script_tag':':c opaque JPEG','source_size':list(orig.size),'output_size':list(im.size),'output_sha256':sha(out),'restoration':{'method':'previous gallery output preserved except Japanese logo tile bed/ribbon','subtitle_box':list(box)},'logo_subtitle':sub,'text':{'consistency_only':True}}

def render_batch(source_dir=SRC,output_dir=OUT,report_path=REPORT):
    global SRC
    SRC=Path(source_dir); output_dir=Path(output_dir); output_dir.mkdir(parents=True,exist_ok=True); book=FontBook()
    summer=arcimg(DATA/'arc7.nsa','title.jpg'); night=arcimg(DATA/'arc4.nsa','eve_172.jpg'); tavern=arcimg(DATA/'arc1.nsa','bg_081.jpg'); shop=arcimg(DATA/'arc1.nsa','bg_061.jpg')
    winter,wn=winter_model(summer); tavernm,tn=tavern_model(tavern); files={}
    for n in ['title1_1.jpg','title1_2.jpg','title2_1.jpg','title2_2.jpg']: files[n]=render_initial(SRC/n,output_dir/n,book,summer,winter,wn)
    for n in ['title_true_1.jpg','title_true_2.jpg','title_last_1.jpg','title_last_2.jpg']: files[n]=render_right(SRC/n,output_dir/n,book,night)
    for n in ['title_omake_1.jpg','title_omake_2.jpg']: files[n]=render_omake(SRC/n,output_dir/n,book,night)
    files['text_back.jpg']=render_textback(SRC/'text_back.jpg',output_dir/'text_back.jpg',book,tavernm,tn)
    files['shortcut.jpg']=render_shortcut(SRC/'shortcut.jpg',output_dir/'shortcut.jpg',book,shop)
    for n in CONSISTENCY:
        r=render_kaisou(output_dir/n,book)
        if r: files[n]=r
    rep={'batch':'hard-title-brand-backlog-shortcut','passed':len(files)==len(ALL_FILES),'core_file_count':len(CORE),'consistency_file_count':len(CONSISTENCY),'files_rendered':len(files),'fonts':book.describe(),'files':files,'batch_notes':['All files are opaque :c JPEGs; no embedded-alpha :a layouts are present in this wave.','Exact dimensions are preserved at 800x600.','Logo-preservation policy (owner directive 2026-12-22): title* images preserve the original logo lockup unmodified, including the Japanese subtitle; only menu text is translated. The segmented green ribbon subtitle treatment survives only in non-title files (text_back, kaisou consistency).','title_true_2.jpg intentionally preserves the source structure shared with title_last_2.jpg, including the hover-only Extras row.','Omake pun titles use inventory-proposed provisional renderings because CENTRAL-DECISIONS.md has no later override.','kaisou1/2 are a consistency addendum updating only the residual series-logo subtitle in existing gallery replacements.']}
    Path(report_path).write_text(json.dumps(rep,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return rep

def main(argv=None):
    ap=argparse.ArgumentParser(); ap.add_argument('--source-dir',type=Path,default=SRC); ap.add_argument('--output-dir',type=Path,default=OUT); ap.add_argument('--report',type=Path,default=REPORT); a=ap.parse_args(argv)
    r=render_batch(a.source_dir,a.output_dir,a.report); print(f"rendered {r['files_rendered']} HARD files; passed={r['passed']}"); return 0 if r['passed'] else 1
if __name__=='__main__': raise SystemExit(main())