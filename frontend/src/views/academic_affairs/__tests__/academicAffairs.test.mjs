import test from 'node:test'
import assert from 'node:assert/strict'

import {
  THESIS_STATUS_LABELS,
  THESIS_STATUS_VALUES,
  formatBooleanFlag,
  formatDateTime,
  formatNullable,
  formatPassed,
  thesisStatusLabel,
} from '../format.ts'
import {
  canPreviewRectification,
  canPreviewResultFile,
  isValidStudentCount,
  resolveSchoolProfileFirstLogin,
  shouldRefreshAfterConflict,
} from '../logic.ts'
import {
  DOWNLOAD_URL_REVOKE_DELAY_MS,
  INLINE_URL_MAX_LIFETIME_MS,
  VIEWER_CLOSE_POLL_MS,
  downloadBlob,
  prepareInlineViewer,
  showBlobInViewer,
  withPdfExtension,
} from '../pdf.ts'

function createFakeBrowser({ popupAllowed = true } = {}) {
  const calls = []
  let nextTimerId = 1
  const timeouts = new Map()
  const intervals = new Map()
  const viewer = {
    closed: false,
    opener: {},
    location: { href: 'about:blank' },
    document: { title: '', body: { textContent: '' } },
    close() { viewer.closed = true },
  }
  const anchor = {
    href: '',
    download: '',
    target: 'about:blank',
    click() { calls.push(['anchor.click', anchor.download, anchor.href, anchor.target]) },
    remove() { calls.push(['anchor.remove']) },
  }
  const adapter = {
    openWindow(url, target) {
      calls.push(['openWindow', url, target])
      return popupAllowed ? viewer : null
    },
    createObjectURL(blob) {
      calls.push(['createObjectURL', blob.type])
      return 'blob:academic-affairs-test'
    },
    revokeObjectURL(url) { calls.push(['revokeObjectURL', url]) },
    createAnchor() { return anchor },
    appendToBody(node) { calls.push(['appendToBody', node === anchor]) },
    setTimeout(handler, ms) {
      const id = nextTimerId++
      timeouts.set(id, { handler, ms })
      return id
    },
    clearTimeout(id) { timeouts.delete(id) },
    setInterval(handler, ms) {
      const id = nextTimerId++
      intervals.set(id, { handler, ms })
      return id
    },
    clearInterval(id) { intervals.delete(id) },
  }
  return {
    adapter,
    viewer,
    anchor,
    calls,
    timeouts,
    intervals,
    fireTimeouts() {
      for (const [id, timer] of [...timeouts]) {
        timeouts.delete(id)
        timer.handler()
      }
    },
    fireIntervals() {
      for (const timer of [...intervals.values()]) timer.handler()
    },
  }
}

test('naive UTC 时间按四川本地时间（UTC+8）展示，显式偏移不重复换算', () => {
  assert.equal(formatDateTime('2026-12-25T09:00:00'), '2026-12-25 17:00')
  assert.equal(formatDateTime('2026-12-25 09:00:00'), '2026-12-25 17:00')
  assert.equal(formatDateTime('2026-12-25T09:00:00.123456'), '2026-12-25 17:00')
  assert.equal(formatDateTime('2026-12-25T16:30:00'), '2026-12-26 00:30')
  assert.equal(formatDateTime('2026-12-25T09:00:00Z'), '2026-12-25 17:00')
  assert.equal(formatDateTime('2026-12-25T17:00:00+08:00'), '2026-12-25 17:00')
  assert.equal(formatDateTime(null), '—')
  assert.equal(formatDateTime(''), '—')
  assert.equal(formatDateTime('not-a-date'), '—')
})

test('状态文案与后端权威枚举逐字一致且覆盖完整 14 态', () => {
  assert.equal(THESIS_STATUS_VALUES.length, 14)
  assert.deepEqual(THESIS_STATUS_LABELS, {
    DRAFT: '草稿',
    PENDING_SCHOOL: '待教务处审核',
    RETURNED: '教务处退回修改',
    SUBMITTED: '已上报评估院',
    NOT_SAMPLED: '未抽中',
    SAMPLED: '已抽中待派发',
    REVIEWING: '专家评审中',
    REVIEWED_PENDING: '评审完成待组长反馈',
    PASSED: '已通过',
    FAILED: '未通过',
    RECHECK_APPLIED: '复审申请中',
    RECTIFYING: '学院整改中',
    RECTIFIED: '整改已完成',
    RECTIFIED_CLOSED: '整改验收已关闭',
  })
  assert.equal(thesisStatusLabel('PENDING_SCHOOL'), '待教务处审核')
  assert.equal(thesisStatusLabel('RETURNED'), '教务处退回修改')
  assert.equal(thesisStatusLabel('RECHECK_APPLIED'), '复审申请中')
  assert.equal(thesisStatusLabel('UNKNOWN_X'), 'UNKNOWN_X')
})

