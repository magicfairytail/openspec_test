<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Bell } from '@element-plus/icons-vue'
import { notificationsApi, type NotificationItem } from '@/api/notifications'

const PAGE_SIZE = 10
const POLL_INTERVAL_MS = 60000

const drawerVisible = ref(false)
const loading = ref(false)
const markingAll = ref(false)
const markingId = ref<number | null>(null)
const unreadCount = ref(0)
const items = ref<NotificationItem[]>([])
const total = ref(0)
const page = ref(1)
const filter = ref<'all' | 'unread'>('all')

let pollTimer: number | null = null

const bellAriaLabel = computed(() =>
  unreadCount.value > 0 ? `消息通知，${unreadCount.value} 条未读` : '消息通知',
)

async function loadUnreadCount() {
  try {
    const res = await notificationsApi.getUnreadCount()
    unreadCount.value = res.unread_count ?? 0
  } catch {
    // HTTP 拦截器已给出错误提示，保留当前角标状态
  }
}

async function loadNotifications() {
  loading.value = true
  try {
    const res = await notificationsApi.list({
      unread_only: filter.value === 'unread' ? true : undefined,
      page: page.value,
      page_size: PAGE_SIZE,
    })
    items.value = res.items ?? []
    total.value = res.total ?? 0
  } catch {
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

async function refreshAll() {
  await Promise.all([loadUnreadCount(), loadNotifications()])
}

async function openDrawer() {
  drawerVisible.value = true
  page.value = 1
  await refreshAll()
}

async function handleFilterChange() {
  page.value = 1
  await loadNotifications()
}

async function handleMarkRead(item: NotificationItem) {
  if (item.is_read || markingId.value !== null) return
  markingId.value = item.id
  try {
    await notificationsApi.markRead(item.id)
    item.is_read = true
    item.read_at = new Date().toISOString()
    unreadCount.value = Math.max(0, unreadCount.value - 1)
    if (filter.value === 'unread') {
      items.value = items.value.filter((current) => current.id !== item.id)
      total.value = Math.max(0, total.value - 1)
    }
  } catch {
    // 保留未读状态，错误提示由统一 HTTP 拦截器展示
  } finally {
    markingId.value = null
  }
}

async function handleMarkAllRead() {
  if (unreadCount.value === 0 || markingAll.value) return
  markingAll.value = true
  try {
    const res = await notificationsApi.markAllRead()
    ElMessage.success(
      res.marked_count > 0 ? `已将 ${res.marked_count} 条消息标为已读` : '暂无未读消息',
    )
    await refreshAll()
  } catch {
    // 错误提示由统一 HTTP 拦截器展示
  } finally {
    markingAll.value = false
  }
}

function formatTime(value: string): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (num: number) => String(num).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

onMounted(() => {
  void loadUnreadCount()
  pollTimer = window.setInterval(() => {
    if (!document.hidden) {
      void loadUnreadCount()
    }
  }, POLL_INTERVAL_MS)
})

onUnmounted(() => {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
})
</script>

<template>
  <div class="notification-bell">
    <el-badge :value="unreadCount" :max="99" :hidden="unreadCount === 0">
      <el-button
        class="bell-trigger"
        circle
        text
        :aria-label="bellAriaLabel"
        :title="bellAriaLabel"
        @click="openDrawer"
      >
        <el-icon :size="20"><Bell /></el-icon>
      </el-button>
    </el-badge>

    <el-drawer
      v-model="drawerVisible"
      direction="rtl"
      size="440px"
      :with-header="true"
      destroy-on-close
    >
      <template #header>
        <div class="drawer-header">
          <div class="drawer-heading">
            <span class="drawer-title">消息通知</span>
            <span v-if="unreadCount > 0" class="drawer-unread">未读 {{ unreadCount }} 条</span>
          </div>
          <el-button
            type="primary"
            link
            :loading="markingAll"
            :disabled="unreadCount === 0 || markingAll"
            @click="handleMarkAllRead"
          >
            一键已读
          </el-button>
        </div>
      </template>

      <div class="bell-toolbar">
        <el-radio-group v-model="filter" size="small" @change="handleFilterChange">
          <el-radio-button value="all">全部</el-radio-button>
          <el-radio-button value="unread">仅未读</el-radio-button>
        </el-radio-group>
        <el-button text size="small" :loading="loading" @click="refreshAll">刷新</el-button>
      </div>

      <div v-loading="loading" class="notification-list">
        <el-empty
          v-if="!loading && items.length === 0"
          description="暂无消息通知"
          :image-size="80"
        />
        <article
          v-for="item in items"
          :key="item.id"
          class="notification-item"
          :class="{ unread: !item.is_read }"
          :tabindex="item.is_read ? -1 : 0"
          @click="handleMarkRead(item)"
          @keydown.enter="handleMarkRead(item)"
        >
          <div class="item-head">
            <div class="item-title-row">
              <span v-if="!item.is_read" class="unread-dot" aria-hidden="true" />
              <span class="item-title">{{ item.title }}</span>
            </div>
            <el-tag v-if="item.category" size="small" effect="plain">{{ item.category }}</el-tag>
          </div>
          <p class="item-content">{{ item.content }}</p>
          <div class="item-footer">
            <span class="item-time">{{ formatTime(item.created_at) }}</span>
            <span v-if="item.related_thesis_id" class="item-related">
              关联论文 #{{ item.related_thesis_id }}
            </span>
            <span v-if="item.is_read" class="item-read-tag">已读</span>
            <span v-else class="item-unread-tag">
              {{ markingId === item.id ? '标记中…' : '点击标为已读' }}
            </span>
          </div>
        </article>
      </div>

      <div v-if="total > PAGE_SIZE" class="bell-pagination">
        <el-pagination
          v-model:current-page="page"
          :page-size="PAGE_SIZE"
          :total="total"
          size="small"
          layout="prev, pager, next"
          @current-change="loadNotifications"
        />
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.notification-bell {
  display: inline-flex;
  align-items: center;
}

.bell-trigger {
  color: var(--sc-text-inverse);
  font-size: 20px;
}

.bell-trigger:hover {
  color: var(--sc-primary-soft);
  background-color: var(--sc-primary-hover);
}

.drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-md);
  width: 100%;
}

.drawer-heading {
  display: flex;
  align-items: baseline;
  gap: var(--sc-space-xs);
}

.drawer-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.drawer-unread {
  font-size: 12px;
  color: var(--sc-danger);
}

.bell-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--sc-space-md);
}

.notification-list {
  min-height: 160px;
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-sm);
}

.notification-item {
  padding: var(--sc-space-sm) var(--sc-space-md);
  border: 1px solid var(--sc-border);
  border-left: 3px solid var(--sc-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-bg-card);
  cursor: default;
  transition: background-color 0.2s, border-color 0.2s;
}

.notification-item.unread {
  background-color: var(--sc-primary-soft);
  border-left-color: var(--sc-primary);
  cursor: pointer;
}

.notification-item.unread:hover {
  border-color: var(--sc-primary-border);
}

.item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-xs);
}

.item-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.unread-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--sc-danger);
  flex-shrink: 0;
}

.item-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.item-content {
  margin: 6px 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--sc-text-regular);
  word-break: break-word;
}

.item-footer {
  display: flex;
  align-items: center;
  gap: var(--sc-space-sm);
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.item-related {
  color: var(--sc-primary);
}

.item-read-tag {
  margin-left: auto;
  color: var(--sc-text-muted);
}

.item-unread-tag {
  margin-left: auto;
  color: var(--sc-primary);
}

.bell-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--sc-space-md);
}
</style>
