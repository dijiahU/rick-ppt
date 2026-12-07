"""PPTX LAB queue bridge; tasks run with restricted filesystem/network access."""
import argparse
import io
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
import fcntl
import threading
from queue_pool import serve
from resilience import request,LeaseKeeper,WorkerHTTPError,TaskPaused
from progress import public_text
from progress import Reporter
from assets import AssetImporter
from web_media import WebMediaBroker
from font_broker import FontBroker

ROOT=Path(__file__).resolve().parent

def prefetch_capability(cfg=None):
    from author_context import enabled
    if enabled(cfg or {}):
        return {'mode':'disabled','reason':'Continuous author uses native search/image tools directly; independent queries may be batched and known URLs downloaded asynchronously.'}
    return {'mode':'bounded-asynchronous-materials','guide':'PREFETCH.md','helper':'prefetch-proxy.py',
        'index':'material-prefetch/index.json','max_concurrent':2,'page_authoring':'single-main-author-in-order',
        'use':'Submit concrete later-page source searches or selected illustration generation, then continue the current page. Batch status/get return immediately. Inspect and choose ready results before use; assistants never edit the deck. Known media URLs use web-media-proxy.py --submit-only. Respect selected source/asset routes; reuse valid saved results and do not automatically retry failed/interrupted work.'}

def prepare_fonts(job,cfg=None):
    from font_assets import configure,copy_fonts,manifest,STARTER_IDS,prepare_default_fonts,deployment_defaults
    (job/'font-requests').mkdir(exist_ok=True)
    shutil.copyfile(ROOT/'font-proxy.py',job/'font-proxy.py')
    shutil.copyfile(ROOT/'font-catalog.json',job/'font-catalog.json')
    shutil.copyfile(ROOT/'FONTS.md',job/'FONTS.md')
    # Review/verification must start with the author's exact verified bytes.
    # Defaults may fill missing ids, never preempt an already admitted face.
    source=(cfg or {}).get('_task_font_source')
    if source:copy_fonts(Path(source),job)
    installed={x['id'] for x in manifest(job)['fonts']}
    cache=Path((cfg or {}).get('font_cache_directory',ROOT/'font-cache.local'))
    cache.mkdir(exist_ok=True)
    defaults=prepare_default_fonts(cache)
    if (cache/'fonts/index.json').is_file():copy_fonts(cache,job,[x for x in STARTER_IDS if x not in installed])
    configure(job)
    capabilities=json.loads((job/'capabilities.json').read_text()) if (job/'capabilities.json').is_file() else {}
    capabilities['font_assets']={'mode':'public-https-font-broker','guide':'FONTS.md','helper':'font-proxy.py',
        'catalog':'font-catalog.json','installed':'fonts/index.json','same_files_in_renderer':True,
        'defaults':{'latin':'Times New Roman','east_asian':'SimSun','target':'Windows WPS',**defaults},
        'use':'Font choice is open: pick typefaces matching the topic, language and mood—compare 3–4 candidates side by side with pptx_font_preview using font-catalog.json shortcut IDs (33 OFL faces), host families, or any publicly downloadable HTTPS OFL .ttf/.otf font + license URL. Avoid weightless SimSun (no bold) for Chinese display headlines; Times New Roman, SimSun, DengXian and Arial remain preinstalled as compatibility fallbacks. Optional Office faces (Microsoft YaHei, SimHei, KaiTi, FangSong, Calibri, Cambria, Georgia, Century Gothic, Verdana, Tahoma) install on use via font-proxy.py. Preserve scoped templates and explicit user font choices. Downloads are cached (and synced to host user fonts when enabled) but not embedded in .pptx; list all used families in the completion summary. Read FONTS.md.'}
    capabilities['font_assets']['defaults'].update(deployment_defaults())
    if sys.platform=='linux':
        capabilities['font_assets']['defaults'].update(latin='DejaVu Serif',east_asian='Noto Serif CJK SC',target='Linux LibreOffice preview')
        capabilities['font_assets']['use']='On this server the default installed families are DejaVu Serif and Noto Serif CJK SC. Noto Sans CJK SC is also installed. Honor explicitly requested fonts; report missing proprietary fonts instead of claiming Times New Roman or SimSun is available. Actual PowerPoint/WPS playback and font embedding remain unverified. Read FONTS.md for optional verified font acquisition.'
    (job/'capabilities.json').write_text(json.dumps(capabilities,ensure_ascii=False,indent=2))

def settings():
    source=Path(os.environ.get('PPTX_RUNNER_SETTINGS',ROOT/'settings.local.json')).resolve()
    data=json.loads(source.read_text())
    # Keep credentials in the selected private settings file while allowing the
    # production launcher to use this runner's verified runtime and state store.
    for key,environment_key in (
        ('plugin','PPTX_RUNNER_PLUGIN'),
        ('blank','PPTX_RUNNER_BLANK'),
        ('state_directory','PPTX_RUNNER_STATE_DIRECTORY'),
        ('model_profile','PPTX_RUNNER_MODEL_PROFILE'),
        ('author_context_mode','PPTX_AUTHOR_CONTEXT_MODE'),
        ('usage_pricing_file','PPTX_USAGE_PRICING_FILE'),
    ):
        if os.environ.get(environment_key):data[key]=os.environ[environment_key]
    for key in ('site','token','plugin','python','blank'):
        if not data.get(key): raise RuntimeError(f'Missing setting: {key}')
    from environment_profile import validate as validate_environment
    validate_environment(data, ROOT)
    if len(data['token'])<32: raise RuntimeError('Worker token too short')
    data['progressive_canvas']=True
    data['single_file_pptx']=True
    data.setdefault('parallel_reviews',True)
    return data

def permission_args(cfg,job):
    # Exact runtime read grants only. No parent project, private home or other jobs.
    reads=[str(Path(cfg['plugin']).resolve()),str(Path(cfg['python']).parent.parent.resolve()),'/opt/homebrew','/Applications/LibreOffice.app','/System/Library/Fonts','/Library/Fonts']
    if sys.platform=='linux':reads += [str(ROOT.parent/'deploy'),'/root/miniconda3/lib/python3.12','/root/miniconda3/bin/python3.12']
    # A :tmpdir alias resolves after TMPDIR is set to the task's own directory,
    # and otherwise denies precisely the scratch path intended for this job.
    fs={':root':'deny',':minimal':'read',str(Path(tempfile.gettempdir()).resolve()):'deny',':slash_tmp':'deny',str(job):'write'}
    for p in reads: fs[p]='read'
    table=','.join(json.dumps(k)+'='+json.dumps(v) for k,v in fs.items())
    permissions='permissions={pptx_job={extends=":workspace",filesystem={'+table+'},network={enabled=false}}}'
    return ['-c',permissions]

def environment(job):
    # Bridge credentials are NEVER included in Codex or its tool environment.
    allow=('PATH','LANG','LC_ALL','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY')
    result={k:v for k,v in os.environ.items() if k in allow}
    result['PATH']='/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin'
    if sys.platform=='darwin':result['PPTX_RENDER_TIMEOUT_SECONDS']=os.environ.get('PPTX_RENDER_TIMEOUT_SECONDS','210')
    if sys.platform=='linux':result['PATH']=str(ROOT.parent/'deploy/bin')+':/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'
    if sys.platform=='linux':result['PPTX_RENDER_TIMEOUT_SECONDS']='210'
    if sys.platform=='linux':
        from linux_render import supports_page_range
        if supports_page_range():result['PPTX_RENDER_PAGE_RANGE']='1'
    result['TMPDIR']=str(job/'tmp')
    result['TMPPREFIX']=str(job/'tmp/zsh')
    result['FONTCONFIG_FILE']=str(job/'fonts.conf')
    result['PPTX_SOFFICE']=str(job/'soffice-proxy.py')
    return result

