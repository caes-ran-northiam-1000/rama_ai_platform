import { useResourceLease } from './leases'
/** Coordinate expensive worker-backed artifact renderers. */
export function useWorkerLease(id: string) {
  return useResourceLease(id, 'worker')
}
