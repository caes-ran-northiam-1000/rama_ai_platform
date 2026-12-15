import { useResourceLease } from './leases'
/** Coordinate scarce WebGL contexts between artifact renderers. */
export function useWebglLease(id: string) {
  return useResourceLease(id, 'webgl')
}