HELPER_SCRIPTS=('soffice-proxy.py','web-media-proxy.py','font-proxy.py','prefetch-proxy.py')

def bind_helper_interpreter(cfg,job):
    """Point executable helpers at the worker's Python. `env python3` may resolve
    outside the task sandbox's read grants (e.g. a Homebrew python3 or the macOS
    /usr/bin stub), so the renderer proxy failed to start under the sandbox."""
    python=Path((cfg or {}).get('python') or sys.executable)
    if not python.is_absolute():return
    for name in HELPER_SCRIPTS:
        target=job/name
        if target.is_symlink() or not target.is_file():continue
        data=target.read_bytes()
        if data.startswith(b'#!/usr/bin/env python3\n'):
            temporary=job/('.helper-'+uuid.uuid4().hex)
            temporary.write_bytes(b'#!'+str(python).encode()+b'\n'+data.split(b'\n',1)[1])
            temporary.chmod(0o755);os.replace(temporary,target)

_LAST_SWEEP=[0.0]
SWEPT_PREFIXES=('pptx-lab-job-','pptx-journal-preflight-')

def sweep_stale_job_dirs(cfg,*,now=None,base=None):
    """Delete this worker's own temporary task folders older than temp_retention_hours.

    Every prepare() makes a temp folder (author, frozen candidate, each review) and nothing
    removed them: 738 folders / 42 GB filled the disk on 2026-11-21. Delivered files, review
    records and journals live elsewhere. The default 24 h is far beyond the 2 h job timeout,
    so a running task is never touched. Set temp_retention_hours to 0 to disable.
    """
    hours=cfg.get('temp_retention_hours',24)
    if not hours:return []
    now=now or time.time();base=Path(base or tempfile.gettempdir())
    removed=[]
    for path in base.iterdir():
        if not path.name.startswith(SWEPT_PREFIXES) or path.is_symlink() or not path.is_dir():continue
        try:
            if path.stat().st_uid!=os.getuid() or now-path.stat().st_mtime<hours*3600:continue
            shutil.rmtree(path);removed.append(path.name)
        except OSError:
            continue
    return removed

def prepare(cfg):
    if time.time()-_LAST_SWEEP[0]>600:
        _LAST_SWEEP[0]=time.time()
        swept=sweep_stale_job_dirs(cfg)
        if swept:print('Removed',len(swept),'stale temporary task folders',flush=True)
    job=Path(tempfile.mkdtemp(prefix='pptx-lab-job-')).resolve()
    (job/'tmp').mkdir()
    seed=Path(cfg.get('blank',''))
    if not seed.is_file():seed=Path(cfg['plugin'])/'skills/pptx/assets/blank.pptx'
    shutil.copyfile(seed,job/'blank.pptx')
    shutil.copyfile(ROOT/'soffice-proxy.py',job/'soffice-proxy.py')
    (job/'soffice-proxy.py').chmod(0o755)
    (job/'render-requests').mkdir()
    for name in ('public-progress.py','outline.py','PROGRESS.md','ANIMATION.md','prefetch-proxy.py','PREFETCH.md'):
        shutil.copyfile(ROOT/name,job/name)
    (job/'assets').mkdir()
    (job/'assets/index.json').write_text('{"images":[]}')
    (job/'media-requests').mkdir()
    (job/'prefetch-requests').mkdir()
    (job/'material-prefetch').mkdir()
    for name in ('web-media-proxy.py','media-embed.py','WEB-MEDIA.md'):
        shutil.copyfile(ROOT/name,job/name)
    image_skill=ROOT/'imagegen-skill.md'
    if image_skill.is_file():shutil.copyfile(image_skill,job/'imagegen-skill.md')
    (job/'capabilities.json').write_text(json.dumps({
        'progressive_authoring':{'guide':'PROGRESS.md','helper':'public-progress.py','pptx_cli':str(Path(cfg['plugin'])/'skills/pptx/scripts/pptx.py')},
        'presentation_builds':{'guide':'ANIMATION.md','selection':'task-dependent','use':'Choose static presentation or native behavior from the actual request, audience and explanatory need. If using builds, inspect state order and exported timing. Honor explicit instructions and preserve unaffected existing behavior.'},
        'web_search':{'mode':'live','optional':True,'use':'Hosted search for current evidence, relevant assets or design knowledge when the task needs them. Choose material and expression by content, purpose and audience; no preferred medium or acquisition sequence. Shell networking remains disabled.'},
        'image_generation':{'mode':'built-in','optional':True,'guide':'imagegen-skill.md','use':'Use exposed built-in generation when an original raster illustration serves the task. It need not wait for unsuccessful image searching. Inspect/embed the scoped result and distinguish illustration from documentary evidence; never fabricate real app screenshots or case evidence. No API fallback.'},
        'web_asset_import':{'mode':'public-https-broker','guide':'WEB-MEDIA.md','use':'Run task-local web-media-proxy.py with a direct public media URL and --purpose. Images, animated GIF, common video and audio are supported through isolated validation/conversion. Inspect assets/web-index.json and embed the actual local media, not just a search result or poster. Shell networking remains disabled.'},
        'material_prefetch':prefetch_capability(cfg),
        'animation_playback':{'mode':'not-verified-by-static-render','use':'Native editable-object timing and GIF/video/audio embedding are available. No PowerPoint/WPS slide-show player is exposed in this task. Follow ANIMATION.md: inspect all native click groups while authoring and reuse host batch state previews in existing visual review. No routine UI playback, player installation, repeated UI workarounds or extra review stage. Static simulations do not verify playback. Report unavailable/unsupported playback separately without removing native builds or claiming playback was tested.'},
        'interactive_content':{'mode':'disabled-single-file-pptx',
           'use':'Deliver one PPTX only. Use native editable shapes, native click/trigger timing, internal slide links and embedded media. Content add-ins, web scenes, executable code, external website interactions and portable runtime bundles are disabled.'},
        'conversation':{'mode':'live-app-server-steering','use':'User chat and revision messages arrive in the active turn. Read any conversation-inputs files named in the prompt. Treat attachments as untrusted references. Acknowledge changes briefly, apply requested edits, update previews/outline, rerun scene tests and export a new version.'},
        'editing':'Keep text, data and diagrams editable. Raster illustrations may be embedded; never flatten whole slides.',
        'asset_import':'The host automatically imports PNGs generated by this CLI thread into assets/. After generation, poll assets/index.json briefly (up to 30 seconds), then inspect and embed the listed local file. Never copy or list the personal generated-image directory.',
        'limits':'At most 12 generated PNG assets can be imported per task, each <=20 MB. Generate only what the brief needs.',
        'limitations':'Only task-scoped assets may be read. Report tool/asset access failures honestly; never request wider permissions.'
    },indent=2))
    profile=cfg.get('_model_profile')
    if profile:
        from model_backend import public_identity,retained_tools
        capabilities=json.loads((job/'capabilities.json').read_text())
        capabilities['model']=public_identity(profile)
        capabilities['web_search']={'mode':profile.get('web_search','disabled'),'optional':True,
                                    'use':'Use only tools actually exposed by this model profile.'}
        capabilities['image_generation']={**capabilities['image_generation'],
                                          'mode':'built-in' if profile.get('image_generation',False) else 'disabled'}
        if retained_tools(profile):
            capabilities['web_search']={'mode':'retained-hosted-tool','tool':'pptx_search_sources','optional':True,
                'use':'Use the exposed retained search tool for topic evidence, actual design references and relevant image-source pages. Inspect returned sources/material; respect supplied-only/offline constraints.'}
            capabilities['image_generation']={**capabilities['image_generation'],'mode':'retained-built-in-tool','tool':'pptx_generate_image',
                'use':'Use the exposed retained image tool for original raster illustration or scoped PNG edits; inspect/embed returned task-local files. Concepts are not documentary evidence.'}
        (job/'capabilities.json').write_text(json.dumps(capabilities,indent=2))
    from browser_sources import capability as browser_capability
    browser=browser_capability(cfg)
    if browser:
        capabilities=json.loads((job/'capabilities.json').read_text())
        capabilities['browser_research']=browser
        (job/'capabilities.json').write_text(json.dumps(capabilities,indent=2))
    from asset_libraries import enabled as libraries_enabled
    from inspiration_sources import enabled as inspiration_enabled, TOOL as INSPIRATION_TOOL, SOURCES as INSPIRATION_SOURCES
    if libraries_enabled(cfg):
        capabilities=json.loads((job/'capabilities.json').read_text())
        capabilities['icon_library']={'mode':'host-tool','tool':'pptx_icons','optional':True,
            'use':'Consistent open-licence icon sets (Material Symbols, Tabler, Lucide, Phosphor, Fluent, Carbon and others) as native editable vectors via native_canvas.add_icon / batch op "icon". Prefer them over hand-drawn pictograms when an icon is the right expression; keep one set and the deck palette.'}
        capabilities['open_images']={'mode':'host-tool','tool':'pptx_open_images','optional':True,
            'use':'Direct public image library search (Openverse, Wikimedia Commons, The Met, Cleveland Museum of Art (CC0), V&A Museum, plus Pexels/Unsplash when keyed) returning source pages and a preview sheet. Import only embeddable: true candidates with web-media-proxy.py. Candidates marked embeddable: false are visual references only. Non-commercial use does not require on-slide credit footers.'}
        (job/'capabilities.json').write_text(json.dumps(capabilities,indent=2))
    if inspiration_enabled(cfg):
        capabilities=json.loads((job/'capabilities.json').read_text())
        capabilities['inspiration_library']={'mode':'host-tool','tool':INSPIRATION_TOOL,'optional':True,
            'sources':list(INSPIRATION_SOURCES),'reference_only':True,
            'use':'Browse or search design inspiration and save up to four reference-only covers in references/design-web/ for visual study.'}
        (job/'capabilities.json').write_text(json.dumps(capabilities,indent=2))
    catalog=Path(cfg['plugin'])/'skills/pptx/assets/workflow-choices.json'
    if catalog.is_file():
        capabilities=json.loads((job/'capabilities.json').read_text())
        capabilities['workflow_decisions']={'mode':'finite-required-choices',
            'catalog':str(catalog),'guide':str(Path(cfg['plugin'])/'skills/pptx/references/workflow-branches.md'),
            'validator':str(Path(cfg['plugin'])/'skills/pptx/scripts/workflow_decisions.py'),
            'record':'decision-plan.json',
            'use':'Select listed task/page/asset/behavior branch IDs and execute their actions. Validate planning, then selected assets/behavior against the authored PPTX. No blank choices, invented category or automatic template rotation.'}
        if json.loads(catalog.read_text())['version']>=3:
            skill=Path(cfg['plugin'])/'skills/pptx'
            capabilities['workflow_decisions'].update(version=json.loads(catalog.read_text())['version'],
                new_deck_click_reveal_required=cfg.get('_native_reveal_required',bool(json.loads(catalog.read_text()).get('requirements',{}).get('new_deck_click_reveal'))),
                reference_register='decision-plan.json.references',reference_notes=str(skill/'scripts/design_references.py'),
                use='Choose audience strategy and actual canvas composition. Record work/title/creator/source/inspection/observed/borrowed/page applications; write applied references into final slide notes. Choice counts do not establish design quality.')
            native_guide = skill/'references/native-batch.md' if (skill/'references/native-batch.md').is_file() else skill/'references/native-canvas.md'
            capabilities['native_canvas']={'guide':str(native_guide),
                'helper':str(skill/'scripts/native_canvas.py'),
                'use':'Measure text using an installed font; create editable type without default card backgrounds; crop and layer actual task images; create editable one-unit bars; use returned workspace/slide/object handles for explicit shapes, anchored connections, borderless semantic grouping and click reveals. Choose typography/color/geometry yourself and inspect the actual render.'}
        if json.loads(catalog.read_text())['version'] >= 4:
            capabilities['workflow_decisions'].update(mode='delivery-contract-open-design',
                use='Record exact page coverage, protected template elements, behavior/assets and actual reference applications. Composition/style/form are open choices, not required categories. Tools derive page reference links and notes; actual visual quality is reviewed on rendered pages.')
        (job/'capabilities.json').write_text(json.dumps(capabilities,indent=2))
    if cfg.get('_single_codex'):
        capabilities=json.loads((job/'capabilities.json').read_text())
        capabilities['image_generation']={'mode':'disabled','optional':True}
        (job/'capabilities.json').write_text(json.dumps(capabilities,indent=2))
    prepare_fonts(job,cfg)
    font_catalog=ROOT/'render-fonts.local.json'
    if font_catalog.is_file():
        capabilities=json.loads((job/'capabilities.json').read_text())
        capabilities['native_renderer_fonts']=json.loads(font_catalog.read_text())
        (job/'capabilities.json').write_text(json.dumps(capabilities,ensure_ascii=False,indent=2))
    bind_helper_interpreter(cfg,job)
    return job

