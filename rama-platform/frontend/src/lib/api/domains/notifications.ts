/**
 * sydney notifications (flag: sydney_notifications_v1) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { rama } from '../http'

export const notificationApi = {
  async listNotifications(params?: { unread_only?: boolean; limit?: number }):
      Promise<Record<string, unknown>> {
    const q = new URLSearchParams()
    if (params?.unread_only) q.set('unread_only', 'true')
    if (params?.limit) q.set('limit', String(params.limit))
    const qs = q.toString()
    return rama(`/api/sydney/notifications${qs ? `?${qs}` : ''}`)
  },
  async markNotificationRead(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/sydney/notifications/${encodeURIComponent(id)}/read`,
      { method: 'POST', body: {} })
  },
  async markAllNotificationsRead(): Promise<Record<string, unknown>> {
    return rama('/api/sydney/notifications/read-all', { method: 'POST', body: {} })
  },
}
