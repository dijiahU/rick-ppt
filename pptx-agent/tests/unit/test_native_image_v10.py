"""Image geometry and compression boundaries against bytes embedded in the package."""
import io
import math
import random

from lxml import etree
from PIL import Image, PngImagePlugin
import pytest

import native_batch
import native_canvas as canvas
import native_edit
from pptx_core.common import PptxError
from pptx_core.validator import validate


NS = {'a':canvas.A, 'p':canvas.P}
THRESHOLD = 600*1024


def added(ws, source, task, **options):
    return canvas.add_image(ws.root,1,source,[1,2,2,2],fit='cover',layer='front',task_root=task,**options)


def picture(ws, name):
    return canvas.page(ws.root,1)[2].xpath('//p:pic[p:nvPicPr/p:cNvPr[@name=$name]]',
                                           namespaces=NS,name=name)[0]


@pytest.mark.parametrize(('options','expected'), [
    ({'crop':[.1,.2,.3,.4]}, {'l':'10000','t':'20000','r':'30000','b':'40000'}),
    ({'focus':[1,.5]}, {'l':'50000','r':'0'}),
    ({'focus':[0,.5]}, {'l':'0','r':'50000'})])
def test_batch_picture_crop_and_mask_effect_order(ws, tmp_path, options, expected):
    source = tmp_path/'panorama.png'
    Image.new('RGB',(400,200)).save(source)
    op = {'op':'image','slide':1,'id':'pic','name':'Field study','box':[1,2,2,2],'source':source.name,
          'fit':'cover','layer':'back','shape':'roundRect','corner_radius':.25,'soft_edge':3.5,
          'opacity':.67,'rotate':-10, **options}
    native_batch.run_batch(ws.root,tmp_path,{'version':1,'batch_id':'picture','operations':[op]})
    pic = picture(ws,'Field study')
    assert pic.getparent().index(pic) == 2
    assert dict(pic.find('p:blipFill/a:srcRect',NS).attrib) == expected
    assert pic.find('.//a:blip/a:alphaModFix',NS).get('amt') == '67000'
    pr = pic.find('p:spPr',NS)
    assert [etree.QName(child).localname for child in pr] == ['xfrm','prstGeom','effectLst']
    assert pr.find('a:xfrm',NS).get('rot') == str(350*60000)
    assert pr.find('a:prstGeom',NS).get('prst') == 'roundRect'
    assert pr.find('a:prstGeom/a:avLst/a:gd',NS).get('fmla') == 'val 25000'
    assert pr.find('a:effectLst/a:softEdge',NS).get('rad') == str(round(3.5*12700))
    native_edit.apply(ws.root, {'slide':1,'target':'Field study','rotate':20})
    assert picture(ws,'Field study').find('.//a:xfrm',NS).get('rot') == str(20*60000)
    validate(ws.root).require()


@pytest.mark.parametrize('options', [
    {'crop':[.5,0,.45,0]}, {'crop':[0,.9,0,0]}, {'crop':[0,0,0,0],'focus':[.5,.5]},
    {'focus':[2,0]}, {'shape':'ellipse','corner_radius':.1}, {'soft_edge':0},
    {'soft_edge':72.1}, {'opacity':1.01}, {'rotate':float('nan')}])
def test_bad_picture_geometry_is_rejected_without_new_media(ws,tmp_path,options):
    path = tmp_path/'photo.png'
    Image.new('RGB',(10,10)).save(path)
    media = ws.root/'ppt/media'
    before = sorted(media.iterdir())
    with pytest.raises(ValueError):
        added(ws,path,tmp_path,**options)
    assert sorted(media.iterdir()) == before


def png_at_size(image, byte_size):
    """Pad a valid PNG with an uncompressed ancillary text chunk."""
    def encode(n):
        output = io.BytesIO()
        extra = PngImagePlugin.PngInfo()
        extra.add_text('fixture', 'x'*n)
        image.save(output,format='PNG',pnginfo=extra)
        return output.getvalue()
    delta = byte_size-len(encode(0))
    assert delta >= 0
    result = encode(delta)
    assert len(result) == byte_size
    return result


@pytest.mark.parametrize(('size','mode','opaque','length','compress','expected'), [
    ((800,500),'RGB',True,THRESHOLD,True,'PNG'),
    ((800,500),'RGB',True,THRESHOLD+1,True,'JPEG'),
    ((799,500),'RGB',True,THRESHOLD+1,True,'PNG'),
    ((800,500),'RGBA',True,THRESHOLD+1,True,'JPEG'),
    ((800,500),'RGBA',False,THRESHOLD+1,True,'PNG'),
    ((800,500),'P',False,THRESHOLD+1,True,'PNG'),
    ((800,500),'RGB',True,THRESHOLD+1,False,'PNG'),
    ((3000,600),'RGB',True,THRESHOLD+1,True,'JPEG')])