test('八键专家字段的布尔与空值展示明确区分 false 与未提供', () => {
  assert.equal(formatPassed(true), '通过')
  assert.equal(formatPassed(false), '未通过')
  assert.equal(formatPassed(null), '未提供')
  assert.equal(formatBooleanFlag(true), '是')
  assert.equal(formatBooleanFlag(false), '否')
  assert.equal(formatBooleanFlag(undefined), '未提供')
  assert.equal(formatNullable(0), '0')
  assert.equal(formatNullable('', '未填写评语'), '未填写评语')
  assert.equal(formatNullable(null), '—')
})

test('学校信息首登模式只由服务端 onboarding 或初始档案状态决定', () => {
  assert.equal(resolveSchoolProfileFirstLogin('school_profile', true), false)
  assert.equal(resolveSchoolProfileFirstLogin('school_profile', false), true)
  assert.equal(resolveSchoolProfileFirstLogin('school_profile', null), true)
  assert.equal(resolveSchoolProfileFirstLogin(null, null), false)
  assert.equal(resolveSchoolProfileFirstLogin(null, false), true)
  assert.equal(resolveSchoolProfileFirstLogin(null, true), false)
  assert.equal(resolveSchoolProfileFirstLogin(undefined, null), false)
  assert.equal(resolveSchoolProfileFirstLogin('change_password', true), false)
})

test('在校学生规模仅接受 1..2147483647 的整数', () => {
  assert.equal(isValidStudentCount(0), false)
  assert.equal(isValidStudentCount(-1), false)
  assert.equal(isValidStudentCount(1.5), false)
  assert.equal(isValidStudentCount('1'), false)
  assert.equal(isValidStudentCount(null), false)
  assert.equal(isValidStudentCount(1), true)
  assert.equal(isValidStudentCount(2_147_483_647), true)
  assert.equal(isValidStudentCount(2_147_483_648), false)
})

test('结果详情预览入口与后端 preview_pdf 状态/角色/版本约束一致', () => {
  const pendingMain = { file_role: 'main_thesis', is_current: true, original_name: '主稿.pdf' }
  const pendingReport = { file_role: 'plagiarism_report', is_current: true, original_name: '查重报告.PDF' }
  const attachment = { file_role: 'attachment', is_current: true, original_name: '附件.pdf' }
  const rectificationV2 = { file_role: 'rectification_thesis', version: 2, is_current: true, original_name: '整改稿.pdf' }
  assert.equal(canPreviewResultFile('PENDING_SCHOOL', pendingMain), true)
  assert.equal(canPreviewResultFile('PENDING_SCHOOL', pendingReport), true)
  assert.equal(canPreviewResultFile('PENDING_SCHOOL', attachment), false)
  assert.equal(canPreviewResultFile('PENDING_SCHOOL', { ...pendingMain, is_current: false }), false)
  assert.equal(canPreviewResultFile('PENDING_SCHOOL', { ...pendingMain, original_name: '主稿.docx' }), false)
  for (const status of ['DRAFT', 'RETURNED', 'SUBMITTED', 'PASSED', 'FAILED', 'RECTIFIED_CLOSED']) {
    assert.equal(canPreviewResultFile(status, pendingMain), false, status)
  }
  const submittedV2 = [{ status: 'submitted', submit_version: 2 }]
  assert.equal(canPreviewResultFile('RECTIFIED', rectificationV2, submittedV2), true)
  assert.equal(canPreviewResultFile('RECTIFIED', { ...rectificationV2, version: 1 }, submittedV2), false)
  assert.equal(canPreviewResultFile('RECTIFIED', rectificationV2, [{ status: 'pending', submit_version: 2 }]), false)
  assert.equal(canPreviewResultFile('RECTIFIED', rectificationV2, [{ status: 'closed', submit_version: 2 }]), false)
  assert.equal(canPreviewResultFile('RECTIFIED', rectificationV2, []), false)
  assert.equal(canPreviewResultFile('RECTIFIED', pendingMain, submittedV2), false)
})

test('整改单仅 submitted 可预览，关闭归档与待提交均隐藏入口；退回冲突只在 409 时刷新', () => {
  assert.equal(canPreviewRectification('submitted'), true)
  assert.equal(canPreviewRectification('pending'), false)
  assert.equal(canPreviewRectification('closed'), false)
  assert.equal(shouldRefreshAfterConflict(409), true)
  assert.equal(shouldRefreshAfterConflict(400), false)
  assert.equal(shouldRefreshAfterConflict(500), false)
  assert.equal(shouldRefreshAfterConflict(null), false)
})

