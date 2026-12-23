import { http } from '@/utils/http'
import type { PageData } from '@/types/enums'

export interface NotificationItem {
  id: number
  category: string
  title: string
  content: string
  related_thesis_id: number | null
  is_read: boolean
  read_at: string | null
  created_at: string
  updated_at?: string
}

export interface NotificationListQuery {
  unread_only?: boolean
  page?: number
  page_size?: number
}

export interface UnreadCountResult {
  unread_count: number
}

export interface MarkReadResult {
  id: number
  is_read: boolean
}

export interface MarkAllReadResult {
  marked_count: number
}

export const notificationsApi = {
  getUnreadCount(): Promise<UnreadCountResult> {
    return http.get<UnreadCountResult>('/notifications/unread-count')
  },
  list(query: NotificationListQuery = {}): Promise<PageData<NotificationItem>> {
    return http.get<PageData<NotificationItem>>('/notifications', { params: query })
  },
  markRead(notificationId: number): Promise<MarkReadResult> {
    return http.post<MarkReadResult>(`/notifications/${notificationId}/read`, {})
  },
  markAllRead(): Promise<MarkAllReadResult> {
    return http.post<MarkAllReadResult>('/notifications/read-all', {})
  },
}