def test_opaque_png_size_pixel_alpha_and_opt_out_boundaries(ws,tmp_path,size,mode,opaque,length,compress,expected):
    image = Image.new(mode,size,1 if mode=='P' else '#123456')
    if not opaque and mode == 'P':
        image.putpalette([0, 0, 0, 18, 52, 86])
        image.info['transparency'] = 1
    elif not opaque:
        image.putpixel((0,0),(18,52,86,254))
    original = png_at_size(image,length)
    source = tmp_path/'original.png'
    source.write_bytes(original)
    media = ws.root/added(ws,source,tmp_path,compress=compress)['media']
    assert media.suffix == ('.jpg' if expected=='JPEG' else '.png')
    with Image.open(media) as embedded:
        assert embedded.format == expected
        assert embedded.size == ((2400,480) if size==(3000,600) else size)
    if expected=='PNG':
        assert media.read_bytes() == original
    else:
        assert media.stat().st_size*100 <= 65*len(original)
    types = etree.parse(str(ws.root/'[Content_Types].xml'))
    assert any(t.get('Extension','').lower() == media.suffix[1:] and t.get('ContentType')=='image/'+expected.lower()
               for t in types.getroot())
    validate(ws.root).require()


def test_jpeg_must_save_at_least_35_percent(ws,tmp_path):
    # Grayscale noise keeps the PNG small enough to straddle the JPEG savings threshold
    # by adjusting only ancillary metadata. Both conversions use the real Pillow codec.
    image = Image.frombytes('L',(1000,800),random.Random(17).randbytes(800000))
    encoded = io.BytesIO()
    image.convert('RGB').save(encoded,'JPEG',quality=88,subsampling=0,optimize=True)
    jpeg = encoded.getvalue()
    first_eligible = math.ceil(len(jpeg)*100/65)
    assert first_eligible-1 > THRESHOLD
    source = tmp_path/'noise.png'
    for length, convert in [(first_eligible-1,False),(first_eligible,True)]:
        original = png_at_size(image,length)
        source.write_bytes(original)
        media = ws.root/added(ws,source,tmp_path)['media']
        assert media.read_bytes() == (jpeg if convert else original)
        assert media.suffix == ('.jpg' if convert else '.png')
    validate(ws.root).require()


@pytest.mark.parametrize(('mode','target','rel_type','error'), [
    ('External','https://example.invalid/image.png','image','internal image'),
    (None,'../../../outside.png','image','escapes package'),
    (None,'file:///fixture','image','Invalid internal'),
    (None,'../media/photo.png','chart','internal image'),
    (None,'../media/symlink.png','image','symlink|escaped')])
def test_native_edit_rejects_unsafe_internal_picture_relationship(ws,tmp_path,mode,target,rel_type,error):
    source = tmp_path/'photo.png'
    Image.new('RGB',(30,20)).save(source)
    added(ws,source,tmp_path,name='photo')
    root,part,_,_ = canvas.page(ws.root,1)
    relfile,rels = canvas.relations(root,part)
    rid = picture(ws,'photo').find('.//a:blip',NS).get('{'+canvas.R+'}embed')
    rel = next(r for r in rels.getroot() if r.get('Id')==rid)
    rel.set('Target',target)
    rel.set('Type',canvas.R+'/'+rel_type)
    if mode:
        rel.set('TargetMode',mode)
    if target.endswith('symlink.png'):
        (root/'ppt/media/symlink.png').symlink_to(source)
    canvas.write(relfile,rels)
    before = part.read_bytes()
    with pytest.raises((ValueError,PptxError), match=error):
        native_edit.apply(root,{'slide':1,'target':'photo','focus':[0,0]})
    assert part.read_bytes() == before


def test_compressed_png_passes_authored_validation(ws, tmp_path):
    import workflow_decisions as wd
    from pptx_core.package import pack
    assets = tmp_path/'assets'; assets.mkdir()
    src = assets/'hero.png'
    w, h = 1000, 600
    px = bytearray(w*h*3)
    for y in range(h):
        for x in range(w):
            i = (y*w+x)*3
            px[i] = (x*255//w + ((x*7+y*13)&15)) & 255
            px[i+1] = (y*255//h + ((x*11+y*5)&15)) & 255
            px[i+2] = ((x+y)*127//(w+h) + ((x^y)&15)) & 255
    Image.frombytes('RGB',(w,h),bytes(px)).save(src,format='PNG',compress_level=0)
    assert src.stat().st_size > 600*1024
    res = canvas.add_image(ws.root,1,src,[0,0,10,5.6],fit='cover',layer='back',task_root=tmp_path,compress=True)
    assert res['media'].endswith('.jpg')
    out = tmp_path/'deck.pptx'; pack(ws.root,out)
    from pptx_core.relationships import slide_parts
    n_slides = len(slide_parts(ws.root))
    extra_outline = [{'id':f'p{i}','title':f'P{i}','summary':'S'} for i in range(2,n_slides+1)]
    extra_plan = [{'id':f'p{i}','behavior':'static','assets':[{'route':'none'}]} for i in range(2,n_slides+1)]
    outline = {'title':'T','purpose':'P','slides':[{'id':'cover','title':'C','summary':'S'},*extra_outline]}
    plan = {'version':4,'task':{'operation':'create','viewing':'live','research':'supplied_only'},
            'template_preservation':[],'design_direction':'d','references':[],
            'pages':[{'id':'cover','behavior':'static','assets':[
                {'route':'supplied','kind':'documentary','status':'ready','file':'assets/hero.png','origin':'s'}]},*extra_plan]}
    wd.validate_plan(plan,outline,stage='authored',root=tmp_path,artifact=out,require_click_reveal=False)
    other = assets/'other.png'; Image.new('RGB',(w,h),(1,2,3)).save(other,format='PNG')
    plan['pages'][0]['assets'][0]['file'] = 'assets/other.png'
    with pytest.raises(ValueError, match='Selected asset bytes are not used'):
        wd.validate_plan(plan,outline,stage='authored',root=tmp_path,artifact=out,require_click_reveal=False)