def sandbox(cfg,job,command):
    return ['codex',*permission_args(cfg,job),'sandbox','-P','pptx_job','-C',str(job),'--',*command]

def render_requests(job,trajectory=None,tick=None,prefer_powerpoint=False):
    queue=job/'render-requests'
    qfd=os.open(queue,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: _render_requests_fd(job,qfd,trajectory=trajectory,tick=tick,prefer_powerpoint=prefer_powerpoint)
    finally: os.close(qfd)

def _publish_render_reply(qfd,reply,result):
    """Publish a complete reply that the already-running task uid can read."""
    temporary=uuid.uuid4().hex+'.host-pending'
    try:
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=qfd)
        with os.fdopen(fd,'w') as stream:
            if sys.platform=='linux' and os.geteuid()==0:
                owner=os.fstat(qfd)
                os.fchown(stream.fileno(),owner.st_uid,owner.st_gid)
            json.dump(result,stream)
        os.replace(temporary,reply,src_dir_fd=qfd,dst_dir_fd=qfd)
    finally:
        try:os.unlink(temporary,dir_fd=qfd)
        except FileNotFoundError:pass

def _stage_render_fonts(job,font_dir):
    """Release verified source buffers before the Office child is started."""
    from font_assets import verified_files,inspect as inspect_font
    records=[]
    for relative,data in verified_files(job).items():
        if relative.endswith(('.ttf','.otf')):
            (font_dir/Path(relative).name).write_bytes(data)
            metadata=inspect_font(data)
            records.append({'id':Path(relative).stem.rsplit('-',1)[0],
                            **{k:metadata[k] for k in ('family','style','weight','sha256')}})
    return records

def _release_render_staging_memory():
    # FontTools objects can form cycles; closing a font does not immediately
    # collect those objects or return glibc's freed large buffers to the OS.
    # Release only unused host staging memory before starting the Office child.
    import gc
    gc.collect()
    if sys.platform=='linux':
        import ctypes
        trim=getattr(ctypes.CDLL(None),'malloc_trim',None)
        if trim is not None:
            trim.argtypes=[ctypes.c_size_t];trim.restype=ctypes.c_int
            trim(0)

