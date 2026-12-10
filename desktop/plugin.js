import * as sdk from '@hermes/plugin-sdk'
import React, { useEffect, useMemo, useRef, useState } from 'react'

const h = React.createElement
const { Button, ROUTES_AREA, host } = sdk
const SIDEBAR_NAV_AREA = 'sidebar.nav'
const MEMORY_NOTICE_PREFIX = 'plugin-message:hermes-group-project-binding:'
const MEMORY_NOTICE_DEDUP_MS = 10000
const recentMemoryNoticeTexts = new Map()

function claimMemoryNotice(text) {
  const now = Date.now()
  for (const [key, seenAt] of recentMemoryNoticeTexts) {
    if (now - seenAt > MEMORY_NOTICE_DEDUP_MS) recentMemoryNoticeTexts.delete(key)
  }
  if (recentMemoryNoticeTexts.has(text)) return false
  recentMemoryNoticeTexts.set(text, now)
  return true
}

function forwardMemoryStatusNotice(event) {
  const payload = event?.payload ?? {}
  const key = String(payload.key ?? payload.id ?? '')
  const text = String(payload.text ?? '').trim()
  if (!key.startsWith(MEMORY_NOTICE_PREFIX) || !text || !text.includes('L1 已写入') || typeof host.notify !== 'function') return
  if (!claimMemoryNotice(text)) return
  host.notify({
    id: key,
    kind: 'info',
    message: text,
    durationMs: 8000,
    persistent: false,
  })
}

const MEMORY_STATUS_TERMINAL = new Set(['updated', 'no_change', 'failed', 'unknown_timeout'])

function memoryStatusGroupKey(row) {
  const key = row?.key ?? {}
  return [key.room_id, key.authority_epoch, key.source_event_seq, key.binding_revision].join(':')
}

function memoryStatusNotice(rows) {
  const ordered = [...rows].sort((a, b) => String(a?.key?.member_id ?? '').localeCompare(String(b?.key?.member_id ?? '')))
  const complete = ordered.length > 0 && ordered.every(row => MEMORY_STATUS_TERMINAL.has(row?.status))
  const written = ordered
    .filter(row => row?.status === 'updated')
    .map(row => {
      const member = row?.key?.member_id ?? '未知角色'
      const preview = Array.isArray(row?.notice_previews)
        ? row.notice_previews.find(item => item?.text)?.text
        : ''
      if (preview) return `${member} · ${preview}`
      const count = Array.isArray(row?.new_ids) && row.new_ids.length > 0 ? row.new_ids.length : 1
      return `${member} ${count} 条`
    })
  return {
    text: complete && written.length ? `🧠 L1 已写入：${written.join('、')}` : '',
    complete,
    shouldNotify: complete && written.length > 0,
  }
}

function startMemoryStatusToastPoller() {
  if (typeof host.notify !== 'function' || typeof host.request !== 'function') return () => {}
  const states = new Map()
  let initialized = false
  let stopped = false

  const tick = async () => {
    if (stopped) return
    try {
      const roomRows = await rooms()
      const responses = await Promise.all(roomRows.slice(0, 100).map(async room => {
        try {
          const value = await groupQuery(room.room_id, { action: 'memory-status', limit: 50 })
          return { roomId: room.room_id, rows: memoryStatusItems(value) }
        } catch {
          return { roomId: room.room_id, rows: [] }
        }
      }))
      const seen = new Set()
      for (const response of responses) {
        const groups = new Map()
        for (const row of response.rows) {
          const group = memoryStatusGroupKey(row)
          if (!group) continue
          const bucket = groups.get(group) ?? []
          bucket.push(row)
          groups.set(group, bucket)
        }
        for (const [group, rows] of groups) {
          const { text, complete, shouldNotify } = memoryStatusNotice(rows)
          const id = `hermes-memory-status:${group}`
          const state = `${complete ? 'complete' : 'processing'}:${shouldNotify ? text : 'silent'}`
          seen.add(id)
          if (!initialized || states.get(id) === state) {
            states.set(id, state)
            continue
          }
          states.set(id, state)
          if (!shouldNotify || !claimMemoryNotice(text)) continue
          host.notify({ id, kind: 'info', message: text, durationMs: 8000, persistent: false })
        }
      }
      for (const id of states.keys()) if (!seen.has(id)) states.delete(id)
      initialized = true
    } catch {
      // The panel remains the source of truth while a profile/session is unavailable.
    }
  }

  const timer = setInterval(() => { void tick() }, 3000)
  void tick()
  return () => { stopped = true; clearInterval(timer) }
}

function createRequestEpoch() {
  let current = 0
  return {
    next() {
      current += 1
      return current
    },
    isCurrent(value) {
      return value === current
    },
  }
}

