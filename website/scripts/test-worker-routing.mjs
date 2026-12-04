import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import ts from 'typescript';
function load(path,modules){const code=ts.transpileModule(readFileSync(new URL('../'+path,import.meta.url),'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;const exports={};new Function('require','exports',code)(name=>modules[name],exports);return exports;}
const backend=load('lib/execution-backend.ts',{});
const {localWorkerStatus,workerRow,WORKER_ONLINE_MS}=load('lib/worker-routing.ts',{'./execution-backend':backend});
test('existing lease heartbeats keep their original worker row',()=>{
  assert.equal(workerRow('server'),'primary');
  assert.equal(workerRow('local'),'local');
});
test('availability follows the Mac heartbeat and supported backends',()=>{
  const now=1_000_000;
  const offline={online:false,executionAvailability:{api:false,codex:false}};
  assert.deepEqual(localWorkerStatus(null,now),offline);
  assert.deepEqual(localWorkerStatus({heartbeat:now-WORKER_ONLINE_MS,execution_backends:'["api"]'},now),offline);
  assert.deepEqual(localWorkerStatus({heartbeat:now,execution_backends:'["codex"]'},now),
    {online:true,executionAvailability:{api:false,codex:true}});
  assert.deepEqual(localWorkerStatus({heartbeat:now,execution_backends:null},now),
    {online:true,executionAvailability:{api:false,codex:false}});
});