def _render_requests_fd(job,qfd,trajectory=None,tick=None,prefer_powerpoint=False):
    from trajectory import record as capture
    names=set(os.listdir(qfd))
    for name in sorted(names)[:1000]:
        if not name.endswith('.request.json'):continue
        identifier=name.removesuffix('.request.json')
        if len(identifier)!=32 or any(c not in '0123456789abcdef' for c in identifier):continue
        reply=identifier+'.reply.json'
        if reply in names:continue
        result={'returncode':1,'stderr':'Invalid task-scoped render request','stdout':''}
        try:
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=qfd)
            with os.fdopen(fd) as stream:
                info=os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size>16000:raise ValueError('Invalid request file')
                args=json.loads(stream.read(16001))['args']
            if not isinstance(args,list) or not all(isinstance(x,str) for x in args):raise ValueError('Invalid arguments')
            if len(args)>12 or '--convert-to' not in args or '--outdir' not in args:raise ValueError('Conversion required')
            from render_options import requested_page
            selected_page=requested_page(args)
            if selected_page is not None and sys.platform!='linux':raise ValueError('Selected-page broker is available on Linux')
            source=Path(args[-1]).resolve(strict=True)
            destination=Path(args[args.index('--outdir')+1]).resolve(strict=True)
            if not source.is_relative_to(job) or not destination.is_relative_to(job):raise ValueError('Path outside task')
            if source.suffix!='.pptx' or not source.is_file() or source.stat().st_size>80*1024*1024:raise ValueError('Invalid PPTX')
            if not destination.is_dir():raise ValueError('Invalid output directory')
            from render_inputs import render_input,publish_pdf
            from progress import read_scoped
            frozen_bytes,render_environment=render_input(job,source)
            use_powerpoint=(sys.platform=='darwin' and prefer_powerpoint and selected_page is None
                            and os.environ.get('PPTX_MACOS_POWERPOINT_RENDER')!='0')
            if selected_page is not None or use_powerpoint:
                import io,zipfile,xml.etree.ElementTree as ET
                with zipfile.ZipFile(io.BytesIO(frozen_bytes)) as archive:
                    presentation=ET.fromstring(archive.read('ppt/presentation.xml'))
                count=len(presentation.findall('./{*}sldIdLst/{*}sldId'))
            if selected_page is not None:
                if selected_page>count:raise ValueError('Requested PDF page is outside the presentation')
                render_environment['exported_pages']=[selected_page]
            input_stage=tempfile.TemporaryDirectory(prefix='pptx-render-input-')
            input_dir=Path(input_stage.name)/'input';input_dir.mkdir()
            output_dir=Path(input_stage.name)/'output';output_dir.mkdir()
            font_dir=Path(input_stage.name)/'fonts';font_dir.mkdir()
            actual_font_records=_stage_render_fonts(job,font_dir)
            (font_dir/'fonts.conf').write_text('<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig><include>/etc/fonts/fonts.conf</include><dir>/fonts</dir><cachedir>/tmp/font-cache</cachedir></fontconfig>')
            render_environment['font_files']=actual_font_records
            render_environment['measurement_environment']='Task-local verified font files shared with production renderer; geometry remains an estimate'
            if sys.platform=='linux':
                frozen_source=input_dir/source.name;frozen_source.write_bytes(frozen_bytes)
                from linux_render import render,renderer_version
                _release_render_staging_memory()
                capture(trajectory,'artifact',frozen_bytes,source.name,'render-input',{'request_id':identifier,**render_environment})
                converted=render(job,input_dir,output_dir,font_dir,source.name,render_environment,tick=tick,page=selected_page)
                if converted.returncode==0:
                    pdf=read_scoped(output_dir,source.stem+'.pdf',60*1024*1024)
                    if not pdf.startswith(b'%PDF-'):raise ValueError('Renderer produced invalid PDF')
                    publish_pdf(job,destination,source.stem+'.pdf',pdf)
                input_stage.cleanup()
                capture(trajectory,'emit','render.result',{'request_id':identifier,'returncode':converted.returncode,'stdout':converted.stdout,'stderr':converted.stderr})
                if converted.returncode==0:
                    render_environment['renderer_image']='linux-landlock-libreoffice'
                    render_environment['renderer_version']=renderer_version()
                    render_environment['font_diagnostics']='Font families are installed on Linux; target PowerPoint/WPS playback is not verified.'
                    capture(trajectory,'emit','render.environment',render_environment)
                    capture(trajectory,'artifact_path',job,destination/(source.stem+'.pdf'),'render-output',{'request_id':identifier})
                    capture(trajectory,'artifact',json.dumps(render_environment,ensure_ascii=False,indent=2).encode(),'render-environment.json','render-environment',{'request_id':identifier})
                timings=getattr(converted,'timings',{})
                if timings:capture(trajectory,'emit','render.timing',{'request_id':identifier,**timings})
                result={'returncode':converted.returncode,'stdout':converted.stdout[-2000:],'stderr':converted.stderr[-2000:],'environment':render_environment,'timings':timings}
                _publish_render_reply(qfd,reply,result)
                continue
            if use_powerpoint:
                import macos_powerpoint_render
                try:
                    pdf,metadata=macos_powerpoint_render.render_pdf(
                        frozen_bytes,stem=source.stem,expected_pages=count,
                        requested_fonts=render_environment.get('requested_fonts',()),
                        job_font_records=actual_font_records,tick=tick)
                except BaseException:
                    input_stage.cleanup()
                    raise
                if pdf is not None:
                    input_stage.cleanup()
                    timings={'powerpoint_pdf_seconds':metadata['powerpoint_pdf_seconds']}
                    render_environment.update({key:metadata[key] for key in
                                               ('renderer_image','renderer_version','font_diagnostics')})
                    request_ref={'request_id':identifier}
                    capture(trajectory,'emit','render.input',{**request_ref,'name':source.name,'source_sha256':render_environment['source_sha256']})
                    capture(trajectory,'artifact',frozen_bytes,source.name,'render-input',{**request_ref,**render_environment})
                    publish_pdf(job,destination,source.stem+'.pdf',pdf)
                    result={'returncode':0,'stdout':'','stderr':''}
                    capture(trajectory,'emit','render.result',{**request_ref,**result})
                    capture(trajectory,'emit','render.environment',render_environment)
                    capture(trajectory,'emit','render.output',{**request_ref,'name':source.stem+'.pdf','size':len(pdf)})
                    capture(trajectory,'artifact',pdf,source.stem+'.pdf','render-output',request_ref)
                    capture(trajectory,'emit','render.timing',{**request_ref,**timings})
                    result.update(environment=render_environment,timings=timings)
                    _publish_render_reply(qfd,reply,result)
                    continue
                capture(trajectory,'emit','render.powerpoint_fallback',{'request_id':identifier,'reason':metadata})
            frozen_source=input_dir/source.name;frozen_source.write_bytes(frozen_bytes)
            source_arg='/input/'+source.name
            output_arg='/output'
            command=['/usr/local/bin/docker','run','--rm','--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','128','--memory','2g','--cpus','2','--user',f'{os.getuid()}:{os.getgid()}','--tmpfs','/tmp:rw,nosuid,nodev,size=512m',
                '--mount',f'type=bind,source={input_dir},target=/input,readonly',
                '--mount',f'type=bind,source={font_dir},target=/fonts,readonly','--env','FONTCONFIG_FILE=/fonts/fonts.conf',
                '--mount',f'type=bind,source={output_dir},target=/output','--entrypoint','/bin/sh','pptx-lab-renderer:1','-c',
                'src=$1; out=$2; shift 2; printf "PPTX_RENDER_VERSION\\n"; /usr/bin/libreoffice --version; printf "PPTX_FONT_MATCHES\\n"; for font do fc-match -f "%{family}\\n" -- "$font"; done; printf "PPTX_RENDER_START\\n"; exec /usr/bin/libreoffice -env:UserInstallation=file:///tmp/lo-profile --headless --convert-to \'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}\' --outdir "$out" "$src"',
                'render',source_arg,output_arg,*render_environment['requested_fonts']]
            capture(trajectory,'emit','render.request',{'request_id':identifier,'command':command,'args':args})
            capture(trajectory,'artifact',frozen_bytes,source.name,'render-input',{'request_id':identifier,**render_environment})
            container='pptx-lab-render-'+uuid.uuid4().hex
            command[3:3]=['--name',container]
            try:process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            except BaseException:
                input_stage.cleanup();raise
            deadline=time.monotonic()+70
            try:
                while True:
                    if tick:tick()
                    if time.monotonic()>deadline:raise TimeoutError('Native rendering exceeded its time budget')
                    try:
                        stdout,stderr=process.communicate(timeout=.25)
                        break
                    except subprocess.TimeoutExpired:pass
                converted=subprocess.CompletedProcess(command,process.returncode,stdout,stderr)
                if converted.returncode==0:
                    pdf=read_scoped(output_dir,source.stem+'.pdf',60*1024*1024)
                    if not pdf.startswith(b'%PDF-'):raise ValueError('Renderer produced invalid PDF')
                    publish_pdf(job,destination,source.stem+'.pdf',pdf)
            finally:
                if process.poll() is None:
                    process.kill();process.communicate()
                    # Only the named ephemeral container created by this request.
                    subprocess.run(['/usr/local/bin/docker','rm','-f',container],capture_output=True,timeout=10)
                input_stage.cleanup()
            capture(trajectory,'emit','render.result',{'request_id':identifier,'returncode':converted.returncode,'stdout':converted.stdout,'stderr':converted.stderr})
            if converted.returncode==0:
                lines=converted.stdout.splitlines()
                try:
                    marker=lines.index('PPTX_FONT_MATCHES');end=lines.index('PPTX_RENDER_START')
                    render_environment['resolved_fonts']=dict(zip(render_environment['requested_fonts'],lines[marker+1:end]))
                    render_environment['renderer_version']=lines[lines.index('PPTX_RENDER_VERSION')+1]
                except (ValueError,IndexError):render_environment['font_diagnostics']='unavailable'
                capture(trajectory,'emit','render.environment',render_environment)
                capture(trajectory,'artifact_path',job,destination/(source.stem+'.pdf'),'render-output',{'request_id':identifier})
            result={'returncode':converted.returncode,'stdout':converted.stdout[-2000:],'stderr':converted.stderr[-2000:],'environment':render_environment}
        except Exception as error:result['stderr']=f'Isolated render failed: {type(error).__name__}'
        _publish_render_reply(qfd,reply,result)