function createSetupRequestId() {
  if (typeof globalThis.crypto?.randomUUID === 'function') return globalThis.crypto.randomUUID()
  return `setup-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

function parseCommandReply(reply) {
  let value = reply
  for (let depth = 0; depth < 5; depth += 1) {
    if (typeof value === 'string') {
      const text = value.replace(/\u001b\[[0-?]*[ -/]*[@-~]/g, '').trim()
      if (text.startsWith('Plugin command error:')) throw new Error(text)
      try {
        value = JSON.parse(text)
        continue
      } catch {
        for (const [open, close] of [['{', '}'], ['[', ']']]) {
          const start = text.indexOf(open)
          const end = text.lastIndexOf(close)
          if (start < 0 || end <= start) continue
          try {
            value = JSON.parse(text.slice(start, end + 1))
            break
          } catch {
            // Try the next JSON container shape before keeping the text.
          }
        }
        if (typeof value !== 'string') continue
        return value
      }
    }
    if (!value || typeof value !== 'object') return value
    if (value.proposal || value.assets || value.statuses || value.confirmed) return value
    if (value.output !== undefined && value.output !== null && value.output !== '') {
      value = value.output
      continue
    }
    if (value.result !== undefined && value.result !== null) {
      value = value.result
      continue
    }
    if (value.value !== undefined && value.value !== null) {
      value = value.value
      continue
    }
    let unwrapped = false
    for (const key of ['data', 'payload', 'response', 'body']) {
      if (value[key] !== undefined && value[key] !== null) {
        value = value[key]
        unwrapped = true
        break
      }
    }
    if (unwrapped) continue
    return value
  }
  return value
}

function memoryAssetItems(value) {
  const candidates = [value, value?.result, value?.output, value?.result?.output]
  for (const candidate of candidates) {
    let parsed = candidate
    if (typeof parsed === 'string') {
      try {
        parsed = JSON.parse(parsed)
      } catch {
        continue
      }
    }
    if (Array.isArray(parsed?.assets)) return parsed.assets
  }
  return []
}

function memoryStatusItems(value) {
  const candidates = [value, value?.result, value?.output, value?.result?.output]
  for (const candidate of candidates) {
    let parsed = candidate
    if (typeof parsed === 'string') {
      try {
        parsed = JSON.parse(parsed)
      } catch {
        continue
      }
    }
    if (Array.isArray(parsed?.statuses)) return parsed.statuses
  }
  return []
}

function memoryAssetUpdatedAt(asset) {
  const milliseconds = asset?.updated_at_ms
  if (typeof milliseconds === 'number' && Number.isFinite(milliseconds) && milliseconds > 0) {
    const date = new Date(milliseconds)
    if (Number.isFinite(date.getTime())) return date.toLocaleString()
  }
  for (const value of [asset?.last_updated, asset?.updated_at]) {
    if (typeof value !== 'string' || !value.trim()) continue
    const date = new Date(value)
    if (Number.isFinite(date.getTime())) return date.toLocaleString()
  }
  return '未提供'
}

function memoryContentUpdatedAt(asset) {
  const update = asset?.l1_content_update
  if (update?.status === 'updated') {
    const date = typeof update.updated_at === 'string' ? new Date(update.updated_at) : null
    return date && Number.isFinite(date.getTime()) ? date.toLocaleString() : '未提供内容时间'
  }
  if (update?.status === 'empty') return '暂无 L1 内容'
  if (update?.status === 'error') return '查询失败，请刷新重试'
  if (update?.status === 'unavailable') {
    return update.reason === 'no_native_source' ? '无原生内容来源' : '未提供内容时间'
  }
  return '尚未查询'
}

const PANEL_STYLE = {
  padding: 24,
  maxWidth: 820,
  margin: '0 auto',
  color: '#1f2937',
  lineHeight: 1.45,
}

const FIELD_STYLE = {
  margin: '0 0 18px',
}

const SELECT_STYLE = {
  display: 'block',
  width: '100%',
  minHeight: 44,
  padding: '9px 38px 9px 12px',
  fontSize: 15,
  lineHeight: 1.4,
  color: '#111827',
  backgroundColor: '#fff',
  border: '1px solid #9ca3af',
  borderRadius: 8,
  boxSizing: 'border-box',
}

const SECTION_STYLE = {
  margin: '20px 0',
  padding: '18px 18px 2px',
  border: '1px solid #d1d5db',
  borderRadius: 10,
  backgroundColor: '#f9fafb',
}

const SETUP_STATUS_COPY = {
  created: '已创建，尚未绑定',
  refresh: '需要重新读取',
}

const TASK_FORM_INITIAL = {
  title: '',
  description: '',
  source_type: 'manual',
  source_url: '',
  risk_level: 'low',
}

const AGENT_FORM_INITIAL = {
  name: '',
  description: '',
  prompt: '',
  skill_source_mode: 'local',
  skill_policy_invalid: false,
  visibility: 'private',
  role_in_task: '',
}

function SelectField({ label, hint, value, onChange, disabled, children }) {
  return h('div', { style: FIELD_STYLE },
    h('label', { style: { display: 'block', fontWeight: 600, fontSize: 14, marginBottom: 6 } }, label),
    h('select', {
      value,
      disabled,
      onChange,
      'aria-label': label,
      style: {
        ...SELECT_STYLE,
        color: value ? '#111827' : '#6b7280',
        backgroundColor: disabled ? '#f3f4f6' : '#fff',
      },
    }, children),
    hint && h('div', { style: { marginTop: 5, fontSize: 12, color: '#6b7280' } }, hint),
  )
}

const sessionParams = { include_hidden: true, limit: 200 }

function matchingSession(sessions, roomId) {
  return sessions.find(item => item?.source === 'bot_room' && (
    item?.room_id === roomId ||
    item?.chat_id === roomId ||
    item?.title === `Group: ${roomId}` ||
    item?.root_title === `Group: ${roomId}` ||
    item?.title?.includes(roomId)
  ))
}

async function locateGroupSession(roomId) {
  const diagnostics = []
  const lookupParams = { ...sessionParams, title: `Group: ${roomId}` }
  const active = await host.request('session.list', lookupParams)
  const activeSessions = active?.sessions ?? active?.items ?? []
  const activeMatch = matchingSession(activeSessions, roomId)
  diagnostics.push(`profile=${host.state?.profile?.get?.() ?? '<unknown>'};session_total=${activeSessions.length};bot_room=${activeSessions.filter(item => item?.source === 'bot_room').length}`)
  if (activeMatch) return { route: null, session: activeMatch, diagnostics }

  if (typeof host.profileRoutes === 'function' && typeof host.requestProfile === 'function') {
    let routes = []
    try {
      routes = await host.profileRoutes()
    } catch (error) {
      diagnostics.push(`profile_routes_error=${String(error)}`)
    }
    for (const route of routes) {
      try {
        const listing = await host.requestProfile(route, 'session.list', lookupParams, 60000)
        const sessions = listing?.sessions ?? listing?.items ?? []
        const label = route?.targetProfile ?? route?.profile ?? '<unknown>'
        diagnostics.push(`route=${label};session_total=${sessions.length};bot_room=${sessions.filter(item => item?.source === 'bot_room').length}`)
        const match = matchingSession(sessions, roomId)
        if (match) return { route, session: match, diagnostics }
      } catch (error) {
        diagnostics.push(`route=${route?.targetProfile ?? route?.profile ?? '<unknown>'};error=${String(error)}`)
      }
    }
  }
  return { route: null, session: null, diagnostics }
}

async function groupQuery(roomId, payload) {
  const located = await locateGroupSession(roomId)
  const session = located.session
  if (!session?.session_id) {
    const diagnostic = located.diagnostics.join(' | ')
    console.warn('[hermes-group-project-binding] session lookup failed', { roomId, diagnostic })
    throw new Error(`当前群没有可用的 Hermes 会话（${diagnostic}）`)
  }
  const method = 'plugin.hermes-group-project-binding.group-binding.query'
  const params = { ...payload, room_id: roomId, session_id: session.session_id }
  const reply = located.route
    ? await host.requestProfile(located.route, method, params, 60000)
    : await host.request(method, params, 60000)
  return parseCommandReply(reply)
}

async function groupOwnerSubmit(roomId, payload) {
  const located = await locateGroupSession(roomId)
  const session = located.session
  if (!session?.session_id) {
    const diagnostic = located.diagnostics.join(' | ')
    throw new Error(`当前群没有可用的 Hermes 会话（${diagnostic}）`)
  }
  const method = 'plugin.hermes-group-project-binding.group-binding.submit'
  const params = { ...payload, room_id: roomId, session_id: session.session_id }
  const reply = located.route
    ? await host.requestProfile(located.route, method, params, 60000)
    : await host.request(method, params, 60000)
  return parseCommandReply(reply)
}

async function groupOwnerMemory(roomId, payload) {
  const located = await locateGroupSession(roomId)
  const session = located.session
  if (!session?.session_id) {
    const diagnostic = located.diagnostics.join(' | ')
    throw new Error(`当前群没有可用的 Hermes 会话（${diagnostic}）`)
  }
  const method = 'plugin.hermes-group-project-binding.group-binding.memory'
  const params = { ...payload, room_id: roomId, session_id: session.session_id }
  const reply = located.route
    ? await host.requestProfile(located.route, method, params, 60000)
    : await host.request(method, params, 60000)
  return parseCommandReply(reply)
}

async function groupOwnerSetup(roomId, payload) {
  const located = await locateGroupSession(roomId)
  const session = located.session
  if (!session?.session_id) {
    const diagnostic = located.diagnostics.join(' | ')
    throw new Error(`当前群没有可用的 Hermes 会话（${diagnostic}）`)
  }
  const method = 'plugin.hermes-group-project-binding.group-binding.setup'
  const params = { ...payload, room_id: roomId, session_id: session.session_id }
  const reply = located.route
    ? await host.requestProfile(located.route, method, params, 60000)
    : await host.request(method, params, 60000)
  return parseCommandReply(reply)
}

async function groupOwnerAgent(roomId, payload) {
  const located = await locateGroupSession(roomId)
  const session = located.session
  if (!session?.session_id) throw new Error('当前群没有可用的 Hermes 会话')
  const method = 'plugin.hermes-group-project-binding.group-binding.agent'
  const params = { ...payload, room_id: roomId, session_id: session.session_id }
  const reply = located.route
    ? await host.requestProfile(located.route, method, params, 60000)
    : await host.request(method, params, 60000)
  return parseCommandReply(reply)
}

function agentRefreshCopy(refresh) {
  if (!refresh || refresh.status === 'pending') {
    return `资料已保存；腾讯已确认刷新 ${refresh?.refreshed ?? 0}/${refresh?.total ?? 0} 个已绑定会话缓存。其余会话尚待同步，可重试刷新。`
  }
  if (refresh.status === 'no_sessions') return '资料已保存；未发现已绑定会话。新初始化的腾讯会话会读取新资料。'
  return `资料已保存；腾讯已确认刷新 ${refresh.refreshed} 个已绑定会话缓存。`
}

const SHARED_MEMORY_GUIDANCE = '遵循本轮插件提供的当前身份和公共记忆写入权限。用户明确要求保存公共约定、项目事实或工作目录时，调用 group_shared_memory_save；工具未展开时先使用 tool_search。通过 group_shared_memory_status 查询状态，区分已接收、提取中和共享读取已验证。此说明本身不授予权限。'

const SKILL_SOURCE_OPEN_MARKER = '<!-- hermes-skill-sources:'
const SKILL_SOURCE_CLOSE_MARKER = '<!-- /hermes-skill-sources -->'

function parseSkillSourcePolicy(prompt) {
  const value = String(prompt ?? '')
  const openings = [...value.matchAll(/<!-- hermes-skill-sources:/g)]
  const closings = [...value.matchAll(/<!-- \/hermes-skill-sources -->/g)]
  if (!openings.length && !closings.length) return { status: 'absent', prompt: value, mode: 'local' }
  if (openings.length !== 1 || closings.length !== 1) return { status: 'invalid', prompt: value, enabled: false }

  const blocks = [...value.matchAll(/<!-- hermes-skill-sources:(?:(v1):(tencent|local\+tencent)|(v2):(local|both|hub)) -->\r?\n[\s\S]*?\r?\n<!-- \/hermes-skill-sources -->/g)]
  if (blocks.length !== 1) return { status: 'invalid', prompt: value, enabled: false }

  const block = blocks[0]
  const start = block.index
  const end = start + block[0].length
  const newline = value.includes('\r\n') ? '\r\n' : '\n'
  const before = value.slice(0, start)
  const after = value.slice(end)
  const left = before.replace(/(?:\r?\n){1,2}$/, '')
  const right = after.replace(/^(?:\r?\n){1,2}/, '')
  const promptWithoutPolicy = left && right
    ? `${left}${newline}${newline}${right}`
    : left || right
  const version = block[1] ? 'v1' : 'v2'
  const mode = version === 'v1'
    ? (block[2] === 'tencent' ? 'hub' : 'both')
    : block[4]

  return {
    status: 'valid',
    prompt: promptWithoutPolicy,
    version,
    mode,
    start,
    end,
    block: block[0],
    left,
    right,
  }
}

function skillSourcePolicyBlock(mode, newline = '\n') {
  const instructions = {
    local: '技能来源偏好为本地技能池；处理相关任务时，主动考虑并使用当前 Profile 配置的本地 Hermes 技能；不要主动检索 Memory Hub 技能。不要每轮全量扫描或加载技能池。',
    both: '需要技能时，先查找并使用相关的本地 Hermes 技能；本地缺少所需流程时，再用 Memory Hub 补充。不要每轮全量扫描或加载任一技能池。',
    hub: '技能来源偏好为 Memory Hub；处理相关任务时优先搜索并使用 Memory Hub 技能；除非用户要求或相关云端技能不可用，否则不要主动扫描或加载本地 Hermes 技能。',
  }
  if (!Object.hasOwn(instructions, mode)) throw new Error(`Unsupported skill source mode: ${mode}`)
  return `${SKILL_SOURCE_OPEN_MARKER}v2:${mode} -->${newline}${instructions[mode]}${newline}${SKILL_SOURCE_CLOSE_MARKER}`
}

function setSkillSourcePolicy(prompt, mode) {
  const value = String(prompt ?? '')
  const parsed = parseSkillSourcePolicy(value)
  if (parsed.status === 'invalid') return value
  const newline = value.includes('\r\n') ? '\r\n' : '\n'
  const block = skillSourcePolicyBlock(mode, newline)
  if (parsed.status === 'valid') return `${value.slice(0, parsed.start)}${block}${value.slice(parsed.end)}`
  if (!value) return block
  const separator = value.endsWith(`${newline}${newline}`) ? '' : value.endsWith(newline) ? newline : `${newline}${newline}`
  return `${value}${separator}${block}`
}

function setSkillSourcePolicyAtOriginalPosition(prompt, originalPolicy, mode) {
  const value = String(prompt ?? '')
  if (originalPolicy?.status !== 'valid') return setSkillSourcePolicy(value, mode)
  const newline = value.includes('\r\n') ? '\r\n' : '\n'
  const block = skillSourcePolicyBlock(mode, newline)
  const left = originalPolicy.left
  const right = originalPolicy.right

  const leftIndex = left ? value.lastIndexOf(left) : -1
  const rightIndex = right ? value.indexOf(right, leftIndex >= 0 ? leftIndex + left.length : 0) : -1
  if (rightIndex >= 0) {
    const beforeRight = value.slice(0, rightIndex)
    const existingSeparator = beforeRight.match(/(?:\r?\n)+$/)?.[0]
    const separator = existingSeparator || `${newline}${newline}`
    const prefix = existingSeparator
      ? beforeRight.slice(0, -existingSeparator.length)
      : beforeRight
    return `${prefix}${separator}${block}${separator}${value.slice(rightIndex)}`
  }

  if (left && leftIndex >= 0) {
    const afterLeftIndex = leftIndex + left.length
    const remainder = value.slice(afterLeftIndex)
    const existingSeparator = remainder.match(/^(?:\r?\n)+/)?.[0]
    const separator = existingSeparator || `${newline}${newline}`
    return `${value.slice(0, afterLeftIndex)}${separator}${block}${separator}${remainder.slice(existingSeparator?.length ?? 0)}`
  }

  if (right) {
    const rightIndex = value.indexOf(right)
    if (rightIndex >= 0) {
      const separator = `${newline}${newline}`
      return `${value.slice(0, rightIndex)}${block}${separator}${value.slice(rightIndex)}`
    }
  }

  return setSkillSourcePolicy(value, mode)
}

function promptForAgentCreate(prompt, mode) {
  const parsed = parseSkillSourcePolicy(prompt)
  return parsed.status === 'invalid' ? String(prompt ?? '') : setSkillSourcePolicy(prompt, mode)
}

function promptForAgentEditor(prompt) {
  const parsed = parseSkillSourcePolicy(prompt)
  return parsed.status === 'valid' ? parsed.prompt : String(prompt ?? '')
}

function promptForAgentSave(originalPrompt, editorPrompt, policy) {
  const original = parseSkillSourcePolicy(originalPrompt)
  const current = parseSkillSourcePolicy(editorPrompt)
  if (current.status === 'invalid') return String(originalPrompt ?? '')
  if (original.status === 'invalid' && editorPrompt === original.prompt) return String(originalPrompt ?? '')
  const mode = policy.mode ?? 'local'
  if (original.status === 'valid' && editorPrompt === original.prompt) {
    if (original.version === 'v2' && original.mode === mode && !policy.changed) return String(originalPrompt ?? '')
    return setSkillSourcePolicy(String(originalPrompt ?? ''), mode)
  }
  if (original.status === 'valid' && current.status === 'absent') {
    return setSkillSourcePolicyAtOriginalPosition(current.prompt, original, mode)
  }
  return setSkillSourcePolicy(current.prompt, mode)
}

function skillSourcePolicyState(prompt) {
  const policy = parseSkillSourcePolicy(prompt)
  return {
    mode: policy.status === 'valid' ? policy.mode : 'local',
    changed: false,
    invalid: policy.status === 'invalid',
    explicit: policy.status === 'valid',
  }
}

function skillSourceOptions() {
  return [
    h('option', { key: 'local', value: 'local' }, '本地技能池'),
    h('option', { key: 'both', value: 'both' }, '本地 + Memory Hub'),
    h('option', { key: 'hub', value: 'hub' }, 'Memory Hub'),
  ]
}

function sharedGuidanceSyncCopy(sync) {
  if (!sync || typeof sync.agents !== 'object' || !sync.agents) return 'Agent 协作说明同步状态未确认；请重试同步。'
  const agents = Object.entries(sync.agents)
  const saved = agents.filter(([, row]) => row.status === 'saved').length
  const unchanged = agents.filter(([, row]) => row.status === 'unchanged').length
  const failed = agents.filter(([, row]) => row.status === 'failed')
  const pending = agents.filter(([, row]) => row.status !== 'failed' && !['refreshed', 'no_sessions'].includes(row.refresh?.status)).length
  const complete = sync.status === 'complete' && failed.length === 0 && pending === 0
  const summary = `${complete ? 'Agent 协作说明同步已完成' : 'Agent 协作说明或会话刷新未完成'}（已保存 ${saved}，已一致 ${unchanged}，失败 ${failed.length}，会话刷新待完成 ${pending}）。`
  const failures = failed.map(([id, row]) => `${id}${row.error_code ? ' · ' + row.error_code : ''}`).join('；')
  return summary + (failures ? `失败 Agent：${failures}。` : '') + (complete ? '' : '可点击“同步 Agent 协作说明”重试。')
}

function memoryActionOutcomeUnknown(error) {
  const text = String(error)
  if (text.includes('Plugin command error:')) return false
  const code = String(error?.code ?? '')
  if (code) return /timeout|timedout|network|transport|connection|econn|abort|disconnect/i.test(code)
  return !/owner|auth/i.test(text)
}

function submissionBindingMatches(binding, proposal, memorySetup) {
  const scope = binding?.scope
  const expected = proposal?.scope
  if (!binding?.confirmed || binding.memory_sync_state !== 'confirmed' || !scope || !expected
      || scope.team_id !== expected.team_id || scope.task_id !== expected.task_id) return false
  if (!['space_id', 'room_id', 'authority_epoch'].every(key => scope[key] === expected[key])) return false
  const roles = Object.entries(expected.roles ?? {})
  if (!roles.length || roles.length !== Object.keys(scope.roles ?? {}).length) return false
  if (!roles.every(([memberId, role]) => scope.roles[memberId]?.task_link_id === role.task_link_id
      && scope.roles[memberId]?.agent_id === role.agent_id
      && scope.roles[memberId]?.conversation_id === role.conversation_id)) return false
  return memorySetup?.mode !== 'existing' || (scope.shared_memory_bindings ?? []).some(row =>
    row.memory_id === memorySetup.asset_id && row.purpose === memorySetup.purpose
      && Number(row.priority) === memorySetup.priority && row.enabled === memorySetup.enabled)
}

function AgentProfileEditor({ roomId, teamId, taskId, member, taskLinkId, onSaved }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [view, setView] = useState(null)
  const [fields, setFields] = useState({ name: '', description: '', prompt: '' })
  const [skillPolicy, setSkillPolicy] = useState({ mode: 'local', changed: false, invalid: false, explicit: false })
  const [status, setStatus] = useState('')
  const [refresh, setRefresh] = useState(null)
  const [saveError, setSaveError] = useState(false)
  const epoch = useRef(createRequestEpoch())
  const attempt = useRef(null)
  useEffect(() => () => { epoch.current.next() }, [])
  const target = { team_id: teamId, task_id: taskId, member_id: member.member_id, task_link_id: taskLinkId }
  const originalPromptText = view ? promptForAgentEditor(view.agent.prompt) : ''
  const dirty = view && (
    ['name', 'description'].some(key => fields[key] !== (view.agent[key] ?? ''))
    || fields.prompt !== originalPromptText
    || skillPolicy.changed
  )

  const changePrompt = value => {
    const parsed = parseSkillSourcePolicy(value)
    setFields(previous => ({ ...previous, prompt: parsed.status === 'valid' ? parsed.prompt : value }))
    setSkillPolicy(previous => {
      if (parsed.status === 'valid') return { mode: parsed.mode, changed: true, invalid: false, explicit: true }
      if (parsed.status === 'invalid') return { ...previous, invalid: true }
      if (previous.invalid) return { ...previous, invalid: false, explicit: false }
      return previous
    })
  }

  const load = async () => {
    const current = epoch.current.next()
    setOpen(true)
    setBusy(true)
    setView(null)
    setStatus('正在读取腾讯 Agent 最新资料…')
    setRefresh(null)
    setSaveError(false)
    attempt.current = null
    try {
      const result = await groupOwnerAgent(roomId, { ...target, action: 'get' })
      if (!epoch.current.isCurrent(current)) return
      if (!result?.agent?.agent_id || !result?.profile_digest) throw new Error('Agent 资料响应不完整')
      setView(result)
      setFields({ name: result.agent.name ?? '', description: result.agent.description ?? '', prompt: promptForAgentEditor(result.agent.prompt) })
      setSkillPolicy(skillSourcePolicyState(result.agent.prompt))
      setStatus(result.editable ? '' : '只有腾讯 Agent 所有者可以修改此资料；当前以只读方式显示。')
    } catch (error) {
      if (epoch.current.isCurrent(current)) setStatus(String(error))
    } finally {
      if (epoch.current.isCurrent(current)) setBusy(false)
    }
  }

  const save = async () => {
    if (!view?.editable) return
    if (!saveError) attempt.current = {
      ...target,
      action: 'update',
      request_id: createSetupRequestId(),
      expected_digest: view.profile_digest,
      fields: { ...fields, prompt: promptForAgentSave(view.agent.prompt, fields.prompt, skillPolicy) },
    }
    const current = epoch.current.next()
    setBusy(true)
    setStatus('正在保存腾讯 Agent 资料并刷新已绑定会话…')
    try {
      const result = await groupOwnerAgent(roomId, attempt.current)
      if (!epoch.current.isCurrent(current)) return
      if (!result?.agent?.agent_id || !result?.profile_digest) throw new Error('Agent 保存响应不完整，请重新读取')
      setView(result)
      setFields({ name: result.agent.name, description: result.agent.description, prompt: promptForAgentEditor(result.agent.prompt) })
      setSkillPolicy(skillSourcePolicyState(result.agent.prompt))
      setRefresh(result.refresh)
      setStatus(result.save_status === 'superseded' ? '此请求此前已保存，之后资料又被修改；现已显示腾讯中的最新资料。' : agentRefreshCopy(result.refresh))
      setSaveError(false)
      attempt.current = null
      onSaved(result.agent)
    } catch (error) {
      if (!epoch.current.isCurrent(current)) return
      setSaveError(true)
      setStatus(`${String(error)}。可用相同请求重试保存，或重新读取后核对。`)
    } finally {
      if (epoch.current.isCurrent(current)) setBusy(false)
    }
  }

  const retryRefresh = async () => {
    if (busy || dirty || saveError || !view?.editable) return
    const current = epoch.current.next()
    setBusy(true)
    try {
      const result = await groupOwnerAgent(roomId, { ...target, action: 'refresh' })
      if (!epoch.current.isCurrent(current)) return
      setRefresh(result.refresh)
      setStatus(agentRefreshCopy(result.refresh))
      // A refresh can observe a later edit; invalidate the old draft snapshot.
      setView(result)
      setFields({ name: result.agent.name, description: result.agent.description, prompt: promptForAgentEditor(result.agent.prompt) })
      setSkillPolicy(skillSourcePolicyState(result.agent.prompt))
      onSaved(result.agent)
    } catch (error) {
      if (epoch.current.isCurrent(current)) setStatus(`资料已保存，会话刷新未完成：${String(error)}`)
    } finally {
      if (epoch.current.isCurrent(current)) setBusy(false)
    }
  }

  if (!taskLinkId) return null
  if (!open) return h(Button, { onClick: load, disabled: busy }, '编辑已有 Agent')
  const disabled = busy || !view?.editable || saveError
  return h('div', { style: { marginTop: 8, padding: 12, borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' } },
    h('div', { style: { fontWeight: 600, marginBottom: 6 } }, `编辑 ${member.profile} 的腾讯 Agent`),
    view && h('div', { style: { fontSize: 12, color: '#6b7280', marginBottom: 8 } }, `Agent ID：${view.agent.agent_id}。资料会影响使用此 Agent 的其他群和 Task。公共记忆写入资格仍以当前群配置为准。`),
    ['name', 'description', 'prompt'].map(key => {
      const label = { name: '名称', description: '说明', prompt: '提示词' }[key]
      return h('label', { key, style: { display: 'block', marginBottom: 8, fontSize: 13 } }, label,
        h(key === 'name' ? 'input' : 'textarea', {
          value: fields[key], disabled, maxLength: 65536,
          'aria-label': `${member.profile} 的已有 Agent ${label}`,
          onChange: event => key === 'prompt'
            ? changePrompt(event.target.value)
            : setFields(previous => ({ ...previous, [key]: event.target.value })),
          style: { ...SELECT_STYLE, marginTop: 4, minHeight: key === 'prompt' ? 140 : (key === 'description' ? 70 : 44) },
        }))
    }),
    h('label', { style: { display: 'block', marginTop: 8, fontSize: 13 } }, `${member.profile} 的技能来源偏好`,
      h('select', {
        value: skillPolicy.mode,
        disabled: disabled || skillPolicy.invalid,
        'aria-label': `${member.profile} 的已有 Agent 技能来源偏好`,
        onChange: event => setSkillPolicy(previous => ({ ...previous, mode: event.target.value, changed: true, explicit: true })),
        style: { ...SELECT_STYLE, marginTop: 4 },
      }, ...skillSourceOptions()),
    ),
    h('div', { style: { marginTop: 5, fontSize: 12, color: '#6b7280' } }, '默认本地技能池。选择会写入 Agent 提示词并随 Agent 跨群和 Task 生效；它表达发现偏好，不会隐藏来源工具或强制权限隔离，也不会挂载目录或授予文件访问权限。'),
    !skillPolicy.explicit && h('div', { style: { marginTop: 4, fontSize: 12, color: '#6b7280' } }, '当前 Agent 尚未保存技能来源偏好；保存时会写入所选策略。'),
    skillPolicy.invalid && h('div', { role: 'alert', style: { marginTop: 6, fontSize: 12, color: '#b45309' } }, '技能来源标记不完整或版本未知；请先手动修复。重复标记也会导致此选单停用。修复前保存其他资料会保留腾讯中的原提示词。'),
    h(Button, { disabled: disabled, onClick: () => setFields(previous => previous.prompt.includes(SHARED_MEMORY_GUIDANCE) || previous.prompt.includes('hermes-shared-memory-guidance:')
      ? previous
      : { ...previous, prompt: `${previous.prompt}${previous.prompt ? '\n\n' : ''}${SHARED_MEMORY_GUIDANCE}` }) }, '插入公共记忆维护说明'),
    h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 10 } },
      h(Button, { disabled: busy || !view?.editable || !fields.name.trim(), onClick: save }, busy ? '处理中…' : (saveError ? '重试保存' : '保存 Agent 资料')),
      h(Button, { disabled: busy, onClick: load }, '重新读取资料'),
      view && h(Button, { disabled: busy || dirty || saveError || !view.editable, onClick: retryRefresh }, refresh?.status === 'pending' ? '重试会话刷新' : '刷新会话缓存'),
      h(Button, { disabled: busy, onClick: () => { epoch.current.next(); setOpen(false) } }, '关闭编辑'),
    ),
    view && (dirty || saveError) && h('div', { style: { marginTop: 8, fontSize: 13 } }, '请先保存草稿或关闭编辑后重新读取，再重试会话刷新。'),
    status && h('div', { role: 'status', style: { marginTop: 8, fontSize: 13, whiteSpace: 'pre-wrap' } }, status),
  )
}

async function rooms() {
  const result = await host.request('groups.list', { limit: 100 })
  return result?.rooms ?? result?.items ?? []
}

function RoleClaimPanel() {
  const [roomRows, setRoomRows] = useState([])
  const [roomId, setRoomId] = useState('')
  const [catalog, setCatalog] = useState(null)
  const [teamId, setTeamId] = useState('')
  const [taskId, setTaskId] = useState('')
  const [options, setOptions] = useState([])
  const [selections, setSelections] = useState({})
  const [memoryAssets, setMemoryAssets] = useState([])
  const [memoryAssetsLoading, setMemoryAssetsLoading] = useState(false)
  const [sharedMemoryId, setSharedMemoryId] = useState('')
  const [memoryMode, setMemoryMode] = useState('private')
  const [memoryBinding, setMemoryBinding] = useState(null)
  const [memoryBindingUncertain, setMemoryBindingUncertain] = useState(false)
  const [writerMemberId, setWriterMemberId] = useState('')
  const [sharedWriteMode, setSharedWriteMode] = useState('admin_only')
  const memoryForm = { purpose: 'project_context', priority: 100, enabled: true }
  const [memoryOperationBusy, setMemoryOperationBusy] = useState(false)
  const [memoryOperationMessage, setMemoryOperationMessage] = useState('')
  const [memoryOperationAssetId, setMemoryOperationAssetId] = useState('')
  const [memoryStatuses, setMemoryStatuses] = useState([])
  const [memoryStatusMessage, setMemoryStatusMessage] = useState('')
  const [taskDraftOpen, setTaskDraftOpen] = useState(false)
  const [taskForm, setTaskForm] = useState({ ...TASK_FORM_INITIAL })
  const [agentDrafts, setAgentDrafts] = useState({})
  const [agentDraftOpen, setAgentDraftOpen] = useState({})
  const [setupBusy, setSetupBusy] = useState(false)
  const [setupMessage, setSetupMessage] = useState('')
  const [createdObjects, setCreatedObjects] = useState([])
  const [noticeMode, setNoticeMode] = useState('concise')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [submitState, setSubmitState] = useState('')
  const [submitMessage, setSubmitMessage] = useState('')
  const [submitLog, setSubmitLog] = useState([])
  const submitEpoch = useRef(createRequestEpoch())
  const submitAttempt = useRef(null)
  const submitActive = useRef(false)
  const catalogEpoch = useRef(createRequestEpoch())
  const roleEpoch = useRef(createRequestEpoch())
  const memoryEpoch = useRef(createRequestEpoch())
  const memoryStatusEpoch = useRef(createRequestEpoch())
  const memoryBindingEpoch = useRef(createRequestEpoch())
  const memoryActionEpoch = useRef(createRequestEpoch())
  const setupEpoch = useRef(createRequestEpoch())

  useEffect(() => {
    submitEpoch.current.next()
    submitAttempt.current = null
    submitActive.current = false
    setBusy(false)
    setSubmitState('')
    setSubmitMessage('')
    setSubmitLog([])
  }, [roomId, teamId, taskId, selections, memoryMode, sharedMemoryId])

  useEffect(() => () => { submitEpoch.current.next() }, [])

  useEffect(() => {
    rooms().then(rows => {
      setRoomRows(rows)
      if (!roomId && rows[0]?.room_id) void loadCatalog(rows[0].room_id)
    }).catch(error => setMessage(String(error)))
  }, [])

  const teams = catalog?.catalog ?? []
  const selectedTeam = useMemo(() => teams.find(item => item?.team?.team_id === teamId), [teams, teamId])
  const tasks = selectedTeam?.tasks ?? []
  const members = catalog?.room?.members ?? []

  const loadCatalog = async id => {
    const requestId = catalogEpoch.current.next()
    roleEpoch.current.next()
    setupEpoch.current.next()
    memoryEpoch.current.next()
    memoryBindingEpoch.current.next()
    memoryActionEpoch.current.next()
    setRoomId(id)
    setCatalog(null)
    setOptions([])
    setSelections({})
    setMemoryAssets([])
    setMemoryAssetsLoading(false)
    setSharedMemoryId('')
    setMemoryMode('private')
    setMemoryBinding(null)
    setMemoryBindingUncertain(false)
    setWriterMemberId('')
    setSharedWriteMode('admin_only')
    setMemoryOperationBusy(false)
    setMemoryOperationMessage('')
    setMemoryOperationAssetId('')
    memoryStatusEpoch.current.next()
    setMemoryStatuses([])
    setMemoryStatusMessage('')
    setSetupBusy(false)
    setBusy(false)
    setTaskDraftOpen(false)
    setTaskForm({ ...TASK_FORM_INITIAL })
    setAgentDrafts({})
    setAgentDraftOpen({})
    setSetupMessage('')
    setCreatedObjects([])
    setMessage('正在读取群成员、Team 和项目…')
    try {
      const value = await groupQuery(id, { action: 'catalog' })
      if (!catalogEpoch.current.isCurrent(requestId)) return
      setCatalog(value)
      const initialTeamId = value.catalog?.[0]?.team?.team_id ?? ''
      setTeamId(initialTeamId)
      setTaskId('')
      setMessage(initialTeamId ? '请选择 Team 和项目' : '请选择 Team 和项目')
    } catch (error) {
      if (!catalogEpoch.current.isCurrent(requestId)) return
      setMessage(String(error))
    }
  }

  const loadRoles = async id => {
    const requestId = roleEpoch.current.next()
    setupEpoch.current.next()
    setTaskId(id)
    setOptions([])
    setSelections({})
    setAgentDrafts({})
    setAgentDraftOpen({})
    if (!id) return
    setMessage('正在读取当前项目的角色目录…')
    try {
      const value = await groupQuery(roomId, { action: 'roles', task_id: id })
      if (!roleEpoch.current.isCurrent(requestId)) return
      setOptions(value.options ?? [])
      const next = {}
      for (const member of value.room?.members ?? members) {
        const recommended = value.options?.find(option => option.task_agent?.role_in_task === member.handle)
        if (recommended?.task_agent?.id) next[member.member_id] = { task_link_id: recommended.task_agent.id }
      }
      setSelections(next)
      setMessage('请检查每个 profile 的角色，然后提交确认')
    } catch (error) {
      if (!roleEpoch.current.isCurrent(requestId)) return
      setMessage(String(error))
    }
  }

  const reportSetupError = error => {
    const text = String(error)
    setSetupMessage(text.toLowerCase().includes('unsupported') || text.toLowerCase().includes('not found')
      ? `能力缺口：当前宿主没有可用的项目创建 RPC。${SETUP_STATUS_COPY.refresh}`
      : `失效关闭：${text}`)
  }

  const createTaskDraft = async () => {
    if (submitActive.current) return
    if (!teamId || !taskForm.title.trim()) {
      setSetupMessage('请填写 Task 标题')
      return
    }
    const requestEpoch = setupEpoch.current.next()
    const requestId = createSetupRequestId()
    setSetupBusy(true)
    setSetupMessage('正在创建 Task…')
    try {
      const result = await groupOwnerSetup(roomId, {
        action: 'task-create',
        request_id: requestId,
        team_id: teamId,
        title: taskForm.title.trim(),
        description: taskForm.description,
        source_type: taskForm.source_type,
        source_url: taskForm.source_url,
        risk_level: taskForm.risk_level,
      })
      if (!setupEpoch.current.isCurrent(requestEpoch)) return
      const created = result?.task
      const createdTaskId = result?.task?.task_id
      if (!createdTaskId) throw new Error('Task 创建响应缺少稳定 ID')
      setCatalog(previous => {
        if (!previous?.catalog) return previous
        return {
          ...previous,
          catalog: previous.catalog.map(item => item?.team?.team_id === teamId
            ? { ...item, tasks: [...(item.tasks ?? []).filter(task => task.task_id !== createdTaskId), created] }
            : item),
        }
      })
      setTaskId(createdTaskId)
      setTaskDraftOpen(false)
      setTaskForm({ ...TASK_FORM_INITIAL })
      setCreatedObjects(previous => [...previous, { kind: 'Task', id: createdTaskId, status: SETUP_STATUS_COPY.created }])
      setSetupMessage(`Task ${createdTaskId} ${SETUP_STATUS_COPY.created}`)
      setSetupBusy(false)
      await loadRoles(createdTaskId)
    } catch (error) {
      if (setupEpoch.current.isCurrent(requestEpoch)) reportSetupError(error)
    } finally {
      if (setupEpoch.current.isCurrent(requestEpoch)) setSetupBusy(false)
    }
  }

  const validateSelections = () => {
    const selectedLinks = members
      .map(member => selections[member.member_id]?.task_link_id)
      .filter(Boolean)
    if (selectedLinks.length !== members.length) {
      setMessage('每个 profile 都需要选择一个角色')
      return false
    }
    if (new Set(selectedLinks).size !== selectedLinks.length) {
      setMessage('重复选择同一个 Agent，请为每个 profile 选择不同角色')
      return false
    }
    return true
  }

  const createAgentForMember = async member => {
    if (submitActive.current) return
    const form = agentDrafts[member.member_id] ?? AGENT_FORM_INITIAL
    if (form.skill_policy_invalid) {
      setSetupMessage('请先修复提示词中的技能来源标记，再创建 Agent')
      return
    }
    if (!teamId || !taskId || !form.name.trim()) {
      setSetupMessage('请填写 Agent 名称，并先选择 Team 和 Task')
      return
    }
    const requestEpoch = setupEpoch.current.next()
    const requestId = createSetupRequestId()
    setSetupBusy(true)
    setSetupMessage(`正在为 ${member.profile} 创建 Agent…`)
    try {
      const result = await groupOwnerSetup(roomId, {
        action: 'agent-create-and-link',
        request_id: requestId,
        team_id: teamId,
        task_id: taskId,
        role_in_task: (form.role_in_task || member.member_id).trim(),
        name: form.name.trim(),
        description: form.description,
        prompt: promptForAgentCreate(form.prompt, form.skill_source_mode),
        visibility: form.visibility,
      })
      if (!setupEpoch.current.isCurrent(requestEpoch)) return
      const taskAgent = result?.task_agent
      const agent = result?.agent
      if (!taskAgent?.id || !agent?.agent_id) throw new Error('Agent 创建响应缺少稳定 ID')
      setOptions(previous => [
        ...previous.filter(option => option.task_agent?.id !== taskAgent.id && option.agent?.agent_id !== agent.agent_id),
        { task_agent: taskAgent, agent },
      ])
      setSelections(previous => ({ ...previous, [member.member_id]: { task_link_id: taskAgent.id } }))
      setAgentDraftOpen(previous => ({ ...previous, [member.member_id]: false }))
      setAgentDrafts(previous => ({ ...previous, [member.member_id]: { ...AGENT_FORM_INITIAL } }))
      setCreatedObjects(previous => [...previous, { kind: 'Agent', id: agent.agent_id, status: SETUP_STATUS_COPY.created, profile: member.profile }])
      setSetupMessage(`${member.profile} 的 Agent ${agent.agent_id} ${SETUP_STATUS_COPY.created}`)
    } catch (error) {
      if (setupEpoch.current.isCurrent(requestEpoch)) reportSetupError(error)
    } finally {
      if (setupEpoch.current.isCurrent(requestEpoch)) setSetupBusy(false)
    }
  }

  const loadMemoryAssets = async id => {
    const requestId = memoryEpoch.current.next()
    if (!id) {
      setMemoryAssets([])
      setMemoryAssetsLoading(false)
      return
    }
    setMemoryAssetsLoading(true)
    try {
      const value = await groupQuery(roomId, { action: 'memory-assets', team_id: id })
      if (!memoryEpoch.current.isCurrent(requestId)) return
      const assets = memoryAssetItems(value)
      setMemoryAssets(assets)
      setMessage(`已加载 ${assets.length} 个共享 Chat Memory`)
    } catch (error) {
      if (!memoryEpoch.current.isCurrent(requestId)) return
      setMemoryAssets(previous => previous.map(asset => ({ ...asset, l1_content_update: { status: 'error' } })))
      setMessage(String(error))
    } finally {
      if (memoryEpoch.current.isCurrent(requestId)) setMemoryAssetsLoading(false)
    }
  }

  const loadMemoryBinding = async (id, { preserveOnError = false } = {}) => {
    if (submitActive.current) return
    const requestId = memoryBindingEpoch.current.next()
    if (!id) {
      setMemoryBinding(null)
      return
    }
    try {
      const value = await groupOwnerMemory(id, { action: 'memory-binding' })
      if (!memoryBindingEpoch.current.isCurrent(requestId) || roomId !== id
          || submitActive.current) return
      if (preserveOnError && (!value?.confirmed || !value?.scope)) return
      setMemoryBinding(value)
      setMemoryBindingUncertain(false)
      setWriterMemberId(value?.scope?.shared_memory_policy?.writer_member_id ?? '')
      setSharedWriteMode(value?.scope?.shared_memory_policy?.mode ?? 'admin_only')
      const confirmedTeamId = value?.scope?.team_id
      if (confirmedTeamId && confirmedTeamId !== teamId) setTeamId(confirmedTeamId)
      return value
    } catch {
      if (!preserveOnError && memoryBindingEpoch.current.isCurrent(requestId) && roomId === id
          && !submitActive.current) setMemoryBinding(null)
    }
  }

  const memoryAction = async (action, fields = {}) => {
    if (submitActive.current) return
    setMemoryOperationAssetId(fields.asset_id || '')
    if (!memoryBinding?.confirmed || !memoryBinding?.can_manage) {
      setMemoryOperationMessage('当前宿主未确认你是群房主，记忆管理保持关闭')
      return
    }
    setMemoryOperationBusy(true)
    const operationEpoch = memoryActionEpoch.current.next()
    setMemoryOperationMessage('正在保存记忆配置…')
    const requestId = typeof globalThis.crypto?.randomUUID === 'function'
      ? globalThis.crypto.randomUUID()
      : `memory-${Date.now()}-${Math.random().toString(16).slice(2)}`
    try {
      const actionResult = await groupOwnerMemory(roomId, { action, request_id: requestId, ...fields })
      if (!memoryActionEpoch.current.isCurrent(operationEpoch)) return
      await Promise.all([loadMemoryAssets(memoryBinding.scope.team_id), loadMemoryBinding(roomId)])
      if (!memoryActionEpoch.current.isCurrent(operationEpoch)) return
      if (actionResult?.scope && typeof actionResult.scope === 'object') {
        setMemoryBinding(previous => previous
          ? { ...previous, scope: actionResult.scope, scope_digest: actionResult.scope_digest || previous.scope_digest }
          : previous)
        setWriterMemberId(actionResult.scope.shared_memory_policy?.writer_member_id ?? '')
        setSharedWriteMode(actionResult.scope.shared_memory_policy?.mode ?? 'admin_only')
      }
      setMemoryOperationMessage(action === 'configure-shared-memory-admin'
        ? `配置已保存；${sharedGuidanceSyncCopy(actionResult?.guidance_sync)}`
        : action === 'sync-shared-memory-guidance'
          ? sharedGuidanceSyncCopy(actionResult?.guidance_sync)
          : {
        'initialize-shared-memory': '腾讯公共来源已创建并绑定给本项目成员；目前为空，等待有写入权限的成员首次保存。',
        'memory-bind': '记忆已绑定到本项目；已分配给当前项目成员。',
        'memory-unbind': '记忆已解除本项目绑定；腾讯资产本身未删除。',
        'memory-clear': '记忆内容已提交清空；请刷新资产状态确认结果。',
        'memory-archive': '记忆已提交归档；请刷新资产状态确认结果。',
        'memory-delete': '记忆已提交删除；请刷新资产状态确认结果。',
        'memory-reconcile': '已重新核对当前项目成员的记忆分配。',
      }[action] || '配置已保存；内容提取和共享读取另行验证')
    } catch (error) {
      if (!memoryActionEpoch.current.isCurrent(operationEpoch)) return
      if (['configure-shared-memory-admin', 'sync-shared-memory-guidance'].includes(action) && memoryActionOutcomeUnknown(error)) {
        setMemoryOperationMessage('操作结果待确认；正在重新读取当前配置…')
        const observed = await loadMemoryBinding(roomId, { preserveOnError: true })
        if (!memoryActionEpoch.current.isCurrent(operationEpoch)) return
        setMemoryBindingUncertain(!observed)
        const policy = observed?.scope?.shared_memory_policy
        const matches = observed?.confirmed
          && observed.scope.team_id === memoryBinding.scope.team_id
          && observed.scope.task_id === memoryBinding.scope.task_id
          && policy?.writer_member_id === fields.member_id
          && (policy?.mode ?? 'admin_only') === fields.mode
        const configuration = !observed
          ? '无法重新读取当前配置；面板显示上次读取的配置。'
          : action === 'configure-shared-memory-admin'
            ? matches ? '重新读取已确认配置已保存。' : '重新读取的配置与本次请求不一致，尚不能确认本次保存。'
            : '已重新读取当前配置。'
        setMemoryOperationMessage(`操作结果待确认；${configuration}Agent 协作说明和会话刷新结果未知；可点击“同步 Agent 协作说明”重试。`)
        return
      }
      const text = String(error).toLowerCase()
      setMemoryOperationMessage(text.includes('owner') || text.includes('auth')
        ? '当前房主权限未通过'
        : `共享记忆操作失败：${String(error)}。请刷新后重试`)
    } finally {
      if (memoryActionEpoch.current.isCurrent(operationEpoch)) setMemoryOperationBusy(false)
    }
  }

  const confirmMemoryAction = (label, action, fields) => {
    if (typeof window !== 'undefined' && typeof window.confirm === 'function' && !window.confirm(`确认${label}？`)) return
    void memoryAction(action, fields)
  }

  const loadMemoryStatus = async id => {
    const requestId = memoryStatusEpoch.current.next()
    setMemoryStatusMessage('正在读取自动 L1 观察记录…')
    try {
      const value = await groupQuery(id, { action: 'memory-status', limit: 20 })
      if (!memoryStatusEpoch.current.isCurrent(requestId)) return
      const statuses = memoryStatusItems(value)
      setMemoryStatuses(statuses)
      if (value?.notice_mode === 'verbose' || value?.notice_mode === 'concise') setNoticeMode(value.notice_mode)
      setMemoryStatusMessage(statuses.length ? `已加载 ${statuses.length} 条自动 L1 观察记录` : '当前没有自动 L1 观察记录')
    } catch (error) {
      if (!memoryStatusEpoch.current.isCurrent(requestId)) return
      setMemoryStatuses([])
      setMemoryStatusMessage(String(error))
    }
  }

  const changeNoticeMode = async event => {
    const mode = event.target.value
    setNoticeMode(mode)
    try {
      const value = await groupQuery(roomId, { action: 'memory-status-mode', mode })
      if (value?.notice_mode === 'verbose' || value?.notice_mode === 'concise') setNoticeMode(value.notice_mode)
      setMessage(mode === 'verbose' ? '已启用详细记忆提示（插件本地脱敏）' : '已启用简洁记忆提示')
    } catch (error) {
      setMessage(String(error))
    }
  }

  useEffect(() => {
    if (roomId && teamId) void loadMemoryAssets(teamId)
  }, [roomId, teamId])

  useEffect(() => {
    if (roomId) void loadMemoryStatus(roomId)
  }, [roomId])

  useEffect(() => {
    if (roomId) void loadMemoryBinding(roomId)
  }, [roomId])

  const reportSubmission = (status, text) => {
    setSubmitState(status)
    setSubmitMessage(text)
    const time = new Date().toLocaleTimeString()
    setSubmitLog(previous => [...previous, `${time} · ${text}`].slice(-8))
  }

  const rereadSubmission = async requestEpoch => {
    const attempt = submitAttempt.current
    if (!attempt) return
    try {
      const value = await groupOwnerMemory(roomId, { action: 'memory-binding' })
      if (!submitEpoch.current.isCurrent(requestEpoch)) return
      const matches = submissionBindingMatches(value, attempt.proposal, attempt.memorySetup)
      if (value?.confirmed && value.scope) {
        setMemoryBinding(value)
        setMemoryBindingUncertain(false)
        setWriterMemberId(value.scope.shared_memory_policy?.writer_member_id ?? '')
        setSharedWriteMode(value.scope.shared_memory_policy?.mode ?? 'admin_only')
      }
      reportSubmission(attempt.acknowledged ? 'saved' : matches ? 'matched' : 'unknown',
        attempt.acknowledged
          ? matches ? '已保存；重新读取已确认当前绑定。' : '已保存；服务器已确认，当前面板状态尚未确认，请重新读取绑定状态。'
          : matches ? '当前绑定已匹配所选配置；本次提交回执仍未知，没有重新提交。'
            : '结果待确认；当前读取的绑定与所选配置不匹配，请稍后重新读取，避免重复提交。')
    } catch (error) {
      if (!submitEpoch.current.isCurrent(requestEpoch)) return
      reportSubmission(attempt.acknowledged ? 'saved' : 'unknown', attempt.acknowledged
        ? `已保存；服务器已确认，但状态重新读取失败：${String(error)}`
        : `结果待确认；状态重新读取失败：${String(error)}。请稍后重新读取，避免重复提交。`)
    }
  }

  const refreshSubmission = async () => {
    if (submitActive.current || !submitAttempt.current) return
    const requestEpoch = submitEpoch.current.next()
    memoryBindingEpoch.current.next()
    submitActive.current = true
    setBusy(true)
    try {
      await rereadSubmission(requestEpoch)
    } finally {
      if (submitEpoch.current.isCurrent(requestEpoch)) {
        submitActive.current = false
        setBusy(false)
      }
    }
  }

  const submit = async () => {
    if (submitActive.current || setupBusy || memoryOperationBusy || submitState === 'unknown' || !validateSelections()) return
    const requestEpoch = submitEpoch.current.next()
    memoryBindingEpoch.current.next()
    submitActive.current = true
    submitAttempt.current = null
    setBusy(true)
    reportSubmission('preparing', '正在校验当前项目和角色；尚未提交保存…')
    const submitRequestId = createSetupRequestId()
    const memorySetup = memoryMode === 'existing' && sharedMemoryId
        ? {
          mode: 'existing',
          asset_id: sharedMemoryId,
          purpose: memoryForm.purpose,
          priority: Number(memoryForm.priority),
          enabled: memoryForm.enabled,
        }
        : { mode: 'private' }
    try {
      const prepared = await groupQuery(roomId, {
        action: 'prepare', team_id: teamId, task_id: taskId, selections,
        shared_memory_id: memoryMode === 'existing' ? sharedMemoryId || undefined : undefined,
      })
      if (!submitEpoch.current.isCurrent(requestEpoch)) return
      const proposal = prepared?.proposal
      if (!proposal || typeof proposal !== 'object') {
        const shape = prepared && typeof prepared === 'object'
          ? `keys=${Object.keys(prepared).join(',') || '<none>'}`
          : `type=${typeof prepared};length=${String(prepared ?? '').length};prefix=${String(prepared ?? '').trim().slice(0, 80)}`
        console.warn('[hermes-group-project-binding] prepare reply missing proposal', { roomId, shape })
        throw new Error(`提交前提案解析失败（${shape}），请刷新插件后重试`)
      }
      submitAttempt.current = { proposal, memorySetup, acknowledged: false }
      reportSubmission('saving', '正在保存群项目绑定；正在校验房主权限…')
      const result = await groupOwnerSubmit(roomId, {
        action: 'submit',
        request_id: submitRequestId,
        proposal,
        memory_setup: memorySetup,
      })
      if (!submitEpoch.current.isCurrent(requestEpoch)) return
      if (result === 'project changed while approval was pending') {
        reportSubmission('failed', '未保存：项目或角色已变化，请重新选择项目并校验后提交。')
        return
      }
      if (result !== '本群项目已确认，可以正常聊天') {
        reportSubmission('unknown', '结果待确认：服务器没有返回可识别的保存回执；正在重新读取绑定状态。')
      } else {
        submitAttempt.current.acknowledged = true
        reportSubmission('saved', '已保存；服务器已确认群项目绑定，正在重新读取状态…')
      }
      await rereadSubmission(requestEpoch)
    } catch (error) {
      if (!submitEpoch.current.isCurrent(requestEpoch)) return
      if (!submitAttempt.current) reportSubmission('failed', `未提交：校验失败，${String(error)}`)
      else if (!/timeout|timedout|network|connection|transport|pending/i.test(String(error))
          && /owner.*(?:denied|unavailable|required)|unauthoriz|forbidden|permission denied/i.test(String(error))) {
        reportSubmission('failed', `保存失败：${String(error)}`)
      } else {
        reportSubmission('unknown', `结果待确认：${String(error)}。正在重新读取绑定状态，不会自动重发。`)
        await rereadSubmission(requestEpoch)
      }
    } finally {
      if (submitEpoch.current.isCurrent(requestEpoch)) {
        submitActive.current = false
        setBusy(false)
      }
    }
  }

  const projectBindings = memoryBinding?.scope?.shared_memory_bindings ?? []
  const visibleMemoryAssets = memoryAssets || []
  const sharedPolicy = memoryBinding?.scope?.shared_memory_policy ?? {}
  const effectiveSharedWriteMode = sharedPolicy.mode ?? 'admin_only'
  const sharedSource = memoryBinding?.scope?.shared_memory_source
  const currentWriter = members.find(member => member.member_id === sharedPolicy.writer_member_id)
  const sharedWriteUnavailableReason = memoryBindingUncertain
    ? '当前配置尚待重新读取确认'
    : !currentWriter
      ? sharedPolicy.writer_member_id ? '管理员已不在当前群' : '尚未配置管理员'
      : sharedSource?.enabled === false ? '公共记忆来源已停用' : ''
  const sharedRequests = Array.isArray(memoryBinding?.shared_requests)
    ? memoryBinding.shared_requests
    : Object.values(memoryBinding?.shared_requests ?? {})
  const sharedStateLabel = status => ({
    accepted: '已接收，等待腾讯提取', extracting: '腾讯提取中',
    content_ready: '长期记忆已形成，读取待验证', verified: '共享读取已验证',
    reconciling: '写入结果待对账', failed: '失败',
  }[status] || status || '待验证')
  const observationStateLabel = status => ({
    queued: '等待观察', processing: '观察中', updated: '观察窗口内发现 L1 写入',
    no_change: '未观察到新增', unknown_timeout: '写入情况未确认', failed: '观察失败',
  }[status] || '观察状态未知')
  const noticeStateLabel = status => ({
    sent: '已发送', failed: '发送失败', unknown: '发送结果未知', sending: '发送中',
    pending: '等待发送', silent: '本次无需提示', disabled: '未启用',
  }[status] || status)
  const selectedLinkIds = members
    .map(member => selections[member.member_id]?.task_link_id)
    .filter(Boolean)
  const duplicateSelection = new Set(selectedLinkIds).size !== selectedLinkIds.length
  const rolesReady = Boolean(taskId) && members.length > 0
    && selectedLinkIds.length === members.length && !duplicateSelection

  return h('div', { style: PANEL_STYLE },
    h('h1', null, 'Hermes 项目绑定'),
    h('p', { style: { margin: '0 0 18px', color: '#4b5563' } }, '只绑定当前 Canonical 群。房主点击确认后直接保存，后续普通群聊无需重复选择。'),
    h('div', { style: SECTION_STYLE },
      h('h2', { style: { margin: '0 0 14px', fontSize: 17 } }, '1. 选择群'),
      h(SelectField, {
        label: '群',
        value: roomId,
        disabled: busy || setupBusy,
        onChange: event => loadCatalog(event.target.value),
        hint: roomId ? `当前群 ID：${roomId}` : '请选择要绑定的 Canonical 群',
      },
        h('option', { value: '' }, '请选择群'),
        roomRows.map(room => h('option', { key: room.room_id, value: room.room_id }, room.name || room.room_id))
      ),
    ),
    catalog && h(React.Fragment, null,
      h('div', { style: SECTION_STYLE },
        h('h2', { style: { margin: '0 0 14px', fontSize: 17 } }, '2. 选择 Tencent 范围'),
        h(SelectField, {
          label: 'Team',
          value: teamId,
          disabled: busy || setupBusy,
          onChange: event => {
            setupEpoch.current.next()
            roleEpoch.current.next()
            memoryBindingEpoch.current.next()
            setTeamId(event.target.value)
            setTaskId('')
            setOptions([])
            setMemoryAssets([])
            setMemoryAssetsLoading(Boolean(event.target.value))
            setSharedMemoryId('')
            setMemoryMode('private')
            setTaskDraftOpen(false)
            setTaskForm({ ...TASK_FORM_INITIAL })
            setSetupMessage('')
            setSetupBusy(false)
            setBusy(false)
          },
          hint: teamId ? `Team ID：${teamId} · Team 由控制面管理` : '先选择 Team，下面才会加载项目和共享记忆。Team 由控制面管理',
        },
          h('option', { value: '' }, '请选择 Team'),
          teams.map(item => h('option', { key: item.team.team_id, value: item.team.team_id }, `${item.team.name || '未命名 Team'} · ${item.team.team_id}`))
        ),
        h(SelectField, {
          label: `已有团队共享记忆来源（可选，${memoryAssetsLoading ? `刷新中，当前 ${visibleMemoryAssets.length}` : visibleMemoryAssets.length} 个）`,
          value: memoryMode === 'existing' ? sharedMemoryId : '',
          disabled: !teamId || busy || setupBusy,
          onChange: event => {
            setSharedMemoryId(event.target.value)
            setMemoryMode(event.target.value ? 'existing' : 'private')
          },
          hint: memoryMode === 'existing' && sharedMemoryId
            ? String(sharedMemoryId).startsWith('mem-')
              ? '旧自建资产可以绑定；它没有原生记忆来源，绑定不代表正文可被召回。'
              : '团队可读。请确认此来源中的内容适合共享。'
            : '没有现成来源时，确认项目后可选择管理员，再创建并绑定新的团队来源。',
        },
          h('option', { value: '' }, '稍后配置公共记忆管理员'),
          visibleMemoryAssets.map(asset => h('option', { key: asset.id, value: asset.id }, `${asset.title || '未命名记忆'} · ${asset.id}${String(asset.id).startsWith('mem-') ? ' · 旧自建资产' : ''}`))
        ),
        h('p', { style: { margin: '8px 0', fontSize: 13, color: '#4b5563' } },
          memoryBinding?.confirmed && sharedWriteUnavailableReason
            ? `公共记忆写入暂不可用：${sharedWriteUnavailableReason}。请在下方检查管理员和公共来源配置。`
            : currentWriter
            ? `当前公共记忆管理员：@${currentWriter.handle || currentWriter.profile}。${effectiveSharedWriteMode === 'all_members' ? '全体成员可按当前群权限调用保存工具。' : '由管理员调用保存工具。'}`
            : '确认项目后配置管理员和公共记忆写入权限。有权限的成员首次保存会自动建立独立来源；也可在下方先创建并绑定空来源。'),
        h(SelectField, {
          label: '项目 Task',
          value: taskId,
          disabled: !teamId || busy || setupBusy,
          onChange: event => loadRoles(event.target.value),
          hint: taskId ? `Task ID：${taskId}` : '请选择这个 Team 下要绑定的项目 Task',
        },
          h('option', { value: '' }, teamId ? '请选择项目 Task' : '请先选择 Team'),
          tasks.map(task => h('option', { key: task.task_id, value: task.task_id }, `${task.title || '未命名项目'} · ${task.task_id}`))
        ),
        h(Button, {
          disabled: !teamId || busy || setupBusy,
          onClick: () => setTaskDraftOpen(open => !open),
        }, taskDraftOpen ? '取消新建 Task' : '新建 Task'),
        taskDraftOpen && h('div', { style: { margin: '10px 0 4px', padding: 12, borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' } },
          h('input', {
            value: taskForm.title,
            placeholder: 'Task 标题',
            'aria-label': 'Task 标题',
            onChange: event => setTaskForm({ ...taskForm, title: event.target.value }),
            style: { ...SELECT_STYLE, marginBottom: 8 },
          }),
          h('textarea', {
            value: taskForm.description,
            placeholder: 'Task 说明（可选）',
            'aria-label': 'Task 说明',
            onChange: event => setTaskForm({ ...taskForm, description: event.target.value }),
            style: { ...SELECT_STYLE, minHeight: 70, marginBottom: 8 },
          }),
          h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 } },
            h(SelectField, {
              label: '来源类型',
              value: taskForm.source_type,
              onChange: event => setTaskForm({ ...taskForm, source_type: event.target.value }),
            },
              h('option', { value: 'manual' }, 'manual'),
              h('option', { value: 'url' }, 'url'),
              h('option', { value: 'literature' }, 'literature'),
            ),
            h(SelectField, {
              label: '风险等级',
              value: taskForm.risk_level,
              onChange: event => setTaskForm({ ...taskForm, risk_level: event.target.value }),
            },
              h('option', { value: 'low' }, 'low'),
              h('option', { value: 'medium' }, 'medium'),
              h('option', { value: 'high' }, 'high'),
            ),
          ),
          h('input', {
            value: taskForm.source_url,
            placeholder: '来源 URL（可选）',
            'aria-label': '来源 URL',
            onChange: event => setTaskForm({ ...taskForm, source_url: event.target.value }),
            style: { ...SELECT_STYLE, marginBottom: 8 },
          }),
          h(Button, { disabled: busy || setupBusy || !taskForm.title.trim(), onClick: createTaskDraft }, setupBusy ? '创建中…' : '创建并选择 Task'),
        ),
        setupMessage && h('div', { role: 'status', style: { marginTop: 8, fontSize: 13, color: '#4b5563' } }, setupMessage),
      ),
      taskId && members.length > 0 && h('div', null,
        h('div', { style: SECTION_STYLE },
          h('h2', { style: { margin: '0 0 6px', fontSize: 17 } }, '3. 角色认领'),
          h('p', { style: { margin: '0 0 14px', fontSize: 13, color: '#4b5563' } }, '每个 profile 必须选择一个 TaskAgent 角色；确认后会锁定到当前项目。'),
        members.map(member => h('div', { key: member.member_id, style: { display: 'block', margin: '12px 0' } },
          h('span', { style: { display: 'block', fontWeight: 600, fontSize: 14, marginBottom: 6 } }, `${member.profile} · @${member.handle}`),
          h('select', { disabled: busy, value: selections[member.member_id]?.task_link_id ?? '', onChange: event => setSelections({ ...selections, [member.member_id]: { task_link_id: event.target.value } }), 'aria-label': `${member.profile} 的角色`, style: { ...SELECT_STYLE, minHeight: 42 } },
            h('option', { value: '' }, '选择角色'),
            options.map(option => h('option', { key: option.task_agent.id, value: option.task_agent.id }, `${option.task_agent.role_in_task || '未命名角色'} · ${option.agent.name || option.agent.agent_id}`))
          ),
          h(AgentProfileEditor, {
            key: `${roomId}:${teamId}:${taskId}:${member.member_id}:${selections[member.member_id]?.task_link_id ?? ''}`,
            roomId, teamId, taskId, member, taskLinkId: selections[member.member_id]?.task_link_id ?? '',
            onSaved: agent => setOptions(previous => previous.map(option => option.agent.agent_id === agent.agent_id
              ? { ...option, agent: { ...option.agent, ...agent } } : option)),
          }),
          h(Button, {
            disabled: busy || setupBusy || !taskId,
            onClick: () => setAgentDraftOpen(previous => ({ ...previous, [member.member_id]: !previous[member.member_id] })),
          }, agentDraftOpen[member.member_id] ? '取消新建 Agent' : '新建 Agent'),
          agentDraftOpen[member.member_id] && h('div', { style: { marginTop: 8, padding: 12, borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' } },
            h('input', {
              value: agentDrafts[member.member_id]?.name ?? '',
              placeholder: 'Agent 名称',
              'aria-label': `${member.profile} 的 Agent 名称`,
              onChange: event => setAgentDrafts(previous => ({
                ...previous,
                [member.member_id]: { ...(previous[member.member_id] ?? AGENT_FORM_INITIAL), name: event.target.value },
              })),
              style: { ...SELECT_STYLE, marginBottom: 8 },
            }),
            h('textarea', {
              value: agentDrafts[member.member_id]?.description ?? '',
              placeholder: 'Agent 说明（可选）',
              'aria-label': `${member.profile} 的 Agent 说明`,
              onChange: event => setAgentDrafts(previous => ({
                ...previous,
                [member.member_id]: { ...(previous[member.member_id] ?? AGENT_FORM_INITIAL), description: event.target.value },
              })),
              style: { ...SELECT_STYLE, minHeight: 60, marginBottom: 8 },
            }),
            h('textarea', {
              value: agentDrafts[member.member_id]?.prompt ?? '',
              placeholder: 'Agent 提示词（可选）',
              'aria-label': `${member.profile} 的 Agent 提示词`,
              onChange: event => {
                const prompt = event.target.value
                const parsed = parseSkillSourcePolicy(prompt)
                setAgentDrafts(previous => ({
                  ...previous,
                  [member.member_id]: {
                    ...(previous[member.member_id] ?? AGENT_FORM_INITIAL),
                    prompt,
                    ...(parsed.status === 'valid' ? { skill_source_mode: parsed.mode, skill_policy_invalid: false }
                      : parsed.status === 'invalid' ? { skill_policy_invalid: true }
                        : { skill_policy_invalid: false }),
                  },
                }))
              },
              style: { ...SELECT_STYLE, minHeight: 60, marginBottom: 8 },
            }),
            h('label', { style: { display: 'block', marginBottom: 6, fontSize: 13 } }, `${member.profile} 的技能来源偏好`,
              h('select', {
                value: agentDrafts[member.member_id]?.skill_source_mode ?? 'local',
                disabled: busy || setupBusy || Boolean(agentDrafts[member.member_id]?.skill_policy_invalid),
                'aria-label': `${member.profile} 的 Agent 技能来源偏好`,
                onChange: event => setAgentDrafts(previous => ({
                  ...previous,
                  [member.member_id]: { ...(previous[member.member_id] ?? AGENT_FORM_INITIAL), skill_source_mode: event.target.value },
                })),
                style: { ...SELECT_STYLE, marginTop: 4 },
              }, ...skillSourceOptions()),
            ),
            h('div', { style: { marginBottom: 8, fontSize: 12, color: '#6b7280' } }, '默认本地技能池。此偏好随 Agent 跨群和 Task 生效，只指导技能发现，不会隐藏来源工具或强制权限隔离，也不会挂载目录或授予访问权限。'),
            agentDrafts[member.member_id]?.skill_policy_invalid && h('div', { role: 'alert', style: { marginBottom: 8, fontSize: 12, color: '#b45309' } }, '提示词中的技能来源标记不完整、重复或版本未知；请手动修复后再选择策略。'),
            h('input', {
              value: agentDrafts[member.member_id]?.role_in_task || member.member_id,
              placeholder: 'Task 角色显示名',
              'aria-label': `${member.profile} 的 Task 角色显示名`,
              onChange: event => setAgentDrafts(previous => ({
                ...previous,
                [member.member_id]: { ...(previous[member.member_id] ?? AGENT_FORM_INITIAL), role_in_task: event.target.value },
              })),
              style: { ...SELECT_STYLE, marginBottom: 8 },
            }),
            h(SelectField, {
              label: `${member.profile} 的 Agent 可见性`,
              value: agentDrafts[member.member_id]?.visibility ?? 'private',
              onChange: event => setAgentDrafts(previous => ({
                ...previous,
                [member.member_id]: { ...(previous[member.member_id] ?? AGENT_FORM_INITIAL), visibility: event.target.value },
              })),
            },
              h('option', { value: 'private' }, 'private'),
              h('option', { value: 'team' }, 'team'),
            ),
            h(Button, {
              disabled: busy || setupBusy || Boolean(agentDrafts[member.member_id]?.skill_policy_invalid) || !(agentDrafts[member.member_id]?.name ?? '').trim(),
              onClick: () => createAgentForMember(member),
            }, setupBusy ? '创建中…' : '创建并绑定 Agent'),
          )
        )),
        h('div', { style: { margin: '16px 0', padding: 12, borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' } },
          h('h3', { style: { margin: '0 0 8px', fontSize: 15 } }, '确认摘要'),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `Team：${teamId || '未选择'} · Task：${taskId || '未选择'}`),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `profile 角色：${selectedLinkIds.length}/${members.length}`),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `创建远程对象：${createdObjects.length}`),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `写入群绑定：${{
            preparing: '校验中', saving: '保存中', saved: '已保存', matched: '当前绑定已匹配（提交回执未知）',
            unknown: '结果待确认', failed: '未完成',
          }[submitState] || (rolesReady ? '角色已就绪，点击确认后保存' : '尚未就绪')}`),
          createdObjects.map(item => h('div', { key: `${item.kind}-${item.id}`, style: { fontSize: 12, color: '#6b7280' } }, `${item.kind} ${item.id} · ${item.status}`)),
          submitMessage && h('div', {
            role: 'status', 'aria-label': '群项目绑定提交结果',
            style: { marginTop: 10, padding: 10, whiteSpace: 'pre-wrap', borderRadius: 6,
              backgroundColor: submitState === 'failed' ? '#fef2f2' : ['unknown', 'matched'].includes(submitState) ? '#fffbeb' : '#eff6ff' },
          }, submitMessage),
          submitLog.length > 0 && h('div', { style: { marginTop: 8, fontSize: 12, color: '#4b5563' } },
            h('strong', null, '项目绑定操作记录（当前页面最近 8 条）'),
            h('ol', { role: 'log', 'aria-label': '群项目绑定操作日志', style: { paddingLeft: 20, whiteSpace: 'pre-wrap' } },
              submitLog.map((row, index) => h('li', { key: index }, row))),
          ),
          h('p', { style: { margin: '8px 0 0', fontSize: 12, color: '#6b7280' } }, '自动 L1 观察日志不记录项目绑定；绑定结果显示在这里。'),
        ),
        h(Button, { disabled: busy || setupBusy || memoryOperationBusy || submitState === 'unknown' || !rolesReady, onClick: submit }, busy ? '保存中…' : '确认并保存群项目绑定'),
        submitAttempt.current && h(Button, { disabled: busy, onClick: refreshSubmission }, '重新读取绑定状态')
        ),
      )
    ),
    memoryBinding?.confirmed && h('div', { style: SECTION_STYLE },
      h('h2', { style: { margin: '0 0 8px', fontSize: 17 } }, '4. 公共记忆权限'),
      h('div', { style: { marginBottom: 8, fontSize: 12, color: '#6b7280' } }, `已确认项目：${memoryBinding.scope?.team_id || '未知 Team'} · ${memoryBinding.scope?.task_id || '未知 Task'}`),
      h('p', { style: { margin: '0 0 14px', fontSize: 13, color: '#4b5563' } }, '团队可读：当前群成员共同读取独立公共来源；Team 内其他已获授权者也可能读取。房主可选择仅管理员或全体成员写入。'),
      h(Button, {
        disabled: busy || memoryOperationBusy || !memoryBinding.can_manage || Boolean(sharedSource?.asset_id),
        onClick: () => memoryAction('initialize-shared-memory', {
          expected_scope_digest: memoryBinding.scope_digest,
        }),
      }, sharedSource?.asset_id ? '公共记忆来源已绑定' : '创建并绑定公共记忆来源'),
      h('div', { style: { marginBottom: 18 } },
        h('div', { style: { marginBottom: 8, fontSize: 13 } },
          `当前管理员：${currentWriter ? '@' + (currentWriter.handle || currentWriter.profile) : sharedPolicy.writer_member_id ? '原管理员已不在当前群，请重新选择' : '未配置'}`),
        h('div', { style: { marginBottom: 8, fontSize: 13, fontWeight: 600 } }, `已配置写入模式：${effectiveSharedWriteMode === 'all_members' ? '全体成员' : '仅管理员'}${memoryBindingUncertain ? '（上次读取）' : ''}`),
        h('div', { style: { marginBottom: 8, fontSize: 13 } }, sharedWriteUnavailableReason
          ? `当前写入状态：暂不可用（${sharedWriteUnavailableReason}）`
          : `当前生效写入权限：${effectiveSharedWriteMode === 'all_members' ? '全体成员' : '仅管理员'}`),
        h(SelectField, {
          label: '共享记忆管理员 Agent', value: writerMemberId,
          disabled: busy || memoryOperationBusy || !memoryBinding.can_manage,
          onChange: event => setWriterMemberId(event.target.value),
          hint: '管理员负责查询成员提交状态。更换管理员保留公共历史，并由新管理员接手待查询记录。',
        },
          h('option', { value: '' }, '请选择当前群中的 Agent'),
          members.map(member => h('option', { key: member.member_id, value: member.member_id }, `@${member.handle || member.profile} · ${member.profile}`)),
        ),
        h(SelectField, {
          label: '公共记忆写入权限', value: sharedWriteMode,
          disabled: busy || memoryOperationBusy || !memoryBinding.can_manage,
          onChange: event => setSharedWriteMode(event.target.value),
          hint: '全体成员模式仍须配置当前群中的有效管理员。选择后保存才会生效；Agent 说明本身不授予权限。',
        },
          h('option', { value: 'admin_only' }, '仅管理员'),
          h('option', { value: 'all_members' }, '全体成员'),
        ),
        h(Button, {
          disabled: busy || memoryOperationBusy || !memoryBinding.can_manage || !memoryBinding.scope_digest || !members.some(member => member.member_id === writerMemberId),
          onClick: () => memoryAction('configure-shared-memory-admin', {
            member_id: writerMemberId,
            mode: sharedWriteMode,
            expected_scope_digest: memoryBinding.scope_digest,
            sync_agent_guidance: true,
          }),
        }, memoryOperationBusy ? '保存中…' : '保存权限并同步 Agent 说明'),
        h(Button, {
          disabled: busy || memoryOperationBusy || !memoryBinding.can_manage || !memoryBinding.scope_digest,
          onClick: () => memoryAction('sync-shared-memory-guidance', { expected_scope_digest: memoryBinding.scope_digest }),
        }, '同步 Agent 协作说明'),
        h('div', { style: { marginTop: 8, fontSize: 12, color: '#6b7280' } }, '同步只在房主点击保存或同步时执行，将通用协作说明写入已绑定 Agent 的原生提示词并尝试刷新会话。具体身份和权限以每轮插件配置为准。'),
        !memoryBinding.can_manage && h('div', { style: { marginTop: 8, fontSize: 13, color: '#6b7280' } }, '公共记忆权限由当前群房主修改。'),
        h('p', { style: { fontSize: 13, color: '#4b5563' } },
          sharedWriteUnavailableReason
            ? `当前无法保存公共记忆：${sharedWriteUnavailableReason}。请先检查配置并刷新状态。`
            : effectiveSharedWriteMode === 'all_members' && currentWriter
            ? '在群里明确要求保存公共约定，当前已绑定成员可调用 group_shared_memory_save；成员提交后由管理员查询状态。'
            : currentWriter
            ? `在群里说“@${currentWriter.handle || currentWriter.profile}，把以下规则记为公共记忆：……”；管理员会调用 group_shared_memory_save。`
            : '保存管理员和写入权限后，即可在群里请求有权限的成员保存公共约定。'),
        h('div', { style: { marginBottom: 8, fontSize: 12, color: '#6b7280' } }, '成员提交无需管理员预先审批。管理员下次普通群聊会收到待查询提示，调用 group_shared_memory_status 后才标记查询确认；不会额外唤起管理员，面板提示不代表管理员已知情。查询确认仅表示查过提交成员和状态，不表示已阅读或认可正文。'),
        h('div', { style: { fontSize: 13, color: '#4b5563' } }, sharedSource?.asset_id
          ? `公共来源已建立 · ${sharedSource.asset_id}`
          : '公共来源：尚未创建。创建后会绑定到本项目成员；有写入权限的成员首次保存时也会自动创建。'),
        h('div', { style: { marginTop: 6, fontSize: 12, color: '#6b7280' } }, '配置保存、内容接收、长期提取和成员读取验证分别记录。来源已建立不代表内容已经可读。'),
      ),
      h(Button, {
        disabled: busy || memoryOperationBusy || memoryAssetsLoading,
        onClick: () => Promise.all([loadMemoryBinding(roomId), loadMemoryAssets(memoryBinding.scope.team_id)]),
      }, '刷新公共记忆状态'),
      sharedRequests.slice(0, 12).map((request, index) => {
        const consumers = request?.member_results ?? request?.members ?? request?.consumers ?? {}
        const rows = Array.isArray(consumers) ? consumers : Object.entries(consumers).map(([id, value]) => ({ member_id: id, ...(typeof value === 'object' && value ? value : { status: value === true ? 'verified' : value }) }))
        return h('div', { key: request?.request_id || index, style: { margin: '8px 0', padding: '10px 12px', borderRadius: 8, backgroundColor: request?.status === 'failed' ? '#fef2f2' : '#eff6ff' } },
          h('div', { style: { fontWeight: 600 } }, sharedStateLabel(request?.status)),
          request?.request_id && h('div', { style: { fontSize: 12, color: '#6b7280' } }, `提交：${request.request_id}`),
          request?.actor && h('div', { style: { fontSize: 12, color: '#4b5563' } }, `提交成员：${[request.actor.handle ? '@' + request.actor.handle : '', request.actor.profile, request.actor.member_id].filter(Boolean).join(' · ') || '身份未记录'}`),
          ['pending', 'reviewed'].includes(request?.admin_review) && h('div', { style: { fontSize: 12, color: '#4b5563' } }, request.admin_review === 'reviewed' ? '管理员已查询确认' : '待管理员查询确认'),
          request?.notice_status && h('div', { style: { fontSize: 12, color: '#4b5563' } }, `群汇报：${noticeStateLabel(request.notice_status)}${request.notice_error_code ? ' · ' + request.notice_error_code : ''}`),
          (request?.error || request?.error_code) && h('div', { style: { fontSize: 12, color: '#b91c1c' } }, String(request.error || request.error_code)),
          rows.map((row, i) => h('div', { key: row.member_id || row.agent_id || i, style: { fontSize: 12, color: '#4b5563' } }, `${members.find(member => member.member_id === row.member_id)?.handle || row.member_id || row.agent_id || '成员'}：${sharedStateLabel(row.status || (row.verified ? 'verified' : ''))}${row.error || row.error_code ? ' · ' + (row.error || row.error_code) : ''}`)),
        )
      }),
      memoryOperationMessage && h('div', { role: 'status', style: { marginTop: 10, color: '#4b5563' } }, memoryOperationMessage),
      h('div', { style: { marginTop: 16 } },
      h('h3', { style: { margin: '0 0 8px', fontSize: 15 } }, '已有记忆与项目绑定'),
      h('p', { style: { fontSize: 12, color: '#6b7280' } }, '选择已有资产并绑定给本项目成员。旧 mem-* 自建资产也可绑定，但没有原生记忆来源；绑定成功不代表正文可被召回。'),
      (teamId === memoryBinding.scope?.team_id ? memoryAssets : []).map(asset => {
        const binding = projectBindings.find(item => item.memory_id === asset.id)
        return h('div', {
          key: asset.id,
          style: { margin: '8px 0', padding: '10px 12px', borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' },
        },
          h('div', { style: { fontWeight: 600 } }, `${asset.title || '未命名记忆'} · ${asset.id}`),
          h('div', { style: { fontSize: 12, color: '#4b5563' } }, `${asset.description || '无说明'} · 绑定配置：${memoryBinding.memory_sync_state || 'confirmed'}${String(asset.id).startsWith('mem-') ? ' · 元数据占位' : ' · 团队可读'}`),
          h('div', { style: { marginTop: 4, fontSize: 13, fontWeight: 600, color: binding ? '#166534' : '#92400e' } }, binding
            ? `状态：已绑定到本项目 · ${binding.enabled ? '已启用' : '已停用'}`
            : '状态：未绑定到本项目'),
          h('div', { style: { fontSize: 12, color: '#6b7280' } }, `L0-L3：${JSON.stringify(asset.content_counts || asset.counts || {})} · 资产更新时间：${memoryAssetUpdatedAt(asset)} · 最近失败：${asset.last_failure || '无'}`),
          h('div', { style: { fontSize: 12, color: '#4b5563' } }, `最近 L1 内容更新：${memoryAssetsLoading ? '查询中…' : memoryContentUpdatedAt(asset)}`),
          binding && h('div', { style: { fontSize: 12, color: '#4b5563' } }, `用途：${binding.purpose} · 优先级：${binding.priority} · ${binding.enabled ? '已启用' : '已停用'} · Agent：${(binding.bound_agent_ids || []).join(', ') || '无'}`),
          h('div', { style: { marginTop: 8, display: 'flex', gap: 8, flexWrap: 'wrap' } },
            h(Button, {
              disabled: busy || memoryOperationBusy || !memoryBinding.can_manage,
              onClick: () => binding
                ? confirmMemoryAction('解除本项目绑定', 'memory-unbind', { asset_id: asset.id })
                : memoryAction('memory-bind', { asset_id: asset.id, purpose: memoryForm.purpose, priority: Number(memoryForm.priority), enabled: memoryForm.enabled }),
            }, memoryOperationBusy ? '保存中…' : binding ? '解除本项目绑定' : '绑定到本项目'),
            binding && h(Button, { disabled: busy || memoryOperationBusy || !memoryBinding.can_manage, onClick: () => confirmMemoryAction('清空内容', 'memory-clear', { asset_id: asset.id }) }, '清空内容'),
            binding && h(Button, { disabled: busy || memoryOperationBusy || !memoryBinding.can_manage, onClick: () => confirmMemoryAction('归档', 'memory-archive', { asset_id: asset.id }) }, '归档'),
            binding && h(Button, { disabled: busy || memoryOperationBusy || !memoryBinding.can_manage, onClick: () => confirmMemoryAction('删除', 'memory-delete', { asset_id: asset.id }) }, '删除'),
          ),
          memoryOperationAssetId === asset.id && memoryOperationMessage && h('div', { role: 'status', style: { marginTop: 8, fontSize: 13, color: '#4b5563' } }, memoryOperationMessage),
        )
      }),
      h(Button, { disabled: busy || memoryOperationBusy || !memoryBinding.can_manage, onClick: () => memoryAction('memory-reconcile') }, '重新核对 Agent 绑定'),
      h('div', { style: { marginTop: 8, fontSize: 12, color: '#6b7280' } }, '内容时间在面板加载或点击“刷新公共记忆状态”时读取，以浏览器本地时间显示；仅代表 L1 内容，不代表 L2/L3 更新时间。'),
      ),
    ),
    roomId && h('div', { style: SECTION_STYLE },
      h('h2', { style: { margin: '0 0 8px', fontSize: 17 } }, '5. 自动 L1 观察记录'),
      h('p', { style: { margin: '0 0 8px', fontSize: 12, color: '#6b7280' } }, '此处展示各 Agent 自动 L1 提取的历史观察；源事件是观察的触发点，同一批写入可能出现在多个观察窗口中。公共记忆提交回执显示在上方公共记忆区域。'),
      h(SelectField, {
        label: '记忆提示级别',
        value: noticeMode,
        onChange: changeNoticeMode,
        hint: noticeMode === 'verbose' ? '仅显示插件本地脱敏、截断后的 L1 预览；不会写回记忆' : '只显示角色和写入数量',
      },
        h('option', { value: 'concise' }, '简洁：只显示写入数量'),
        h('option', { value: 'verbose' }, '详细：显示插件脱敏预览'),
      ),
      h(Button, { onClick: () => loadMemoryStatus(roomId) }, '刷新观察记录'),
      h('div', { style: { marginTop: 6, fontSize: 12, color: '#6b7280' } }, '刷新仅重新读取历史记录，不触发提取，也不重新查询腾讯；已结束的观察窗口不会重新开启。'),
      memoryStatusMessage && h('div', { role: 'status', style: { margin: '10px 0', color: '#4b5563' } }, memoryStatusMessage),
      memoryStatuses.map(row => h('div', {
        key: `${row.key?.room_id || 'room'}-${row.key?.authority_epoch || 'epoch'}-${row.key?.source_event_seq || 'event'}-${row.key?.binding_revision || 'revision'}-${row.key?.member_id || 'member'}`,
        style: { margin: '8px 0', padding: '10px 12px', borderRadius: 8, backgroundColor: row.status === 'failed' ? '#fef2f2' : row.status === 'unknown_timeout' ? '#fffbeb' : '#eff6ff' },
      },
        h('div', { style: { fontWeight: 600 } }, `${row.key?.member_id || '未知角色'} · ${observationStateLabel(row.status)}`),
        row.key?.source_event_seq != null && h('div', { style: { fontSize: 12, color: '#6b7280' } }, `源事件编号：${row.key.source_event_seq}`),
        row.status === 'unknown_timeout' && h('div', { style: { fontSize: 12, color: '#92400e' } }, '观察窗口内未取得本轮提取完成凭据，不能判断是否写入。'),
        row.error_code === 'memory_observation_timeout' && h('div', { style: { fontSize: 12, color: '#6b7280' } }, '观察窗口已结束'),
        h('div', { style: { fontSize: 12, color: '#4b5563' } }, `层级：${row.layer || '未确认'}${row.panel_only ? ' · 面板模式' : ''}`),
        row.notice_status && h('div', { style: { fontSize: 12, color: '#4b5563' } }, `群汇报：${noticeStateLabel(row.notice_status)}${row.notice_error_code ? ' · ' + row.notice_error_code : ''}`),
        h('div', { style: { fontSize: 12, color: '#6b7280' } }, `更新时间：${row.updated_at ? new Date(row.updated_at * 1000).toLocaleString() : '未知'}`),
        row.error_code && h('div', { style: { fontSize: 12, color: row.status === 'failed' ? '#b91c1c' : '#6b7280' } }, `${row.status === 'failed' ? '错误' : '技术详情'}：${row.error_code}`),
      )),
    ),
    message && h('div', { role: 'status', style: { marginTop: 20, padding: '12px 14px', borderRadius: 8, backgroundColor: message.startsWith('插件命令出错') || message.startsWith('Error') ? '#fef2f2' : '#eff6ff', color: '#1f2937', whiteSpace: 'pre-wrap' } }, message)
  )
}

export default {
  id: 'hermes-group-project-binding',
  name: 'Hermes Group Project Binding',
  description: '在 WebApp 中选择 Canonical 群的 Team、项目和角色',
  defaultEnabled: false,
  register(ctx) {
    const disposeNotice = typeof host.onEvent === 'function'
      ? host.onEvent('notification.show', forwardMemoryStatusNotice)
      : () => {}
    const dispose = ctx.register({
      id: 'role-claim',
      area: ROUTES_AREA,
      title: 'Hermes 项目绑定',
      data: { path: '/group-project-binding' },
      render: () => h(RoleClaimPanel)
    })
    const disposePoller = startMemoryStatusToastPoller()
    let disposeNav = () => {}
    try {
      disposeNav = ctx.register({
        id: 'role-claim-nav',
        area: SIDEBAR_NAV_AREA,
        data: { path: '/group-project-binding', label: 'Hermes 项目绑定', codicon: 'project' }
      })
    } catch (error) {
      console.warn('[hermes-group-project-binding] sidebar navigation unavailable', error)
    }
    ctx.onDispose(() => {
      disposeNotice()
      disposePoller()
      dispose()
      disposeNav()
    })
  }
}

