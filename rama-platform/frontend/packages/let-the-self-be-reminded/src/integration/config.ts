export type IntegrationMode = 'mock' | 'rama';

/** The host's existing adapter switch is the only configuration needed. */
export function readIntegrationConfig(value: string | undefined): { mode: IntegrationMode } {
  const normalized = (value ?? 'mock').trim().toLowerCase();
  if (normalized !== 'mock' && normalized !== 'rama') {
    throw new Error(`Unsupported VITE_API_ADAPTER value: ${normalized || '(empty)'}`);
  }
  return { mode: normalized };
}