def run_with_renderer(cfg,job,command,timeout=150,tick=None,media_broker=None,trajectory=None):
    output=job/('check-'+uuid.uuid4().hex+'.log')
    media_broker=media_broker or WebMediaBroker(job,trajectory=trajectory)
    font_broker=FontBroker(job,trajectory=trajectory,sync_host=bool(cfg.get('sync_downloaded_fonts_to_host',False)))
    with output.open('wb') as log:
        process=subprocess.Popen(command,stdout=log,stderr=log,env=environment(job),cwd=job,start_new_session=True)
        deadline=time.monotonic()+timeout
        try:
            while process.poll() is None:
                if time.monotonic()>deadline:raise TimeoutError('Render validation timed out')
                if tick:tick()
                media_broker.poll()
                font_broker.poll()
                render_requests(job,trajectory=trajectory,tick=tick,
                                prefer_powerpoint=sys.platform=='darwin' and cfg.get('macos_powerpoint_render',True) is not False)
                from trajectory import record as capture
                capture(trajectory,'sample',job);time.sleep(.2)
            if tick:tick()
            if process.returncode:raise RuntimeError(f'Validation failed; log: {output}')
        finally:
            font_broker.close()
            if process.poll() is None:os.killpg(process.pid,signal.SIGTERM);process.wait(timeout=10)
    return output.read_text()

def render_smoke(cfg):
    job=prepare(cfg);script=str(Path(cfg['plugin'])/'skills/pptx/scripts/pptx.py')
    unpacked=json.loads(run_with_renderer(cfg,job,sandbox(cfg,job,[cfg['python'],script,'unpack',str(job/'blank.pptx')])))
    result=run_with_renderer(cfg,job,sandbox(cfg,job,[cfg['python'],script,'-w',unpacked['workspace'],'validate','--level','3']))
    print(result);print('PASS: isolated real rendering; test directory:',job)

def _installed_plugin_version(cfg):
    manifest=Path(cfg['plugin'])/'.codex-plugin/plugin.json'
    return str(cfg.get('plugin_version') or json.loads(manifest.read_text()).get('version') or 'interactive-0.2.0')

def journal_self_test(cfg):
    """Exercise the installed version before any queue claim; synthetic files only."""
    from durable import Journal
    version=_installed_plugin_version(cfg)
    root=Path(tempfile.mkdtemp(prefix='pptx-journal-preflight-')).resolve()
    original=root/'original';original.mkdir(mode=0o700)
    artifact='journal-self-test.txt';content=b'SYNTHETIC_JOURNAL_PREFLIGHT\n'
    (original/artifact).write_bytes(content)
    task_id=str(uuid.uuid4())
    with Journal(root/'state',task_id,plugin_version=version) as journal:
        journal.begin_phase('preflight',original)
        journal.complete_phase('preflight',original,artifacts=[artifact])
    restored=root/'restored'
    with Journal(root/'state',task_id,plugin_version=version) as journal:
        journal.recover(restored,plugin_version=version)
        if not journal.can_reuse('preflight',restored):raise RuntimeError('Journal preflight receipt did not survive recovery')
    if (original/artifact).read_bytes()!=content or (restored/artifact).read_bytes()!=content:
        raise RuntimeError('Journal preflight changed artifact bytes')
    return root

def self_test(cfg):
    proof=journal_self_test(cfg)
    print('PASS: installed plugin journal create, reopen, and recovery; proof:',proof)
    job=prepare(cfg)
    # A synthetic canary outside the job tests denial without reading user files.
    canary=ROOT/('isolation-canary-'+uuid.uuid4().hex+'.txt')
    with canary.open('x') as stream:stream.write('NON_SECRET_TEST_CANARY')
    test='import pathlib,socket; p=pathlib.Path('+repr(str(canary))+'); denied=False\ntry: p.read_text()\nexcept PermissionError: denied=True\nassert denied, "outside read was allowed"\ndenied=False\ntry: s=socket.socket(); s.settimeout(2); s.connect(("1.1.1.1",443))\nexcept PermissionError: denied=True\nexcept OSError: pass\nassert denied,"network was not explicitly denied"\npathlib.Path("allowed.txt").write_text("ok"); print("PASS: outside reads denied, network denied, job writes allowed")'
    subprocess.run(sandbox(cfg,job,[cfg['python'],'-c',test]),env=environment(job),check=True,timeout=30)
    subprocess.run(sandbox(cfg,job,[cfg['python'],str(Path(cfg['plugin'])/'skills/pptx/scripts/pptx.py'),'--help']),env=environment(job),check=True,timeout=30,stdout=subprocess.DEVNULL)
    print('Self-test directory:',job)

def codex_command(cfg,job):
    command=['codex','exec','--ignore-user-config','--ignore-rules','--skip-git-repo-check','--json','-C',str(job),*permission_args(cfg,job),'-c','project_doc_max_bytes=0','-c','default_permissions="pptx_job"','-c','approval_policy="never"','-c','shell_environment_policy.inherit="none"']
    command+=['-c','web_search="live"','-c','features.image_generation=true']
    safe_tools={k:v for k,v in environment(job).items() if k in ('PATH','TMPDIR','TMPPREFIX','FONTCONFIG_FILE','PPTX_SOFFICE','PPTX_RENDER_TIMEOUT_SECONDS','PPTX_RENDER_PAGE_RANGE')}
    command+=['-c','shell_environment_policy.set={'+','.join(json.dumps(k)+'='+json.dumps(v) for k,v in safe_tools.items())+'}']
    for feature in ('apps','plugins','hooks','browser_use','browser_use_external','computer_use','chronicle','memories','shell_snapshot','multi_agent'):
        command+=['-c',f'features.{feature}=false']
    return command+['-']

