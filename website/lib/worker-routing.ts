import {executionAvailability, type ExecutionAvailability} from './execution-backend';

// Which worker a request comes from is decided by the secret it presented
// (WORKER_TOKEN = server, LOCAL_WORKER_TOKEN = local), never by a body field.
export type WorkerIdentity = 'server' | 'local';
export const WORKER_ONLINE_MS = 90000;

// The server keeps the historical 'primary' row so existing deployments and
// older workers continue to report into the same place.
export function workerRow(identity: WorkerIdentity): string {
  return identity === 'local' ? 'local' : 'primary';
}

type WorkerRowValue = {heartbeat: number; execution_backends: string | null};

export function localWorkerStatus(row: WorkerRowValue | null, now: number): {online: boolean; executionAvailability: ExecutionAvailability} {
  const online = row !== null && row.heartbeat > now - WORKER_ONLINE_MS;
  return {online, executionAvailability: executionAvailability(row?.execution_backends, online)};
}