test('PDF 扩展名只补一次，已有 .pdf 不重复拼接', () => {
  assert.equal(withPdfExtension('论文-正文.pdf'), '论文-正文.pdf')
  assert.equal(withPdfExtension('论文-正文.PDF'), '论文-正文.PDF')
  assert.equal(withPdfExtension('论文-正文'), '论文-正文.pdf')
  assert.equal(withPdfExtension('   '), '论文预览.pdf')
  assert.equal(withPdfExtension('', '默认.pdf'), '默认.pdf')
})

test('inline 预览在请求前同步开窗；被弹窗拦截时返回 null 且不创建下载', () => {
  const ok = createFakeBrowser({ popupAllowed: true })
  const viewer = prepareInlineViewer(ok.adapter)
  assert.equal(viewer, ok.viewer)
  assert.deepEqual(ok.calls[0], ['openWindow', 'about:blank', '_blank'])
  assert.equal(ok.viewer.opener, null)
  assert.equal(ok.viewer.document.title, 'PDF 预览加载中')
  assert.equal(ok.viewer.document.body.textContent, 'PDF 正在加载，请稍候…')
  assert.equal(ok.anchor.download, '')

  const blocked = createFakeBrowser({ popupAllowed: false })
  assert.equal(prepareInlineViewer(blocked.adapter), null)
  assert.equal(blocked.calls.some(([name]) => name === 'createObjectURL'), false)
  assert.equal(blocked.calls.some(([name]) => name.startsWith('anchor.')), false)
})

test('inline 预览把完整 PDF Blob URL 交给浏览器内联打开，不触发下载并在关闭后释放 URL', () => {
  const fake = createFakeBrowser()
  const viewer = prepareInlineViewer(fake.adapter)
  const pdf = new Blob(['%PDF-1.4'], { type: 'application/pdf' })
  assert.equal(showBlobInViewer(pdf, viewer, fake.adapter), true)
  assert.deepEqual(fake.calls.find(([name]) => name === 'createObjectURL'), ['createObjectURL', 'application/pdf'])
  assert.equal(fake.viewer.location.href, 'blob:academic-affairs-test')
  assert.equal(fake.anchor.download, '')
  assert.equal(fake.calls.some(([name]) => name.startsWith('anchor.')), false)
  assert.equal(fake.intervals.size, 1)
  assert.equal(fake.timeouts.size, 1)
  assert.equal([...fake.timeouts.values()][0].ms, INLINE_URL_MAX_LIFETIME_MS)
  assert.equal([...fake.intervals.values()][0].ms, VIEWER_CLOSE_POLL_MS)

  assert.equal(fake.calls.some(([name]) => name === 'revokeObjectURL'), false)
  fake.viewer.close()
  fake.fireIntervals()
  assert.equal(fake.intervals.size, 0)
  assert.equal(fake.timeouts.size, 0)
  const revokes = fake.calls.filter(([name]) => name === 'revokeObjectURL')
  assert.deepEqual(revokes, [['revokeObjectURL', 'blob:academic-affairs-test']])
})

test('inline 预览窗口超时未关闭时最迟 5 分钟释放 URL，且重复释放只执行一次', () => {
  const fake = createFakeBrowser()
  const viewer = prepareInlineViewer(fake.adapter)
  showBlobInViewer(new Blob(['%PDF-1.4'], { type: 'application/pdf' }), viewer, fake.adapter)
  fake.viewer.closed = false
  fake.fireTimeouts()
  fake.fireIntervals()
  const revokes = fake.calls.filter(([name]) => name === 'revokeObjectURL')
  assert.equal(revokes.length, 1)
  assert.equal(fake.intervals.size, 0)
})

test('附件导出/打包下载通过 anchor.download 触发下载并在延迟后释放 URL', () => {
  const fake = createFakeBrowser()
  const blob = new Blob(['%PDF-1.4'], { type: 'application/pdf' })
  downloadBlob(blob, '评议报告-P-001.pdf', fake.adapter)
  assert.equal(fake.anchor.href, 'blob:academic-affairs-test')
  assert.equal(fake.anchor.download, '评议报告-P-001.pdf')
  assert.equal(fake.anchor.target, '')
  assert.deepEqual(
    fake.calls.filter(([name]) => name === 'appendToBody' || name === 'anchor.click' || name === 'anchor.remove'),
    [
      ['appendToBody', true],
      ['anchor.click', '评议报告-P-001.pdf', 'blob:academic-affairs-test', ''],
      ['anchor.remove'],
    ],
  )
  assert.equal(fake.timeouts.size, 1)
  assert.equal([...fake.timeouts.values()][0].ms, DOWNLOAD_URL_REVOKE_DELAY_MS)
  assert.equal(fake.calls.some(([name]) => name === 'revokeObjectURL'), false)
  fake.fireTimeouts()
  assert.deepEqual(fake.calls.filter(([name]) => name === 'revokeObjectURL'), [['revokeObjectURL', 'blob:academic-affairs-test']])
})
