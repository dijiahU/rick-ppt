"""Select the staged runtime without exposing bridge credentials to tasks."""
import json
import os
from pathlib import Path
import sys


def launch_environment(worker,credentials,environ=None):
    worker=Path(worker).resolve();credentials=Path(credentials).resolve(strict=True)
    cfg=json.loads((worker/'settings.local.json').read_text())
    plugin=Path(cfg['plugin']).resolve(strict=True)
    manifest=json.loads((plugin/'.codex-plugin/plugin.json').read_text())
    if not manifest.get('version'):raise ValueError('Staged plugin has no version')
    if (plugin/'skills/pptx/assets/workflow-choices.json').is_file():
        required=['skills/pptx/references/workflow-branches.md','skills/pptx/scripts/workflow_decisions.py']
        if json.loads((plugin/'skills/pptx/assets/workflow-choices.json').read_text()).get('version',0)>=4:
            required+=['skills/pptx/assets/workflow-choices-v3.json']
        if json.loads((plugin/'skills/pptx/assets/workflow-choices.json').read_text()).get('version',0)>=3:
            native_guide = 'skills/pptx/references/native-batch.md' if (plugin/'skills/pptx/references/native-batch.md').is_file() else 'skills/pptx/references/native-canvas.md'
            required+=[native_guide,'skills/pptx/scripts/native_canvas.py','skills/pptx/scripts/design_references.py']
        for relative in required:
            if not (plugin/relative).is_file():raise ValueError('Incomplete staged workflow: '+relative)
    blank=Path(cfg['blank']).resolve(strict=True)
    env=dict(os.environ if environ is None else environ)
    env.update(PPTX_RUNNER_SETTINGS=str(credentials),PPTX_RUNNER_PLUGIN=str(plugin),
               PPTX_RUNNER_BLANK=str(blank),
               PPTX_RUNNER_STATE_DIRECTORY=str(Path(cfg.get('state_directory',worker/'state')).resolve()))
    # Select the API profile from the same canonical settings as the runtime.
    # Only its path is propagated to the host; keys never enter tool environments.
    env.pop('PPTX_RUNNER_MODEL_PROFILE',None)
    if cfg.get('model_profile'):
        env['PPTX_RUNNER_MODEL_PROFILE']=str(Path(cfg['model_profile']).resolve())
    env.pop('PPTX_AUTHOR_CONTEXT_MODE',None)
    if 'author_context_mode' in cfg:env['PPTX_AUTHOR_CONTEXT_MODE']=cfg['author_context_mode']
    return env


def launch_interpreter(worker):
    cfg=json.loads((Path(worker)/'settings.local.json').read_text())
    # Keep the venv executable path: resolving its symlink loses venv identity.
    python=str(Path(cfg['python']).absolute())
    if not Path(python).is_file():raise ValueError('Configured worker interpreter is missing')
    return python


def run(worker,credentials,argv=None):
    worker=Path(worker).resolve()
    env=launch_environment(worker,credentials)
    python=launch_interpreter(worker)
    os.execve(python,[python,str(worker/'runner.py'),*(sys.argv[1:] if argv is None else argv)],env)


def write_runtime_receipt(root,cfg,status):
    """Proof of the configuration loaded by this process, rather than the file."""
    from model_backend import DEFAULT_TASK_MODEL,DEFAULT_TASK_REASONING_EFFORT
    from model_backend import public_identity,available_backends,local_author_slot_available
    plugin=Path(cfg['plugin']).resolve()
    body={'pid':os.getpid(),'status':status,'plugin':str(plugin),
          'deployment_environment':cfg.get('deployment_environment','legacy'),
          'version':json.loads((plugin/'.codex-plugin/plugin.json').read_text())['version'],
          'workflow_choices':(plugin/'skills/pptx/assets/workflow-choices.json').is_file(),
          'default_model':cfg.get('default_model',DEFAULT_TASK_MODEL),
          'default_reasoning_effort':cfg.get('default_reasoning_effort',DEFAULT_TASK_REASONING_EFFORT)}
    body['model_backend']=public_identity(cfg.get('_model_profile'))
    body['execution_backends']=available_backends(cfg)
    from author_context import new_task_mode
    body['new_task_author_context']=new_task_mode(cfg)
    # A worker may offer both backends; task admission clears the API profile
    # when local Codex is selected. Report that route separately, too.
    local_cfg=dict(cfg);local_cfg.pop('_model_profile',None)
    body['author_context_by_backend']={'codex':new_task_mode(local_cfg)}
    if 'api' in body['execution_backends']:
        body['author_context_by_backend']['api']=('continuous' if local_author_slot_available(cfg) else 'resume_only')
    catalog=plugin/'skills/pptx/assets/workflow-choices.json'
    body['decision_contract_version']=json.loads(catalog.read_text()).get('version') if catalog.is_file() else None
    body['new_deck_click_reveal_required']=bool(catalog.is_file() and json.loads(catalog.read_text()).get('requirements',{}).get('new_deck_click_reveal'))
    body['renderer_readiness_gate']=(Path(root)/'renderer_health.py').is_file()
    body['native_direct_editor_available']=all((Path(root)/name).is_file() for name in ('native_editor.py','native_edit_worker.py'))
    body['native_canvas_available']=(plugin/'skills/pptx/scripts/native_canvas.py').is_file()
    body['compatibility_diagnostics_available']=(plugin/'skills/pptx/scripts/compatibility.py').is_file()
    body['reference_notes_available']=(plugin/'skills/pptx/scripts/design_references.py').is_file()
    body['font_assets_available']=(plugin/'skills/pptx/scripts/font_assets.py').is_file() and (Path(root)/'font-proxy.py').is_file()
    body['page_authoring']='single-main-author-in-order'
    from execution_continuity import enabled as _continuity_enabled
    body['output_progress_recovery']=(_continuity_enabled({'plugin': str(plugin)})
                                      and (Path(root)/'execution_continuity.py').is_file())
    body['design_author_role']='one-continuing-deck-designer' if (plugin/'skills/pptx/references/art-direction.md').is_file() else 'legacy-author'
    body['usage_ledger_available']=(Path(root)/'usage_ledger.py').is_file()
    # The watchdog only sends SIGUSR1 to a worker that advertised this handler.
    body['power_interrupt_supported']=status in ('ready','waiting_for_renderer')
    body['ac_power_only']=os.environ.get('PPTX_WORKER_AC_ONLY')=='1'
    body['usage_recording']='private-provider-receipts'
    body['automatic_charging']=False
    body['customer_api_accounts_available']=(Path(root)/'customer_models.py').is_file()
    body['funding_contract_version']=1 if body['customer_api_accounts_available'] else None
    body['material_prefetch_available']=body['new_task_author_context']=='split' and all((Path(root)/name).is_file() for name in ('material_prefetch.py','prefetch-proxy.py','PREFETCH.md'))
    from browser_sources import capability as browser_capability
    body['browser_research']=browser_capability({**cfg,'_author_context_mode':body['new_task_author_context']})
    target=Path(root)/('runtime-'+str(os.getpid())+'.local.json')
    pending=target.with_suffix('.pending')
    with os.fdopen(os.open(pending,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600),'w') as stream:
        json.dump(body,stream,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())
    os.replace(pending,target)
    return target