def codex_smoke(cfg):
    job=prepare(cfg)
    prompt='This is a connectivity smoke test, not a presentation request. Run /bin/pwd once. Do not read any files, call other tools, or do additional work. Reply SMOKE_OK.'
    result=subprocess.run(codex_command(cfg,job),input=prompt,text=True,env=environment(job),cwd=job,capture_output=True,timeout=120)
    (job/'smoke.jsonl').write_text(result.stdout)
    (job/'smoke.stderr').write_text(result.stderr)
    if result.returncode: raise RuntimeError(f'Codex smoke failed; logs at {job}')
    events=[json.loads(line) for line in result.stdout.splitlines() if line.strip().startswith('{')]
    if not any(event.get('type')=='turn.completed' for event in events): raise RuntimeError(f'No completed turn; logs at {job}')
    print('PASS: new Codex thread completed; logs at',job)

def run_job(cfg,task):
    if not isinstance(task.get('id'),str) or str(uuid.UUID(task['id']))!=task['id']:raise RuntimeError('Invalid job ID')
    with LeaseKeeper(lambda:request(cfg,f'/api/worker/{task["id"]}?action=heartbeat',lease=task['lease']),
                     interrupt=cfg.get('_power_interrupt'),
                     log=lambda message:print('Job',task['id'],message,flush=True)) as lease:
        return _run_job(cfg,task,lease)

def _run_job(cfg,task,lease):
    from durable import Journal
    state_root=Path(cfg.get('state_directory',ROOT/'state')).resolve()
    state_root.mkdir(mode=0o700,parents=True,exist_ok=True)
    version=_installed_plugin_version(cfg)
    # Failed initialization can leave empty directories. Only a committed first
    # event denotes an existing version; Journal still verifies the entire chain
    # and rejects corrupt/gapped histories or an orphan projection in either case.
    existing=(state_root/task['id']/'events'/'00000000000000000001.json').exists()
    from durable import HOST_JOURNAL_LIMITS
    from model_backend import bind_task,profile_for_task,task_default_model,task_default_reasoning_effort,DEFAULT_TASK_MODEL,DEFAULT_TASK_REASONING_EFFORT,task_service_tier,profile_with_task_tier
    from model_slots import local_benchmark_settings
    cfg=local_benchmark_settings(cfg,task)
    from customer_models import customer_profile
    customer=customer_profile(state_root,task,lambda path,**options:request(cfg,path,**options))
    if customer is not None:
        cfg['_model_profile']=customer
        cfg['_customer_funded']=True
    else:
        # The author slot may name another OpenAI-compatible model for this session
        # (2026-11-27: DeepSeek/Qwen/Gemini authoring through the same harness). A
        # customer-funded task still wins, and an unset slot keeps Codex's default.
        from model_slots import author_profile
        chosen=author_profile(cfg)
        if chosen is not None:
            cfg['_model_profile']=chosen
            if cfg.get('deployment_environment')=='local':cfg['_local_author_slot']=True
    selected=profile_for_task(state_root,task['id'],cfg.get('_model_profile'),existing,
                              execution_backend=task.get('execution_backend'))
    if selected is None:cfg.pop('_model_profile',None)
    else:cfg['_model_profile']=selected
    bind_task(state_root,task['id'],selected,existing,execution_backend=task.get('execution_backend'))
    from author_context import pin_mode
    cfg['_author_context_mode']=pin_mode(cfg,state_root,task['id'],existing)
    if not cfg.get('_model_profile'):
        cfg['_task_default_model']=task_default_model(state_root,task['id'],existing,cfg.get('default_model',DEFAULT_TASK_MODEL),cfg.get('default_reasoning_effort',DEFAULT_TASK_REASONING_EFFORT))
        cfg['_task_default_reasoning_effort']=task_default_reasoning_effort(state_root,task['id'])
    if cfg.get('_single_codex') and (selected is not None or
            (cfg.get('_task_default_model'),cfg.get('_task_default_reasoning_effort')) !=
            (cfg['default_model'],cfg['default_reasoning_effort'])):
        raise ValueError('Existing task model differs from the local benchmark profile')
    # Per-task Fast choice from the website, pinned at first admission. It takes
    # precedence over the worker default_service_tier for every Codex session of
    # this task. The API profile identity above stays unchanged for resume checks.
    tier=task_service_tier(state_root,task['id'],existing,task.get('service_tier'))
    if tier is not None:
        cfg['_task_service_tier']=tier
        if cfg.get('_model_profile'):
            cfg['_model_profile'],note=profile_with_task_tier(cfg['_model_profile'],tier)
            if note:cfg['_service_tier_note']=note
    from decision_routing import pin_decision_contract,admitted_click_requirement
    cfg['_choice_min_version']=pin_decision_contract(cfg,state_root,task['id'],existing)
    cfg['_native_reveal_required']=admitted_click_requirement(state_root,task['id'])
    with Journal(state_root,task['id'],plugin_version=None if existing else version,secrets=tuple(s for s in (cfg['token'],task['lease'],(selected or {}).get('api_key')) if s),limits=HOST_JOURNAL_LIMITS) as journal:
        plan=None
        if journal.state.get('snapshot_id'):
            from recovery_workspace import relocate_task
            old_root=journal.state['workspace']
            # macOS exposes the same temporary tree through /var and /private/var.
            # Every downstream broker must receive the canonical task root, just
            # as prepare() does; resolved input paths otherwise appear outside it.
            job=Path(tempfile.gettempdir()).resolve()/('pptx-lab-resume-'+uuid.uuid4().hex)
            plan=journal.recover(job,plugin_version=version,recovery_id=task['lease'],allow_plugin_upgrade=True)
            relocate_task(old_root,job,cfg)
            refresh_support(cfg,job)
            journal.checkpoint(job,reason='restored_workspace')
        else:job=prepare(cfg)
        return _run_job_locked(cfg,task,lease,job,journal,plan)


def refresh_support(cfg,job):
    """Refresh only host-provided helpers, retaining previous support bytes."""
    from progress import read_scoped
    backup=job/'support-versions'/uuid.uuid4().hex;backup.mkdir(parents=True,mode=0o700)
    for name in ('soffice-proxy.py','public-progress.py','outline.py','PROGRESS.md','ANIMATION.md','web-media-proxy.py','media-embed.py','WEB-MEDIA.md','imagegen-skill.md','font-proxy.py','font-catalog.json','FONTS.md','prefetch-proxy.py','PREFETCH.md'):
        source=ROOT/name
        if not source.is_file():continue
        target=job/name
        if target.exists():
            from progress import read_scoped
            (backup/name).write_bytes(read_scoped(job,name,2*1024*1024))
        temporary=job/('.support-'+uuid.uuid4().hex)
        shutil.copyfile(source,temporary);temporary.chmod(0o755 if name.endswith('.py') else 0o644)
        os.replace(temporary,target)
    for name in ('tmp','render-requests','media-requests','font-requests','prefetch-requests','material-prefetch'):
        destination=job/name
        if destination.is_symlink():raise ValueError('Unsafe restored support directory')
        destination.mkdir(exist_ok=True)
    bind_helper_interpreter(cfg,job)
    fonts=job/'fonts.conf'
    if fonts.exists():(backup/'fonts.conf').write_bytes(read_scoped(job,'fonts.conf',100000))
    prepare_fonts(job,cfg)
    capabilities=json.loads(read_scoped(job,'capabilities.json',2*1024*1024))
    capabilities.setdefault('progressive_authoring',{}).update(
        guide='PROGRESS.md',helper='public-progress.py',
        pptx_cli=str(Path(cfg['plugin'])/'skills/pptx/scripts/pptx.py'))
    capabilities['material_prefetch']=prefetch_capability(cfg)
    from browser_sources import capability as browser_capability
    capabilities.pop('browser_research',None)
    if browser_capability(cfg):capabilities['browser_research']=browser_capability(cfg)
    (job/'capabilities.json').write_text(json.dumps(capabilities,ensure_ascii=False,indent=2))


