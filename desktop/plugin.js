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
  const [sharedMemoryId, setSharedMemoryId] = useState('')
  const [memoryMode, setMemoryMode] = useState('private')
  const [memoryDraftAsset, setMemoryDraftAsset] = useState(null)
  const [memoryBinding, setMemoryBinding] = useState(null)
  const [memoryForm, setMemoryForm] = useState({
    title: '', description: '', purpose: 'project_context', priority: '100', enabled: true,
  })
  const [memoryOperationBusy, setMemoryOperationBusy] = useState(false)
  const [memoryOperationMessage, setMemoryOperationMessage] = useState('')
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
  const catalogEpoch = useRef(createRequestEpoch())
  const roleEpoch = useRef(createRequestEpoch())
  const memoryEpoch = useRef(createRequestEpoch())
  const memoryStatusEpoch = useRef(createRequestEpoch())
  const memoryBindingEpoch = useRef(createRequestEpoch())
  const memoryDraftAssetRef = useRef(null)
  const setupEpoch = useRef(createRequestEpoch())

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
    setRoomId(id)
    setCatalog(null)
    setOptions([])
    setSelections({})
    setMemoryAssets([])
    setSharedMemoryId('')
    setMemoryMode('private')
    setMemoryDraftAsset(null)
    memoryDraftAssetRef.current = null
    setMemoryBinding(null)
    setMemoryOperationMessage('')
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
    const form = agentDrafts[member.member_id] ?? AGENT_FORM_INITIAL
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
        prompt: form.prompt,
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

  const createMemoryDraft = async () => {
    if (!teamId || !memoryForm.title.trim()) {
      setSetupMessage('请填写共享记忆名称，并先选择 Team')
      return
    }
    const requestEpoch = setupEpoch.current.next()
    memoryEpoch.current.next()
    const requestId = createSetupRequestId()
    setSetupBusy(true)
    setSetupMessage('正在创建共享记忆…')
    try {
      const result = await groupOwnerSetup(roomId, {
        action: 'memory-create-draft',
        request_id: requestId,
        team_id: teamId,
        title: memoryForm.title.trim(),
        description: memoryForm.description,
      })
      if (!setupEpoch.current.isCurrent(requestEpoch)) return
      const created = result?.memory_asset || result?.asset || result?.memoryAsset || result?.data?.memory_asset
      if (!created?.id) throw new Error('共享记忆创建响应缺少稳定 ID')
      memoryDraftAssetRef.current = created
      setMemoryDraftAsset(created)
      setMemoryAssets(previous => [
        ...previous.filter(asset => asset.id !== created.id),
        created,
      ])
      setSharedMemoryId(created.id)
      setMemoryMode('existing')
      setCreatedObjects(previous => [...previous, { kind: 'Shared Chat Memory', id: created.id, status: SETUP_STATUS_COPY.created }])
      setSetupMessage(`共享记忆 ${created.id} ${SETUP_STATUS_COPY.created}`)
    } catch (error) {
      if (setupEpoch.current.isCurrent(requestEpoch)) reportSetupError(error)
    } finally {
      if (setupEpoch.current.isCurrent(requestEpoch)) setSetupBusy(false)
    }
  }

  const loadMemoryAssets = async id => {
    const requestId = memoryEpoch.current.next()
    const protectedDraft = memoryDraftAssetRef.current
    if (!protectedDraft) {
      setMemoryAssets([])
      setSharedMemoryId('')
      setMemoryMode('private')
      setMemoryDraftAsset(null)
    }
    if (!id) return
    try {
      const value = await groupQuery(roomId, { action: 'memory-assets', team_id: id })
      if (!memoryEpoch.current.isCurrent(requestId)) return
      const assets = memoryAssetItems(value)
      const merged = protectedDraft && !assets.some(asset => asset.id === protectedDraft.id)
        ? [...assets, protectedDraft]
        : assets
      setMemoryAssets(merged)
      setMessage(`已加载 ${assets.length} 个共享 Chat Memory`)
    } catch (error) {
      if (!memoryEpoch.current.isCurrent(requestId)) return
      setMessage(String(error))
    }
  }

  const loadMemoryBinding = async id => {
    const requestId = memoryBindingEpoch.current.next()
    if (!id) {
      setMemoryBinding(null)
      return
    }
    try {
      const value = await groupOwnerMemory(id, { action: 'memory-binding' })
      if (!memoryBindingEpoch.current.isCurrent(requestId) || roomId !== id) return
      setMemoryBinding(value)
      const confirmedTeamId = value?.scope?.team_id
      if (confirmedTeamId && confirmedTeamId !== teamId) setTeamId(confirmedTeamId)
    } catch {
      if (memoryBindingEpoch.current.isCurrent(requestId) && roomId === id) setMemoryBinding(null)
    }
  }

  const memoryAction = async (action, fields = {}) => {
    if (!memoryBinding?.confirmed || !memoryBinding?.can_manage) {
      setMemoryOperationMessage('当前宿主未确认你是群房主，记忆管理保持关闭')
      return
    }
    setMemoryOperationBusy(true)
    setMemoryOperationMessage('正在同步共享记忆…')
    const requestId = typeof globalThis.crypto?.randomUUID === 'function'
      ? globalThis.crypto.randomUUID()
      : `memory-${Date.now()}-${Math.random().toString(16).slice(2)}`
    try {
      await groupOwnerMemory(roomId, { action, request_id: requestId, ...fields })
      await Promise.all([loadMemoryAssets(teamId), loadMemoryBinding(roomId)])
      setMemoryOperationMessage('共享记忆已同步')
    } catch (error) {
      const text = String(error).toLowerCase()
      setMemoryOperationMessage(text.includes('owner') || text.includes('auth')
        ? '当前房主权限未通过'
        : '共享记忆操作失败，请刷新后重试')
    } finally {
      setMemoryOperationBusy(false)
    }
  }

  const confirmMemoryAction = (label, action, fields) => {
    if (typeof window !== 'undefined' && typeof window.confirm === 'function' && !window.confirm(`确认${label}？`)) return
    void memoryAction(action, fields)
  }

  const loadMemoryStatus = async id => {
    const requestId = memoryStatusEpoch.current.next()
    setMemoryStatusMessage('正在读取记忆处理状态…')
    try {
      const value = await groupQuery(id, { action: 'memory-status', limit: 20 })
      if (!memoryStatusEpoch.current.isCurrent(requestId)) return
      const statuses = memoryStatusItems(value)
      setMemoryStatuses(statuses)
      if (value?.notice_mode === 'verbose' || value?.notice_mode === 'concise') setNoticeMode(value.notice_mode)
      setMemoryStatusMessage(statuses.length ? `已加载 ${statuses.length} 条状态` : '当前没有记忆处理状态')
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

  const submit = async () => {
    if (!validateSelections()) return
    if (memoryMode === 'create' && !memoryForm.title.trim()) {
      setMessage('请填写共享记忆名称，或改用私有记忆/已有资产')
      return
    }
    const requestEpoch = setupEpoch.current.next()
    setBusy(true)
    setMessage('正在重新校验提案并等待房主确认…')
    const submitRequestId = createSetupRequestId()
    const memorySetup = memoryMode === 'create'
      ? {
        mode: 'create',
        title: memoryForm.title.trim(),
        description: memoryForm.description,
        purpose: memoryForm.purpose,
        priority: Number(memoryForm.priority),
        enabled: memoryForm.enabled,
      }
      : memoryMode === 'existing' && sharedMemoryId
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
      if (!setupEpoch.current.isCurrent(requestEpoch)) throw new Error(SETUP_STATUS_COPY.refresh)
      const proposal = prepared?.proposal
      if (!proposal || typeof proposal !== 'object') {
        const shape = prepared && typeof prepared === 'object'
          ? `keys=${Object.keys(prepared).join(',') || '<none>'}`
          : `type=${typeof prepared};length=${String(prepared ?? '').length};prefix=${String(prepared ?? '').trim().slice(0, 80)}`
        console.warn('[hermes-group-project-binding] prepare reply missing proposal', { roomId, shape })
        throw new Error(`提交前提案解析失败（${shape}），请刷新插件后重试`)
      }
      const result = await groupOwnerSubmit(roomId, {
        action: 'submit',
        request_id: submitRequestId,
        proposal,
        memory_setup: memorySetup,
      })
      if (!setupEpoch.current.isCurrent(requestEpoch)) throw new Error(SETUP_STATUS_COPY.refresh)
      await loadMemoryBinding(roomId)
      setMessage(String(result))
    } catch (error) {
      setMessage(String(error))
    } finally {
      setBusy(false)
    }
  }

  const projectBindings = memoryBinding?.scope?.shared_memory_bindings ?? []
  const visibleMemoryAssets = useMemo(() => {
    const byId = new Map((memoryAssets || []).map(asset => [asset.id, asset]))
    if (memoryDraftAsset?.id) byId.set(memoryDraftAsset.id, memoryDraftAsset)
    return [...byId.values()]
  }, [memoryAssets, memoryDraftAsset])
  const selectedLinkIds = members
    .map(member => selections[member.member_id]?.task_link_id)
    .filter(Boolean)
  const duplicateSelection = new Set(selectedLinkIds).size !== selectedLinkIds.length
  const rolesReady = Boolean(taskId) && members.length > 0
    && selectedLinkIds.length === members.length && !duplicateSelection

  return h('div', { style: PANEL_STYLE },
    h('h1', null, 'Hermes 项目绑定'),
    h('p', { style: { margin: '0 0 18px', color: '#4b5563' } }, '只绑定当前 Canonical 群。提交后由房主确认一次，后续普通群聊无需重复选择。'),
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
            memoryDraftAssetRef.current = null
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
          label: `共享 Chat Memory（${visibleMemoryAssets.length} 个可用）`,
          value: memoryMode === 'existing' ? sharedMemoryId : '',
          disabled: !teamId || busy || setupBusy,
          onChange: event => {
            setSharedMemoryId(event.target.value)
            setMemoryMode(event.target.value ? 'existing' : 'private')
            setMemoryDraftAsset(null)
          },
          hint: memoryMode === 'existing' && sharedMemoryId
            ? '已选择团队共享记忆'
            : memoryMode === 'create'
              ? '新资产会在房主确认时创建'
              : '默认只使用各角色私有记忆',
        },
          h('option', { value: '' }, '仅使用各角色私有记忆'),
          visibleMemoryAssets.map(asset => h('option', { key: asset.id, value: asset.id }, `${asset.title || '未命名记忆'} · ${asset.id}`))
        ),
        memoryDraftAsset && h('div', { role: 'status', style: { margin: '6px 0', fontSize: 12, color: '#4b5563' } }, `${memoryDraftAsset.title || memoryDraftAsset.id} · ${SETUP_STATUS_COPY.created}`),
        h(Button, {
          disabled: !teamId || setupBusy,
          onClick: () => {
            setSharedMemoryId('')
            setMemoryDraftAsset(null)
            setMemoryMode(mode => mode === 'create' ? 'private' : 'create')
          },
        }, memoryMode === 'create' ? '使用私有记忆或已有资产' : '新建空的共享 Chat Memory'),
        memoryMode === 'create' && h('div', { style: { margin: '10px 0 4px', padding: 12, borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' } },
          h('div', { style: { marginBottom: 8, fontSize: 13, color: '#4b5563' } }, '新资产在最终房主确认时创建。提交时创建，创建前不会写入群绑定。'),
          h('input', {
            value: memoryForm.title,
            placeholder: '共享记忆名称',
            'aria-label': '绑定页共享记忆名称',
            onChange: event => setMemoryForm({ ...memoryForm, title: event.target.value }),
            style: { ...SELECT_STYLE, marginBottom: 8 },
          }),
          h('textarea', {
            value: memoryForm.description,
            placeholder: '共享记忆说明（可选）',
            'aria-label': '绑定页共享记忆说明',
            onChange: event => setMemoryForm({ ...memoryForm, description: event.target.value }),
            style: { ...SELECT_STYLE, minHeight: 60, marginBottom: 8 },
          }),
          h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 } },
            h(SelectField, {
              label: '共享记忆用途', value: memoryForm.purpose,
              onChange: event => setMemoryForm({ ...memoryForm, purpose: event.target.value }),
            },
              h('option', { value: 'project_context' }, 'project_context'),
              h('option', { value: 'evidence' }, 'evidence'),
              h('option', { value: 'decisions' }, 'decisions'),
              h('option', { value: 'drafting' }, 'drafting'),
            ),
            h('label', { style: { display: 'block', fontSize: 14, fontWeight: 600 } },
              '共享记忆优先级',
              h('input', {
                type: 'number', min: 0, max: 1000, value: memoryForm.priority,
                'aria-label': '绑定页共享记忆优先级',
                onChange: event => setMemoryForm({ ...memoryForm, priority: event.target.value }),
                style: { ...SELECT_STYLE, marginTop: 6 },
              }),
            ),
          ),
          h('label', { style: { display: 'block', margin: '10px 0 0', fontSize: 14 } },
            h('input', {
              type: 'checkbox', checked: memoryForm.enabled,
              onChange: event => setMemoryForm({ ...memoryForm, enabled: event.target.checked }),
            }),
            ' 启用这项项目共享记忆绑定',
          ),
          h(Button, {
            disabled: setupBusy || !memoryForm.title.trim(),
            onClick: createMemoryDraft,
          }, setupBusy ? '创建中…' : '创建共享记忆'),
        ),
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
          disabled: !teamId || setupBusy,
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
          h(Button, { disabled: setupBusy || !taskForm.title.trim(), onClick: createTaskDraft }, setupBusy ? '创建中…' : '创建并选择 Task'),
        ),
        setupMessage && h('div', { role: 'status', style: { marginTop: 8, fontSize: 13, color: '#4b5563' } }, setupMessage),
      ),
      taskId && members.length > 0 && h('div', null,
        h('div', { style: SECTION_STYLE },
          h('h2', { style: { margin: '0 0 6px', fontSize: 17 } }, '3. 角色认领'),
          h('p', { style: { margin: '0 0 14px', fontSize: 13, color: '#4b5563' } }, '每个 profile 必须选择一个 TaskAgent 角色；确认后会锁定到当前项目。'),
        members.map(member => h('div', { key: member.member_id, style: { display: 'block', margin: '12px 0' } },
          h('span', { style: { display: 'block', fontWeight: 600, fontSize: 14, marginBottom: 6 } }, `${member.profile} · @${member.handle}`),
          h('select', { value: selections[member.member_id]?.task_link_id ?? '', onChange: event => setSelections({ ...selections, [member.member_id]: { task_link_id: event.target.value } }), 'aria-label': `${member.profile} 的角色`, style: { ...SELECT_STYLE, minHeight: 42 } },
            h('option', { value: '' }, '选择角色'),
            options.map(option => h('option', { key: option.task_agent.id, value: option.task_agent.id }, `${option.task_agent.role_in_task || '未命名角色'} · ${option.agent.name || option.agent.agent_id}`))
          ),
          h(Button, {
            disabled: setupBusy || !taskId,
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
              onChange: event => setAgentDrafts(previous => ({
                ...previous,
                [member.member_id]: { ...(previous[member.member_id] ?? AGENT_FORM_INITIAL), prompt: event.target.value },
              })),
              style: { ...SELECT_STYLE, minHeight: 60, marginBottom: 8 },
            }),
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
              disabled: setupBusy || !(agentDrafts[member.member_id]?.name ?? '').trim(),
              onClick: () => createAgentForMember(member),
            }, setupBusy ? '创建中…' : '创建并绑定 Agent'),
          )
        )),
        h('div', { style: { margin: '16px 0', padding: 12, borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' } },
          h('h3', { style: { margin: '0 0 8px', fontSize: 15 } }, '确认摘要'),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `Team：${teamId || '未选择'} · Task：${taskId || '未选择'}`),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `profile 角色：${selectedLinkIds.length}/${members.length}`),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `创建远程对象：${createdObjects.length + (memoryMode === 'create' ? 1 : 0)}`),
          h('div', { style: { fontSize: 13, color: '#4b5563' } }, `写入群绑定：${rolesReady ? '等待房主确认' : '尚未就绪'}`),
          createdObjects.map(item => h('div', { key: `${item.kind}-${item.id}`, style: { fontSize: 12, color: '#6b7280' } }, `${item.kind} ${item.id} · ${item.status}`)),
        ),
        h(Button, { disabled: busy || !taskId || duplicateSelection || members.some(member => !selections[member.member_id]?.task_link_id), onClick: submit }, busy ? '处理中…' : '提交并请求房主确认')
        ),
      )
    ),
    memoryBinding?.confirmed && memoryBinding?.can_manage && h('div', { style: SECTION_STYLE },
      h('h2', { style: { margin: '0 0 8px', fontSize: 17 } }, '4. 项目共享记忆管理'),
      h('p', { style: { margin: '0 0 14px', fontSize: 13, color: '#4b5563' } }, '新建资产默认为空。复用同一资产会共享其中的记忆内容，需要隔离时请创建新资产。'),
      h('div', { style: { marginBottom: 18 } },
        h('input', {
          value: memoryForm.title,
          placeholder: '共享记忆名称',
          'aria-label': '共享记忆名称',
          onChange: event => setMemoryForm({ ...memoryForm, title: event.target.value }),
          style: { ...SELECT_STYLE, marginBottom: 8 },
        }),
        h('textarea', {
          value: memoryForm.description,
          placeholder: '说明（可选）',
          'aria-label': '共享记忆说明',
          onChange: event => setMemoryForm({ ...memoryForm, description: event.target.value }),
          style: { ...SELECT_STYLE, minHeight: 70, marginBottom: 8 },
        }),
        h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 } },
          h(SelectField, {
            label: '用途', value: memoryForm.purpose,
            onChange: event => setMemoryForm({ ...memoryForm, purpose: event.target.value }),
          },
            h('option', { value: 'project_context' }, 'project_context'),
            h('option', { value: 'evidence' }, 'evidence'),
            h('option', { value: 'decisions' }, 'decisions'),
            h('option', { value: 'drafting' }, 'drafting'),
          ),
          h('label', { style: { display: 'block', fontSize: 14, fontWeight: 600 } },
            '优先级',
            h('input', {
              type: 'number', min: 0, max: 1000, value: memoryForm.priority,
              'aria-label': '优先级',
              onChange: event => setMemoryForm({ ...memoryForm, priority: event.target.value }),
              style: { ...SELECT_STYLE, marginTop: 6 },
            }),
          ),
        ),
        h('label', { style: { display: 'block', margin: '10px 0', fontSize: 14 } },
          h('input', {
            type: 'checkbox', checked: memoryForm.enabled,
            onChange: event => setMemoryForm({ ...memoryForm, enabled: event.target.checked }),
          }),
          ' 启用这项绑定',
        ),
        h(Button, {
          disabled: memoryOperationBusy || !memoryForm.title.trim(),
          onClick: () => memoryAction('memory-create', {
            title: memoryForm.title,
            description: memoryForm.description,
            purpose: memoryForm.purpose,
            priority: Number(memoryForm.priority),
            enabled: memoryForm.enabled,
          }),
        }, memoryOperationBusy ? '处理中…' : '新建并绑定共享记忆'),
      ),
      h('div', { style: { marginBottom: 12, fontWeight: 600 } }, '当前资产'),
      memoryAssets.map(asset => {
        const binding = projectBindings.find(item => item.memory_id === asset.id)
        return h('div', {
          key: asset.id,
          style: { margin: '8px 0', padding: '10px 12px', borderRadius: 8, backgroundColor: '#fff', border: '1px solid #d1d5db' },
        },
          h('div', { style: { fontWeight: 600 } }, `${asset.title || '未命名记忆'} · ${asset.id}`),
          h('div', { style: { fontSize: 12, color: '#4b5563' } }, `${asset.description || '无说明'} · 同步状态：${memoryBinding.memory_sync_state || 'confirmed'}`),
          h('div', { style: { fontSize: 12, color: '#6b7280' } }, `L0-L3：${JSON.stringify(asset.content_counts || asset.counts || {})} · 更新时间：${asset.last_updated || asset.updated_at || '未知'} · 最近失败：${asset.last_failure || '无'}`),
          binding && h('div', { style: { fontSize: 12, color: '#4b5563' } }, `用途：${binding.purpose} · 优先级：${binding.priority} · ${binding.enabled ? '已启用' : '已停用'} · Agent：${(binding.bound_agent_ids || []).join(', ') || '无'}`),
          h('div', { style: { marginTop: 8, display: 'flex', gap: 8, flexWrap: 'wrap' } },
            !binding && h(Button, { disabled: memoryOperationBusy, onClick: () => memoryAction('memory-bind', { asset_id: asset.id, purpose: memoryForm.purpose, priority: Number(memoryForm.priority), enabled: memoryForm.enabled }) }, '绑定到本项目'),
            binding && h(Button, { disabled: memoryOperationBusy, onClick: () => confirmMemoryAction('解除本项目绑定', 'memory-unbind', { asset_id: asset.id }) }, '解除本项目绑定'),
            binding && h(Button, { disabled: memoryOperationBusy, onClick: () => confirmMemoryAction('清空内容', 'memory-clear', { asset_id: asset.id }) }, '清空内容'),
            binding && h(Button, { disabled: memoryOperationBusy, onClick: () => confirmMemoryAction('归档', 'memory-archive', { asset_id: asset.id }) }, '归档'),
            binding && h(Button, { disabled: memoryOperationBusy, onClick: () => confirmMemoryAction('删除', 'memory-delete', { asset_id: asset.id }) }, '删除'),
          ),
        )
      }),
      h(Button, { disabled: memoryOperationBusy, onClick: () => memoryAction('memory-reconcile') }, '重同步 Agent'),
      memoryOperationMessage && h('div', { role: 'status', style: { marginTop: 10, color: '#4b5563' } }, memoryOperationMessage),
      h('div', { style: { marginTop: 8, fontSize: 12, color: '#6b7280' } }, 'L0-L3 计数会在刷新后显示于资产状态中。'),
    ),
    roomId && h('div', { style: SECTION_STYLE },
      h('h2', { style: { margin: '0 0 8px', fontSize: 17 } }, '5. 记忆状态'),
      h(SelectField, {
        label: '记忆提示级别',
        value: noticeMode,
        onChange: changeNoticeMode,
        hint: noticeMode === 'verbose' ? '仅显示插件本地脱敏、截断后的 L1 预览；不会写回记忆' : '只显示角色和写入数量',
      },
        h('option', { value: 'concise' }, '简洁：只显示写入数量'),
        h('option', { value: 'verbose' }, '详细：显示插件脱敏预览'),
      ),
      h(Button, { onClick: () => loadMemoryStatus(roomId) }, '刷新记忆状态'),
      memoryStatusMessage && h('div', { role: 'status', style: { margin: '10px 0', color: '#4b5563' } }, memoryStatusMessage),
      memoryStatuses.map(row => h('div', {
        key: `${row.key?.room_id || 'room'}-${row.key?.authority_epoch || 'epoch'}-${row.key?.source_event_seq || 'event'}-${row.key?.binding_revision || 'revision'}-${row.key?.member_id || 'member'}`,
        style: { margin: '8px 0', padding: '10px 12px', borderRadius: 8, backgroundColor: row.status === 'failed' || row.status === 'unknown_timeout' ? '#fef2f2' : '#eff6ff' },
      },
        h('div', { style: { fontWeight: 600 } }, `${row.key?.member_id || '未知角色'} · ${row.status || 'unknown'}`),
        h('div', { style: { fontSize: 12, color: '#4b5563' } }, `层级：${row.layer || '未确认'}${row.panel_only ? ' · 面板模式' : ''}`),
        h('div', { style: { fontSize: 12, color: '#6b7280' } }, `更新时间：${row.updated_at ? new Date(row.updated_at * 1000).toLocaleString() : '未知'}`),
        row.error_code && h('div', { style: { fontSize: 12, color: '#b91c1c' } }, `错误：${row.error_code}`),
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

