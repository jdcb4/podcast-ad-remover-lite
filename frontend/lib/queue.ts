import { record, count, string } from './contracts';
export function queueState(value: unknown) {
  const row = record(value);
  const id = count(row.id);
  if (id === 0) throw Error('Invalid queue item');
  const progress = count(row.progress);
  const status = string(row.status);
  if (progress > 100 || !['pending', 'processing', 'rate_limited', 'failed'].includes(status))
    throw new Error('Invalid queue state');
  return {
    id,
    processing_step: row.processing_step === null ? null : string(row.processing_step),
    status,
    progress,
  };
}