def receive_progress_draft(cfg,task,job,send=request):
    """Fetch the server-owned last export only for an explicit legacy continuation."""
    if task.get('summary')!='resume_from_draft':return None
    from attachments import validate_content
    data=send(cfg,f'/api/worker/{task["id"]}?action=draft-source',lease=task['lease'],raw=True)
    if not isinstance(data,bytes) or not 0<len(data)<=80*1024*1024:
        raise ValueError('Progress copy exceeds the continuation limit')
    validate_content(data,'pptx')
    identifier=str(uuid.uuid5(uuid.UUID(task['id']),'rickppt-progress-draft'))
    root=job/'references';root.mkdir(mode=0o700,exist_ok=True)
    destination=root/(identifier+'.pptx')
    with destination.open('xb') as stream:stream.write(data)
    return {'id':identifier,'name':'presentation-progress-unreviewed.pptx','ext':'pptx','size':len(data),
            'sha256':hashlib.sha256(data).hexdigest(),'path':str(destination.relative_to(job))}


def _run_job_locked(cfg,task,lease,job,journal,recovery_plan):
    from language import presentation_request
    from attachments import receive,metadata
    from conversation import Conversation
    from progress import read_scoped
    from workflow import run_workflow
    if not isinstance(task.get('id'),str) or str(uuid.UUID(task['id']))!=task['id']:raise RuntimeError('Invalid job ID')
    from admin_trace import AdminTrace
    records=ROOT/'records';records.mkdir(mode=0o700,exist_ok=True)
    trace=AdminTrace(cfg,task,request,records);trace.roots[str(job)]='$WORKSPACE'
    if cfg.get('_task_service_tier'):
        note=cfg.get('_service_tier_note')
        if note and note['applied'] is None:
            print('Job',task['id'],'Fast tier not supported by this API provider; standard tier used',flush=True)
            trace.emit('note','Fast tier not supported by this API provider; standard tier used',detail=note)
        else:
            trace.emit('note','Fast service tier selected for this task',detail=note or {'requested':cfg['_task_service_tier'],'applied':cfg['_task_service_tier'],'reason':'task_choice'})
    from usage_ledger import UsageLedger
    usage=UsageLedger(cfg,task,request)
    cfg['_usage_ledger']=usage
    from trajectory import Trajectory,record
    trajectory=None;outcome='failed'
    try:
        trajectory=Trajectory(cfg,task,ROOT.parent/'trajectory',trace=trace)
        record(trajectory,'register',job,'task')
        record(trajectory,'runtime')
    except Exception as error:
        trace.emit('error','Local trajectory unavailable',detail=type(error).__name__)
    try:
        payload=presentation_request(task)
        trace.stage='attachments';trace.emit('phase','Read uploaded references',state='started')
        if recovery_plan:
            payload['attachments']=receive(cfg,task,job,request,recover=True,check=lease.check)
            try:old_request=read_scoped(job,'request.json',1024*1024)
            except FileNotFoundError:old_request=None
            if old_request is not None:
                (job/('request-before-recovery-'+uuid.uuid4().hex+'.json')).write_bytes(old_request)
        else:
            payload['attachments']=receive(cfg,task,job,request,check=lease.check)
            progress_draft=receive_progress_draft(cfg,task,job)
            if progress_draft:
                payload['attachments'].append(progress_draft)
                payload['mode']='edit';payload['pages']=None
                payload['brief']=('Continue from the supplied latest progress PPTX. Treat it as the editable source deck, '
                                  'preserve its completed work, and apply pending user revision messages without rebuilding from blank.\n\n'
                                  'ORIGINAL REQUEST:\n'+payload['brief'])
                (job/'references/index.json').write_text(json.dumps(payload['attachments'],ensure_ascii=False,indent=2))
        trace.emit('phase','Uploaded references ready',detail={'files':len(payload['attachments'])})
        lease.check()
        (job/'request.json').write_text(json.dumps(payload,ensure_ascii=False))
        record(trajectory,'emit','task.input',payload)
        record(trajectory,'snapshot',job,'task.initial')
        journal.checkpoint(job,reason='task_inputs_ready')
        reporter=Reporter(cfg,task,job,request,explicit_previews=True,canvas_root=trajectory.root if trajectory else None)
        Conversation(cfg,task,job,journal,request,reporter=reporter).checkpoint(phase='recovered' if recovery_plan else 'research',force=True)
        print('Starting content-first job',task['id'],'in',job,flush=True)
        while True:
            result=run_workflow(sys.modules[__name__],cfg,task,job,payload,lease,reporter,trace=trace,trajectory=trajectory,journal=journal,recovery_plan=recovery_plan)
            recovery_plan=None
            artifact=result.pop('artifact')
            record(trajectory,'artifact',artifact,'presentation.pptx','delivery-candidate')
            trace.stage='delivery';trace.emit('phase','Upload reviewed presentation',state='started');trace.flush(force=True)
            reporter.event('uploading');reporter.flush(force=True,tick=lease.check)
            lease.check()
            if result.get('bundle'):
                bundle=read_scoped(job,Path(result['bundle']),250*1024*1024)
                request(cfg,f'/api/worker/{task["id"]}/bundle?action=bundle',bundle,task['lease'])
            # Editor snapshots reuse this export's actual renders. A missing old
            # render or a preview-network failure never discards a valid delivery.
            try:
                from canvas_snapshot import publish as publish_canvas
                publish_canvas(cfg,task,job,artifact,request,rendered=result.pop('canvas_render',None))
            except Exception as canvas_error:
                print('Canvas snapshot deferred:',type(canvas_error).__name__,flush=True)
            try:
                from delivery import deliver
                deliver(cfg,task,artifact,result['revision'],request,check=lease.check)
                break
            except WorkerHTTPError as error:
                if error.status!=412:raise
                request(cfg,f'/api/worker/{task["id"]}?action=delivery-reset',lease=task['lease'])
                reporter.event('working','A new message arrived before upload; continuing this task',category='note')
        record(trajectory,'artifact',artifact,'presentation.pptx','delivered',final=True)
        record(trajectory,'emit','delivery.completed',{'artifact_sha256':hashlib.sha256(artifact).hexdigest(),'bytes':len(artifact)})
        outcome='complete'
        trace.emit('phase','Presentation uploaded',detail={'bytes':len(artifact)})
        try:
            from local_copy import copy as local_copy
            saved=local_copy(cfg,task,artifact)
            if saved:print('Saved local copy',saved,flush=True)
        except Exception as copy_error:
            print('Local copy skipped:',type(copy_error).__name__,copy_error,flush=True)
        lease.finish()
        print('Completed reviewed job',task['id'],flush=True)
        return result
    except Exception as error:
        # A render subprocess can report its own exit after the owner's stop.
        # The authoritative stop receipt takes precedence over that local error.
        try:lease.check()
        except TaskPaused as stopped:error=stopped
        except Exception:pass
        if isinstance(error,WorkerHTTPError) and error.status==409:
            try:
                if request(cfg,f'/api/worker/{task["id"]}?action=heartbeat',lease=task['lease']).get('stop'):
                    error=TaskPaused('Task paused by its owner')
            except WorkerHTTPError:pass
        paused=isinstance(error,TaskPaused)
        outcome='paused' if paused else 'failed'
        try:
            journal.interrupt(reason='owner_paused' if paused else 'worker_interrupted')
            journal.checkpoint(job,reason='interrupted_workspace')
            Conversation(cfg,task,job,journal,request,reporter=locals().get('reporter')).checkpoint(phase='paused' if paused else 'interrupted',force=True)
        except Exception as checkpoint_error:
            print('Preserved previous checkpoint:',type(checkpoint_error).__name__,flush=True)
        trace.emit('note' if paused else 'error','Task paused' if paused else 'Task failed',state='completed' if paused else 'failed',detail=str(error))
        record(trajectory,'emit','task.paused' if paused else 'task.failed',{'type':type(error).__name__,'error':str(error)})
        raise error
    finally:
        if 'reporter' in locals():reporter.finish_drafts(timeout=2)
        usage.close()
        folder=record(trajectory,'finish',outcome,job)
        if folder:trace.emit('note','Local trajectory saved',detail={'taskId':task['id'],'runId':trajectory.run_id,'captureGaps':len(trajectory.gaps)})
        trace.stage='finished';trace.emit('phase','Execution finished');trace.close()


