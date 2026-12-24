export interface PdfBrowserAdapter {
  openWindow: (url: string, target: string) => Window | null
  createObjectURL: (blob: Blob) => string
  revokeObjectURL: (url: string) => void
  createAnchor: () => HTMLAnchorElement
  appendToBody: (node: HTMLElement) => void
  setTimeout: (handler: () => void, timeout: number) => number
  clearTimeout: (id: number) => void
  setInterval: (handler: () => void, timeout: number) => number
  clearInterval: (id: number) => void
}

export const VIEWER_CLOSE_POLL_MS = 500
export const INLINE_URL_MAX_LIFETIME_MS = 5 * 60 * 1000
export const DOWNLOAD_URL_REVOKE_DELAY_MS = 1000

export function createBrowserPdfAdapter(): PdfBrowserAdapter {
  return {
    openWindow: (url, target) => window.open(url, target),
    createObjectURL: (blob) => URL.createObjectURL(blob),
    revokeObjectURL: (url) => URL.revokeObjectURL(url),
    createAnchor: () => document.createElement('a'),
    appendToBody: (node) => document.body.appendChild(node),
    setTimeout: (handler, timeout) => window.setTimeout(handler, timeout),
    clearTimeout: (id) => window.clearTimeout(id),
    setInterval: (handler, timeout) => window.setInterval(handler, timeout),
    clearInterval: (id) => window.clearInterval(id),
  }
}

/** 文件名已有 .pdf（不区分大小写）时不重复拼接；空名称回退默认名。 */
export function withPdfExtension(name: string, fallback = '论文预览.pdf'): string {
  const trimmed = name.trim()
  if (!trimmed) return fallback
  return /\.pdf$/i.test(trimmed) ? trimmed : `${trimmed}.pdf`
}

/** 在发起网络请求前同步打开预览窗口，避免异步回调中 window.open 被浏览器弹窗策略拦截。 */
export function prepareInlineViewer(adapter: PdfBrowserAdapter = createBrowserPdfAdapter()): Window | null {
  const viewer = adapter.openWindow('about:blank', '_blank')
  if (!viewer) return null
  try {
    viewer.opener = null
    viewer.document.title = 'PDF 预览加载中'
    viewer.document.body.textContent = 'PDF 正在加载，请稍候…'
  } catch {
    // 个别浏览器不允许写入新窗口占位文档，不影响后续定位到 Blob URL。
  }
  return viewer
}

/**
 * inline 预览：把完整 application/pdf Blob URL 交给新窗口内联打开，不创建下载链接、不设置 download。
 * URL 在预览窗口关闭后释放；若窗口长时间未关闭，则最迟 5 分钟释放。
 */
export function showBlobInViewer(
  blob: Blob,
  viewer: Window,
  adapter: PdfBrowserAdapter = createBrowserPdfAdapter(),
): boolean {
  if (viewer.closed) return false
  const url = adapter.createObjectURL(blob)
  try {
    viewer.location.href = url
  } catch {
    adapter.revokeObjectURL(url)
    return false
  }
  let released = false
  let pollId = 0
  let maxLifetimeId = 0
  const release = () => {
    if (released) return
    released = true
    adapter.clearInterval(pollId)
    adapter.clearTimeout(maxLifetimeId)
    adapter.revokeObjectURL(url)
  }
  pollId = adapter.setInterval(() => {
    if (viewer.closed) release()
  }, VIEWER_CLOSE_POLL_MS)
  maxLifetimeId = adapter.setTimeout(release, INLINE_URL_MAX_LIFETIME_MS)
  return true
}

/** 附件导出/打包下载：唯一会设置 anchor.download 并触发点击下载的路径。 */
export function downloadBlob(
  blob: Blob,
  filename: string,
  adapter: PdfBrowserAdapter = createBrowserPdfAdapter(),
): void {
  const url = adapter.createObjectURL(blob)
  const anchor = adapter.createAnchor()
  anchor.href = url
  anchor.download = filename
  anchor.target = ''
  adapter.appendToBody(anchor)
  anchor.click()
  anchor.remove()
  adapter.setTimeout(() => adapter.revokeObjectURL(url), DOWNLOAD_URL_REVOKE_DELAY_MS)
}