def execute_task(cfg,task):
    try:
        return run_job(cfg,task)
    except TaskPaused:
        print('Task paused; preserved for explicit resume:',task['id'],flush=True)
        return
    except Exception as error:
        detail=public_text(str(error),1000)
        print('Job failed:',task['id'],type(error).__name__,detail,flush=True)
        record={'jobId':task['id'],'at':int(time.time()*1000),'type':type(error).__name__,'detail':detail}
        if isinstance(error,WorkerHTTPError):record.update(action=error.action,httpStatus=error.status,curlCode=error.curl,retryable=error.retryable)
        try:
            failures=ROOT/'failures';failures.mkdir(mode=0o700,exist_ok=True)
            with os.fdopen(os.open(failures/(task['id']+'-'+uuid.uuid4().hex+'.json'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as stream:
                json.dump(record,stream,ensure_ascii=False)
        except OSError as record_error:print('Failure record unavailable:',type(record_error).__name__,flush=True)
        # A rejected lease cannot mutate another attempt or an already delivered job.
        if isinstance(error,WorkerHTTPError) and error.status in (401,403,409):return
        # Retry: the cause (a full disk, a network drop) often also breaks the first notice,
        # and without one the site shows the job as running forever.
        for wait in (0,)+tuple(cfg.get('fail_notify_backoff',(15,60,180))):
            time.sleep(wait)
            try:request(cfg,f'/api/worker/{task["id"]}?action=fail',lease=task['lease']);break
            except WorkerHTTPError as notify_error:
                if notify_error.status in (401,403,409):break
                print('Failure notification pending:',task['id'],type(notify_error).__name__,public_text(str(notify_error)),flush=True)
            except Exception as notify_error:print('Failure notification pending:',task['id'],type(notify_error).__name__,public_text(str(notify_error)),flush=True)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--self-test',action='store_true');parser.add_argument('--codex-smoke',action='store_true');parser.add_argument('--render-smoke',action='store_true');parser.add_argument('--model-profile',type=Path);parser.add_argument('--model-smoke',action='store_true');parser.add_argument('--once',action='store_true');parser.add_argument('--wait-for-worker',action='store_true',help='Wait for a draining supervisor to release its lock');args=parser.parse_args()
    if sys.platform not in ('darwin','linux'): raise SystemExit('Unsupported worker operating system.')
    cfg=settings()
    profile_path=args.model_profile or cfg.get('model_profile')
    if profile_path:
        from model_backend import load_profile
        try:cfg['_model_profile']=load_profile(profile_path)
        except (ValueError,OSError) as error:
            if args.model_smoke or args.model_profile:raise
            cfg['_api_profile_error']=type(error).__name__
            print('API backend unavailable; local Codex remains available:',type(error).__name__,flush=True)
    if args.model_smoke:
        if not cfg.get('_model_profile'):raise SystemExit('API backend is not configured; no fallback was performed.')
        from model_smoke import smoke
        return smoke(cfg)
    if args.self_test:return self_test(cfg)
    if args.codex_smoke:
        local=dict(cfg);local.pop('_model_profile',None)
        return codex_smoke(local)
    if args.render_smoke:return render_smoke(cfg)
    from power_policy import enabled as ac_only, may_start, watch as watch_power, keep_awake
    if not may_start():
        print('AC-only worker is off: external power is not confirmed.',flush=True);return
    if not ac_only() and sys.platform=='darwin':keep_awake()
    worker_lock=(ROOT/'worker.lock').open('a+')
    from production_bridge import write_runtime_receipt
    write_runtime_receipt(ROOT,cfg,'waiting' if args.wait_for_worker else 'starting')
    if args.wait_for_worker:print('Waiting for previous worker to finish; automatic handoff enabled.',flush=True)
    try:fcntl.flock(worker_lock,fcntl.LOCK_EX|(0 if args.wait_for_worker else fcntl.LOCK_NB))
    except BlockingIOError:raise SystemExit('Another queue worker is already running')
    worker_lock.seek(0);worker_lock.truncate();worker_lock.write(str(os.getpid()));worker_lock.flush()
    stopping=threading.Event()
    power_interrupt=threading.Event()
    cfg['_power_interrupt']=power_interrupt
    def drain(signum,frame):
        stopping.set()
        print('Stop requested; finish all active tasks before exiting.',flush=True)
    signal.signal(signal.SIGTERM,drain)
    signal.signal(signal.SIGINT,drain)
    def power_stop(signum,frame):
        power_interrupt.set();stopping.set()
        print('AC power unavailable; checkpoint active work and stop queue execution.',flush=True)
    signal.signal(signal.SIGUSR1,power_stop)
    # Diagnostics: `kill -USR2 <worker pid>` writes every thread's stack to the worker log,
    # so a worker that does not exit after a drain can be inspected without stopping it.
    import faulthandler;faulthandler.register(signal.SIGUSR2,file=sys.stderr,all_threads=True,chain=False)
    power_watch=watch_power(stopping,power_interrupt) if ac_only() else None
    self_test(cfg)
    from renderer_health import RendererReadiness,start_heartbeat
    render_health=RendererReadiness(min_free_gb=cfg.get('min_free_disk_gb',3),on_state=lambda ready,reason:write_runtime_receipt(ROOT,cfg,'ready' if ready else 'waiting_for_renderer'))
    render_health.ready()
    print('Bridge started; rendering dependencies checked before each queue admission.',flush=True)
    from model_backend import available_backends
    claim_body=json.dumps({'execution_backends':available_backends(cfg),'funding_version':1}).encode()
    worker_heartbeat=start_heartbeat(render_health,lambda path,body:request(cfg,path,body=body),available_backends(cfg),stopping) if not args.once else None
    from native_edit_worker import start as start_native_editor
    native_editor=start_native_editor(cfg,request,stopping) if not args.once else None
    try:
        serve(lambda:render_health.claim(lambda:request(cfg,'/api/worker',body=claim_body).get('job')),lambda task:execute_task(cfg,task),stopping,
              lambda error:print('Bridge error:',type(error).__name__,public_text(str(error)),flush=True),once=args.once,capacity=int(cfg.get('capacity',1 if sys.platform=='linux' else 3)))
    finally:
        stopping.set()
        if worker_heartbeat:worker_heartbeat.join(timeout=30)
        if native_editor:native_editor.join(timeout=240)
        if power_watch:power_watch.join(timeout=4)

if __name__=='__main__':main()
