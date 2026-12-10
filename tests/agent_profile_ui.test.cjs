// Install matching react and react-test-renderer versions in a test-only prefix.
// Set HERMES_UI_TEST_DEPS to that prefix, then run:
// node --experimental-vm-modules --test tests/agent_profile_ui.test.cjs
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const { createRequire } = require('node:module')
const { resolve } = require('node:path')
const { test } = require('node:test')
const { SourceTextModule, SyntheticModule } = require('node:vm')

const testRequire = process.env.HERMES_UI_TEST_DEPS
  ? createRequire(resolve(process.env.HERMES_UI_TEST_DEPS, 'package.json'))
  : require
const React = testRequire('react')
const { act, create } = testRequire('react-test-renderer')
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const pluginPath = resolve(__dirname, '../desktop/plugin.js')
const pluginSource = readFileSync(pluginPath, 'utf8')
const rpcPrefix = 'plugin.hermes-group-project-binding.group-binding.'
const roomId = 'room-fixture'
const sessionId = 'session-fixture'
const teamId = 'team-fixture'
const taskId = 'task-fixture'
const member = { member_id: 'member-fixture', profile: 'Analyst', handle: 'analyst' }
const firstLink = 'link-fixture-1'
const secondLink = 'link-fixture-2'
const firstAgent = 'agent-fixture-1'
const secondAgent = 'agent-fixture-2'
const initialAgent = {
  agent_id: firstAgent,
  name: 'Fresh Tencent name',
  description: 'Existing description',
  prompt: 'Existing prompt',
}
const target = {
  room_id: roomId, session_id: sessionId, team_id: teamId,
  task_id: taskId, member_id: member.member_id, task_link_id: firstLink,
}
const roleOptions = [
  { task_agent: { id: firstLink, role_in_task: member.handle }, agent: { agent_id: firstAgent, name: 'Old catalog name' } },
  { task_agent: { id: secondLink, role_in_task: 'reviewer' }, agent: { agent_id: secondAgent, name: 'Reviewer in catalog' } },
]

function profile(agent = initialAgent, overrides = {}) {
  return { agent, profile_digest: 'digest-opened', editable: true, ...overrides }
}

function wrap(value) {
  return { result: { output: JSON.stringify(value) } }
}

function deferred() {
  let resolve
  const promise = new Promise(complete => { resolve = complete })
  return { promise, resolve }
}

function preparedProposal() {
  return { version: 2, digest: 'proposal-fixture', scope: {
    space_id: 'space-fixture', room_id: roomId, authority_epoch: 7,
    team_id: teamId, task_id: taskId,
    roles: { [member.member_id]: {
      profile: member.profile, handle: member.handle, role_in_task: member.handle,
      task_link_id: firstLink, agent_id: firstAgent, conversation_id: 'conversation-fixture',
    } },
  } }
}

function synthetic(exports) {
  return new SyntheticModule(Object.keys(exports), function () {
    for (const [key, value] of Object.entries(exports)) this.setExport(key, value)
  })
}

async function openPanel(t, replyToAgent, memoryOptions = {}) {
  const agentCalls = []
  const setupCalls = []
  const memoryCalls = []
  const queryCalls = []
  const submitCalls = []
  let currentMemoryBinding = memoryOptions.memoryBinding ?? { confirmed: false }
  let currentMemoryAssets = memoryOptions.memoryAssets ?? []
  const queryReplies = {
    catalog: { room: { members: [member] }, catalog: [{ team: { team_id: teamId }, tasks: [{ task_id: taskId }] }] },
    roles: { room: { members: [member] }, options: roleOptions },
    prepare: { proposal: preparedProposal() },
    'memory-assets': { assets: currentMemoryAssets },
    'memory-status': { statuses: memoryOptions.memoryStatuses ?? [] },
  }
  const unexpectedCalls = []
  const host = {
    async request(method, params) {
      if (method === 'groups.list') return { rooms: [{ room_id: roomId }] }
      if (method === 'session.list' && params.title === `Group: ${roomId}`) {
        return { sessions: [{ source: 'bot_room', room_id: roomId, session_id: sessionId }] }
      }
      if (method === `${rpcPrefix}query` && Object.hasOwn(queryReplies, params.action)) {
        queryCalls.push(params)
        if (params.action === 'prepare' && memoryOptions.onPrepare) return await memoryOptions.onPrepare(params)
        if (params.action === 'memory-assets') return memoryOptions.onMemoryAssetsQuery
          ? await memoryOptions.onMemoryAssetsQuery(params)
          : wrap({ assets: currentMemoryAssets })
        return wrap(queryReplies[params.action])
      }
      if (method === `${rpcPrefix}submit`) {
        submitCalls.push(params)
        return await memoryOptions.onSubmit(params)
      }
      if (method === `${rpcPrefix}memory`) {
        if (params.action === 'memory-binding') {
          const value = memoryOptions.onMemoryBindingQuery
            ? await memoryOptions.onMemoryBindingQuery(currentMemoryBinding, params)
            : currentMemoryBinding
          return wrap(value)
        }
        memoryCalls.push(params)
        if (memoryOptions.onMemoryAction) {
          const result = await memoryOptions.onMemoryAction(params)
          if (result?.binding) currentMemoryBinding = result.binding
          if (result?.assets) currentMemoryAssets = result.assets
          return wrap(result?.response ?? {})
        }
      }
      if (method === `${rpcPrefix}agent`) {
        agentCalls.push(params)
        return await replyToAgent(params)
      }
      if (method === `${rpcPrefix}setup`) {
        setupCalls.push(params)
        return memoryOptions.onSetup
          ? await memoryOptions.onSetup(params)
          : wrap({ task_agent: { id: 'created-link-fixture' }, agent: { agent_id: 'created-agent-fixture', name: params.name } })
      }
      unexpectedCalls.push({ method, params })
      throw new Error(`Unexpected fixture request ${method} ${params?.action}`)
    },
  }
  const sdk = synthetic({
    Button: props => React.createElement('button', props),
    ROUTES_AREA: 'routes',
    host,
  })
  const react = synthetic({ default: React, ...React })
  const plugin = new SourceTextModule(pluginSource, { identifier: pluginPath })
  await plugin.link(specifier => {
    if (specifier === 'react') return react
    assert.equal(specifier, '@hermes/plugin-sdk')
    return sdk
  })
  await plugin.evaluate()

  let route
  let dispose
  plugin.namespace.default.register({
    register(entry) {
      if (entry.id === 'role-claim') route = entry
      return () => {}
    },
    onDispose(disposePlugin) { dispose = disposePlugin },
  })
  let renderer
  const unmount = async () => {
    if (!renderer) return
    await act(async () => renderer.unmount())
    renderer = null
  }
  t.after(async () => {
    await unmount()
    dispose()
    assert.deepEqual(unexpectedCalls, [])
  })
  await act(async () => { renderer = create(route.render()) })

  const byLabel = label => renderer.root.findByProps({ 'aria-label': label })
  const buttons = label => renderer.root.findAllByType('button').filter(node => node.children.join('') === label)
  const button = label => {
    const matches = buttons(label)
    assert.equal(matches.length, 1, `Expected one button named ${label}`)
    return matches[0]
  }
  const change = async (label, value) => {
    const control = byLabel(label)
    assert.ok(!control.props.disabled, `Expected ${label} to be editable`)
    await act(async () => { await control.props.onChange({ target: { value } }) })
  }
  const check = async (label, checked) => {
    const control = byLabel(label)
    assert.ok(!control.props.disabled, `Expected ${label} to be editable`)
    await act(async () => { await control.props.onChange({ target: { checked } }) })
  }
  const click = async label => {
    const control = button(label)
    assert.ok(!control.props.disabled, `Expected ${label} to be enabled`)
    // A deferred RPC can stay pending while the user changes the selected role.
    await act(async () => { void control.props.onClick() })
  }
  const status = () => renderer.root.findAllByProps({ role: 'status' }).map(node => node.children.join('')).join('\n')
  const visibleText = () => renderer.root.findAll(node => typeof node.type === 'string')
    .flatMap(node => node.children.filter(child => typeof child === 'string')).join('\n')
  const textNode = text => renderer.root.findAll(node => typeof node.type === 'string')
    .find(node => node.children.length === 1 && node.children[0] === text)
  const optionText = value => byLabel(`${member.profile} 的角色`).findAllByType('option')
    .find(option => option.props.value === value).children.join('')

  await change('项目 Task', taskId)
  assert.equal(byLabel(`${member.profile} 的角色`).props.value, firstLink)
  assert.deepEqual(agentCalls, [])
  return { agentCalls, setupCalls, memoryCalls, queryCalls, submitCalls, byLabel, button, buttons, change, check, click, optionText, status, textNode, unmount, visibleText }
}

const roleLabel = `${member.profile} 的角色`
const nameLabel = `${member.profile} 的已有 Agent 名称`
const descriptionLabel = `${member.profile} 的已有 Agent 说明`
const promptLabel = `${member.profile} 的已有 Agent 提示词`
const existingSkillPolicyLabel = `${member.profile} 的已有 Agent 技能来源偏好`
const newSkillPolicyLabel = `${member.profile} 的 Agent 技能来源偏好`
const openLabel = '编辑已有 Agent'
const saveLabel = '保存 Agent 资料'
const retryRefreshLabel = '重试会话刷新'
const sharedPermissionLabel = '公共记忆写入权限'
const saveSharedPermissionsLabel = '保存权限并同步 Agent 说明'
const syncSharedGuidanceLabel = '同步 Agent 协作说明'

function sharedBinding(policy = { writer_member_id: member.member_id, policy_version: 1 }, overrides = {}) {
  return {
    confirmed: true, can_manage: true, scope_digest: 'scope-before', memory_sync_state: 'confirmed',
    scope: {
      space_id: 'space-fixture', room_id: roomId, authority_epoch: 7,
      team_id: teamId, task_id: taskId,
      roles: { [member.member_id]: { agent_id: firstAgent, conversation_id: 'conversation-fixture' } },
      shared_memory_bindings: [],
      shared_memory_policy: policy,
    },
    ...overrides,
  }
}

const submitLabel = '确认并保存群项目绑定'
const submitStatusLabel = '群项目绑定提交结果'
const savedReply = '本群项目已确认，可以正常聊天'

test('binding submission reports progress beside its confirmation controls and keeps a local operation log', async t => {
  const prepared = deferred()
  const saved = deferred()
  const panel = await openPanel(t, () => wrap(profile()), {
    onPrepare: () => prepared.promise,
    onSubmit: () => saved.promise,
  })
  await panel.click(panel.buttons(submitLabel).length ? submitLabel : '提交并请求房主确认')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /正在校验/)
  const summary = panel.textNode('确认摘要').parent
  assert.equal(panel.byLabel(submitStatusLabel).parent, summary)
  assert.equal(panel.button('保存中…').props.disabled, true)
  assert.equal(panel.byLabel(roleLabel).props.disabled, true)
  await act(async () => prepared.resolve(wrap({ proposal: { scope: {
    team_id: teamId, task_id: taskId,
    roles: { [member.member_id]: { task_link_id: firstLink, agent_id: firstAgent } },
  } } })))
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /正在保存/)
  assert.equal(panel.submitCalls.length, 1)
  await act(async () => saved.resolve(wrap(savedReply)))
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /已保存.*状态.*未确认/)
  const log = panel.byLabel('群项目绑定操作日志').findAllByType('li').map(row => row.children.join('')).join('\n')
  assert.match(log, /正在校验[\s\S]*正在保存[\s\S]*已保存/)
  assert.doesNotMatch(panel.visibleText(), /等待房主确认/)
  assert.match(panel.visibleText(), /自动 L1.*不记录项目绑定/)
})

test('binding success survives unrelated history refreshes and confirms the exact saved selection', async t => {
  let committed = false
  const binding = sharedBinding()
  binding.scope.roles[member.member_id].task_link_id = firstLink
  const panel = await openPanel(t, () => wrap(profile()), {
    onMemoryBindingQuery: () => committed ? binding : { confirmed: false },
    onSubmit: () => { committed = true; return wrap(savedReply) },
  })
  await panel.click(panel.buttons(submitLabel).length ? submitLabel : '提交并请求房主确认')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /已保存.*重新读取已确认/)
  assert.match(panel.visibleText(), /写入群绑定：已保存/)
  await panel.click('刷新观察记录')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /已保存.*重新读取已确认/)
  assert.equal(panel.submitCalls.length, 1)
})

test('binding proposal rejection stays visible and never claims a saved binding', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    onSubmit: () => wrap('project changed while approval was pending'),
  })
  await panel.click(panel.buttons(submitLabel).length ? submitLabel : '提交并请求房主确认')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /未保存.*项目.*变化/)
  assert.doesNotMatch(panel.byLabel(submitStatusLabel).children.join(''), /已保存/)
  assert.equal(panel.submitCalls.length, 1)
})

test('a prepare failure reports no submission and does not call the owner save RPC', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    onPrepare: () => { throw new Error('catalog unavailable') },
  })
  await panel.click(panel.buttons(submitLabel).length ? submitLabel : '提交并请求房主确认')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /未提交.*catalog unavailable/)
  assert.equal(panel.submitCalls.length, 0)
})

test('a timed out binding save only rereads status and does not resubmit an unknown write', async t => {
  let committed = false
  const binding = sharedBinding()
  binding.scope.roles[member.member_id].task_link_id = firstLink
  const panel = await openPanel(t, () => wrap(profile()), {
    onMemoryBindingQuery: () => committed ? binding : { confirmed: false },
    onSubmit: () => { throw new Error('RPC timeout') },
  })
  await panel.click(panel.buttons(submitLabel).length ? submitLabel : '提交并请求房主确认')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /结果待确认/)
  assert.equal(panel.button(submitLabel).props.disabled, true)
  assert.equal(panel.submitCalls.length, 1)
  committed = true
  await panel.click('重新读取绑定状态')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /当前绑定已匹配.*提交回执仍未知/)
  assert.equal(panel.submitCalls.length, 1)
})

test('a timeout cannot confirm an older binding with a different role or selected memory', async t => {
  const binding = sharedBinding()
  binding.scope.roles[member.member_id] = { agent_id: secondAgent, task_link_id: secondLink }
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: binding,
    onSubmit: () => { throw new Error('connection closed') },
  })
  await panel.click(panel.buttons(submitLabel).length ? submitLabel : '提交并请求房主确认')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /结果待确认.*不匹配/)
  assert.doesNotMatch(panel.byLabel(submitStatusLabel).children.join(''), /当前绑定已匹配/)
})

test('a known owner rejection is a visible failure instead of an inconclusive write', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    onSubmit: () => { throw new Error('owner authorization denied') },
  })
  await panel.click(panel.buttons(submitLabel).length ? submitLabel : '提交并请求房主确认')
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /保存失败.*owner authorization denied/)
  assert.equal(panel.button(submitLabel).props.disabled, false)
})

test('an existing memory selection is confirmed using canonical memory_id and its binding settings', async t => {
  const assetId = 'chat_memory-selected'
  const binding = sharedBinding()
  binding.scope.roles[member.member_id].task_link_id = firstLink
  binding.scope.shared_memory_bindings = [{ memory_id: assetId, purpose: 'project_context', priority: 100, enabled: true }]
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: binding, memoryAssets: [{ id: assetId, title: 'Selected memory' }],
    onSubmit: () => wrap(savedReply),
  })
  await panel.change('已有团队共享记忆来源（可选，1 个）', assetId)
  await panel.click(submitLabel)
  assert.equal(panel.submitCalls[0].memory_setup.asset_id, assetId)
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /重新读取已确认/)
})

test('an older memory binding cannot confirm an unknown submission for another selected memory', async t => {
  const assetId = 'chat_memory-selected'
  const binding = sharedBinding()
  binding.scope.roles[member.member_id].task_link_id = firstLink
  binding.scope.shared_memory_bindings = [{ memory_id: 'chat_memory-other', purpose: 'project_context', priority: 100, enabled: true }]
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: binding, memoryAssets: [{ id: assetId, title: 'Selected memory' }],
    onSubmit: () => { throw new Error('owner RPC timeout') },
  })
  await panel.change('已有团队共享记忆来源（可选，1 个）', assetId)
  await panel.click(submitLabel)
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /结果待确认.*不匹配/)
  assert.equal(panel.submitCalls.length, 1)
})

test('a binding submission disables creation buttons in already open Task and Agent drafts', async t => {
  const pending = deferred()
  const panel = await openPanel(t, () => wrap(profile()), { onPrepare: () => pending.promise })
  await panel.click('新建 Task')
  await panel.change('Task 标题', 'New task')
  await panel.click('新建 Agent')
  await panel.change(`${member.profile} 的 Agent 名称`, 'New agent')
  await panel.click(submitLabel)
  assert.equal(panel.button('创建并选择 Task').props.disabled, true)
  assert.equal(panel.button('创建并绑定 Agent').props.disabled, true)
})

test('a second prepare failure does not reuse the previous successful submission attempt', async t => {
  let preparations = 0
  const panel = await openPanel(t, () => wrap(profile()), {
    onPrepare: () => {
      if (++preparations === 2) throw new Error('catalog unavailable')
      return wrap({ proposal: { scope: { team_id: teamId, task_id: taskId, roles: {} } } })
    },
    onSubmit: () => wrap(savedReply),
  })
  await panel.click(submitLabel)
  await panel.click(submitLabel)
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /未提交.*catalog unavailable/)
  assert.equal(panel.submitCalls.length, 1)
})

test('a failed status reread preserves an explicit save acknowledgement', async t => {
  let committed = false
  const panel = await openPanel(t, () => wrap(profile()), {
    onMemoryBindingQuery: () => { if (committed) throw new Error('read unavailable'); return { confirmed: false } },
    onSubmit: () => { committed = true; return wrap(savedReply) },
  })
  await panel.click(submitLabel)
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /已保存.*重新读取失败.*read unavailable/)
  assert.equal(panel.submitCalls.length, 1)
})

test('an unmounted binding panel discards a late submit response before any status reread', async t => {
  const pending = deferred()
  let reads = 0
  const panel = await openPanel(t, () => wrap(profile()), {
    onMemoryBindingQuery: () => { reads += 1; return { confirmed: false } },
    onSubmit: () => pending.promise,
  })
  await panel.click(submitLabel)
  const before = reads
  await panel.unmount()
  await act(async () => pending.resolve(wrap(savedReply)))
  assert.equal(reads, before)
})

test('a stale authority epoch or role conversation cannot confirm a timed out binding', async t => {
  for (const staleField of ['authority_epoch', 'conversation_id']) {
    const binding = sharedBinding()
    binding.scope.roles[member.member_id].task_link_id = firstLink
    if (staleField === 'authority_epoch') binding.scope.authority_epoch = 6
    else binding.scope.roles[member.member_id].conversation_id = 'old-conversation'
    const panel = await openPanel(t, () => wrap(profile()), {
      memoryBinding: binding,
      onSubmit: () => { throw new Error('RPC timeout') },
    })
    await panel.click(submitLabel)
    assert.match(panel.byLabel(submitStatusLabel).children.join(''), /结果待确认.*不匹配/)
  }
})

test('rapid repeated activation starts one binding save and the operation log stays bounded', async t => {
  const pending = deferred()
  const panel = await openPanel(t, () => wrap(profile()), { onSubmit: () => pending.promise })
  const activation = panel.button(submitLabel).props.onClick
  await act(async () => { void activation(); void activation() })
  assert.equal(panel.submitCalls.length, 1)
  await act(async () => pending.resolve(wrap(savedReply)))
  for (let count = 0; count < 9; count += 1) await panel.click('重新读取绑定状态')
  assert.equal(panel.byLabel('群项目绑定操作日志').findAllByType('li').length, 8)
  assert.equal(panel.submitCalls.length, 1)
})

test('an unrecognized save response stays inconclusive instead of stringifying an object as success', async t => {
  const panel = await openPanel(t, () => wrap(profile()), { onSubmit: () => wrap({ status: 'unexpected' }) })
  await panel.click(submitLabel)
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /结果待确认/)
  assert.doesNotMatch(panel.byLabel(submitStatusLabel).children.join(''), /已保存|\[object Object\]/)
  assert.equal(panel.submitCalls.length, 1)
})

test('an older binding read cannot overwrite the saved selection or clear its submission log', async t => {
  const pending = deferred()
  let reads = 0
  const fresh = sharedBinding()
  fresh.scope.roles[member.member_id].task_link_id = firstLink
  const stale = sharedBinding()
  stale.scope.team_id = 'old-team'
  const panel = await openPanel(t, () => wrap(profile()), {
    onMemoryBindingQuery: () => ++reads === 1 ? pending.promise : fresh,
    onSubmit: () => wrap(savedReply),
  })
  await panel.click(submitLabel)
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /重新读取已确认/)
  await act(async () => pending.resolve(stale))
  assert.equal(panel.byLabel('Team').props.value, teamId)
  assert.match(panel.byLabel(submitStatusLabel).children.join(''), /重新读取已确认/)
})

test('project submission and public memory configuration cannot write concurrently', async t => {
  const pending = deferred()
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(), onMemoryAction: () => pending.promise,
    onSubmit: () => wrap(savedReply),
  })
  await panel.click(saveSharedPermissionsLabel)
  assert.equal(panel.button(submitLabel).props.disabled, true)
})

test('a slow initial binding read survives normal role selection before any submission', async t => {
  const pending = deferred()
  const panel = await openPanel(t, () => wrap(profile()), { onMemoryBindingQuery: () => pending.promise })
  await panel.change(roleLabel, secondLink)
  await act(async () => pending.resolve(sharedBinding()))
  assert.equal(panel.buttons(saveSharedPermissionsLabel).length, 1)
  assert.equal(panel.byLabel(roleLabel).props.value, secondLink)
  assert.equal(panel.submitCalls.length, 0)
})

test('automatic L1 timeout is an amber inconclusive observation with its historical source event', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryStatuses: [{
      key: { room_id: roomId, member_id: member.member_id, source_event_seq: 314 },
      status: 'unknown_timeout', layer: 'L1', error_code: 'memory_observation_timeout',
    }],
  })

  const heading = panel.textNode(`${member.member_id} · 写入情况未确认`)
  assert.ok(heading, 'Expected an inconclusive Chinese observation label')
  assert.equal(heading.parent.props.style.backgroundColor, '#fffbeb')
  assert.match(panel.visibleText(), /观察窗口内未取得本轮提取完成凭据，不能判断是否写入/)
  assert.match(panel.visibleText(), /观察窗口已结束/)
  assert.match(panel.visibleText(), /源事件编号：314/)
  const detail = panel.textNode('技术详情：memory_observation_timeout')
  assert.ok(detail, 'Keep the stored code available for diagnosis')
  assert.notEqual(detail.props.style.color, '#b91c1c')
  assert.doesNotMatch(panel.visibleText(), /错误：memory_observation_timeout/)
})

test('a real automatic L1 observation failure retains its red failure card and original error code', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryStatuses: [{
      key: { room_id: roomId, member_id: member.member_id, source_event_seq: 315 },
      status: 'failed', error_code: 'memory_generation_log_error',
    }],
  })

  const heading = panel.textNode(`${member.member_id} · 观察失败`)
  assert.ok(heading, 'Expected a Chinese failure label')
  assert.equal(heading.parent.props.style.backgroundColor, '#fef2f2')
  assert.equal(panel.textNode('错误：memory_generation_log_error').props.style.color, '#b91c1c')
})

test('a confirmed automatic L1 observation shows a Chinese write-evidence label', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryStatuses: [{
      key: { room_id: roomId, member_id: member.member_id, source_event_seq: 316 },
      status: 'updated', layer: 'L1', new_ids: ['native-record'],
    }],
  })

  const heading = panel.textNode(`${member.member_id} · 观察窗口内发现 L1 写入`)
  assert.ok(heading, 'Expected confirmed L1 evidence to stay distinct from unknown and failed')
  assert.equal(heading.parent.props.style.backgroundColor, '#eff6ff')
  assert.match(panel.visibleText(), /源事件编号：316/)
})

test('refreshing automatic L1 history only rereads records and keeps public memory receipts and controls independent', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(undefined, { shared_requests: [
      { request_id: 'public-receipt', status: 'verified', admin_review: 'pending' },
    ] }),
    memoryStatuses: [{
      key: { room_id: roomId, member_id: member.member_id, source_event_seq: 317 },
      status: 'unknown_timeout', error_code: 'memory_observation_timeout',
    }],
    onMemoryAction: async () => ({ response: { guidance_sync: { status: 'complete', agents: {
      [firstAgent]: { status: 'unchanged', refresh: { status: 'no_sessions' } },
    } } } }),
  })

  assert.match(panel.visibleText(), /5\. 自动 L1 观察记录/)
  assert.match(panel.visibleText(), /各 Agent 自动 L1.*公共记忆提交回执显示在上方公共记忆区域/)
  assert.match(panel.visibleText(), /刷新仅重新读取历史记录，不触发提取，也不重新查询腾讯/)
  const before = panel.queryCalls.filter(call => call.action === 'memory-status').length
  await panel.click('刷新观察记录')
  assert.equal(panel.queryCalls.filter(call => call.action === 'memory-status').length, before + 1)
  assert.match(panel.status(), /已加载 1 条自动 L1 观察记录/)
  assert.match(panel.visibleText(), /写入情况未确认/)
  assert.match(panel.visibleText(), /提交：public-receipt/)
  assert.match(panel.visibleText(), /共享读取已验证/)
  assert.match(panel.visibleText(), /待管理员查询确认/)
  assert.deepEqual(panel.memoryCalls, [])
  await panel.click(syncSharedGuidanceLabel)
  assert.equal(panel.memoryCalls[0].action, 'sync-shared-memory-guidance')
})

test('asset cards show the native Hub millisecond timestamp in local time', async t => {
  const timestamp = 1796427135602
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: {
      confirmed: true, can_manage: true,
      scope: { team_id: teamId, task_id: taskId, shared_memory_bindings: [] },
    },
    memoryAssets: [{ id: 'mem-timestamp', title: 'Native Hub asset', updated_at_ms: timestamp }],
  })
  assert.ok(panel.visibleText().includes(`更新时间：${new Date(timestamp).toLocaleString()}`))
})

test('asset timestamps retain ISO compatibility and identify missing or invalid values', async t => {
  const timestamp = '2026-12-04T23:32:15.602Z'
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: {
      confirmed: true, can_manage: true,
      scope: { team_id: teamId, task_id: taskId, shared_memory_bindings: [] },
    },
    memoryAssets: [
      { id: 'mem-iso', updated_at_ms: null, updated_at: timestamp },
      { id: 'mem-missing', updated_at_ms: 0 },
      { id: 'mem-invalid', updated_at_ms: Number.NaN, updated_at: 'invalid date' },
    ],
  })
  assert.ok(panel.visibleText().includes(`更新时间：${new Date(timestamp).toLocaleString()}`))
  assert.equal(panel.visibleText().split('更新时间：未提供').length - 1, 2)
})

test('memory cards keep L1 content time separate from the asset metadata time', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(),
    memoryAssets: [{
      id: 'chat_memory-team-source', updated_at: '2026-12-06T22:56:45.353Z',
      l1_content_update: { status: 'updated', updated_at: '2026-12-07T22:32:23.565Z' },
    }],
  })
  assert.ok(panel.visibleText().includes(`资产更新时间：${new Date('2026-12-06T22:56:45.353Z').toLocaleString()}`))
  assert.ok(panel.visibleText().includes(`最近 L1 内容更新：${new Date('2026-12-07T22:32:23.565Z').toLocaleString()}`))
})

test('memory cards distinguish absent L1 content, missing sources, missing times and query failures', async t => {
  const updates = [
    [{ status: 'empty' }, '暂无 L1 内容'],
    [{ status: 'unavailable', reason: 'no_native_source' }, '无原生内容来源'],
    [{ status: 'unavailable', reason: 'missing_timestamp' }, '未提供内容时间'],
    [{ status: 'updated', updated_at: 'invalid date' }, '未提供内容时间'],
    [{ status: 'error' }, '查询失败，请刷新重试'],
    [undefined, '尚未查询'],
  ]
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(),
    memoryAssets: updates.map(([value], index) => ({
      id: `chat_memory-team-source${index}`, updated_at: '2026-12-06T22:56:45.353Z',
      l1_content_update: value,
    })),
  })
  for (const [, text] of updates) assert.ok(panel.visibleText().includes(`最近 L1 内容更新：${text}`))
  assert.ok(!panel.visibleText().includes(`最近 L1 内容更新：${new Date('2026-12-06T22:56:45.353Z').toLocaleString()}`))
})

test('refreshing public memory state rereads L1 time and marks a failed refresh instead of showing stale time', async t => {
  const pending = deferred()
  let refreshes = 0
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(),
    onMemoryAssetsQuery: () => {
      refreshes += 1
      if (refreshes === 2) return pending.promise
      if (refreshes > 2) throw new Error('Memory Hub unavailable')
      return wrap({ assets: [{ id: 'chat_memory-team-source', l1_content_update: {
        status: 'updated', updated_at: '2026-12-06T22:56:45.353Z',
      } }] })
    },
  })
  assert.equal(refreshes, 1)
  await panel.click('刷新公共记忆状态')
  assert.equal(refreshes, 2)
  assert.match(panel.visibleText(), /最近 L1 内容更新：查询中/)
  await act(async () => pending.resolve(wrap({ assets: [{ id: 'chat_memory-team-source', l1_content_update: {
    status: 'updated', updated_at: '2026-12-07T22:32:23.565Z',
  } }] })))
  assert.ok(panel.visibleText().includes(`最近 L1 内容更新：${new Date('2026-12-07T22:32:23.565Z').toLocaleString()}`))
  await panel.click('刷新公共记忆状态')
  assert.equal(refreshes, 3)
  assert.match(panel.visibleText(), /最近 L1 内容更新：查询失败，请刷新重试/)
  assert.deepEqual(panel.memoryCalls, [])
})

test('existing memory assets show project binding controls without opening advanced settings', async t => {
  const assetId = 'mem-existing-team-asset'
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: {
      confirmed: true, can_manage: true, scope_digest: 'scope-current',
      scope: { team_id: teamId, task_id: taskId, shared_memory_bindings: [] },
    },
    memoryAssets: [{ id: assetId, title: 'Existing shared memory' }],
    onMemoryAction: async () => ({ response: {} }),
  })

  const bind = panel.button('绑定到本项目')
  for (let ancestor = bind.parent; ancestor; ancestor = ancestor.parent) {
    assert.ok(ancestor.type !== 'details' || ancestor.props.open, 'Existing memory binding must be visible')
  }
  const sources = panel.byLabel('已有团队共享记忆来源（可选，1 个）')
  assert.ok(sources.findAllByType('option').some(option => option.props.value === assetId))
  await panel.click('绑定到本项目')
  assert.equal(panel.memoryCalls.length, 1)
  assert.equal(panel.memoryCalls[0].action, 'memory-bind')
  assert.equal(panel.memoryCalls[0].asset_id, assetId)
})

test('existing native source binding is visible and updates its project state after saving', async t => {
  const assetId = `chat_memory-${teamId}-existing-agent`
  const initialBinding = {
    confirmed: true, can_manage: true, scope_digest: 'scope-current',
    scope: { team_id: teamId, task_id: taskId, shared_memory_bindings: [] },
  }
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: initialBinding,
    memoryAssets: [{ id: assetId, title: 'Existing agent memory' }],
    onMemoryAction: async () => ({
      response: {},
      binding: {
        ...initialBinding,
        scope: {
          ...initialBinding.scope,
          shared_memory_bindings: [{ memory_id: assetId, purpose: 'project_context', priority: 100, enabled: true, bound_agent_ids: [firstAgent] }],
        },
      },
    }),
  })

  for (let ancestor = panel.button('绑定到本项目').parent; ancestor; ancestor = ancestor.parent) {
    assert.ok(ancestor.type !== 'details' || ancestor.props.open, 'Existing memory binding must be visible')
  }
  assert.match(panel.visibleText(), /未绑定到本项目/)
  await panel.click('绑定到本项目')
  assert.equal(panel.memoryCalls[0].asset_id, assetId)
  assert.equal(panel.buttons('绑定到本项目').length, 0)
  assert.equal(panel.buttons('解除本项目绑定').length, 1)
  assert.match(panel.visibleText(), /已绑定到本项目/)
  assert.match(panel.status(), /已绑定到本项目/)
})

test('binding action response wins over a stale binding refresh', async t => {
  const assetId = `chat_memory-${teamId}-stale-refresh`
  const initialBinding = {
    confirmed: true, can_manage: true, scope_digest: 'scope-current',
    scope: { team_id: teamId, task_id: taskId, shared_memory_bindings: [] },
  }
  const updatedScope = {
    ...initialBinding.scope,
    shared_memory_bindings: [{ memory_id: assetId, purpose: 'project_context', priority: 100, enabled: true, bound_agent_ids: [firstAgent] }],
  }
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: initialBinding,
    memoryAssets: [{ id: assetId, title: 'Stale refresh source' }],
    onMemoryAction: async () => ({ response: { scope: updatedScope }, binding: { ...initialBinding, scope: updatedScope } }),
    onMemoryBindingQuery: async () => initialBinding,
  })

  await panel.click('绑定到本项目')
  assert.equal(panel.buttons('绑定到本项目').length, 0)
  assert.equal(panel.buttons('解除本项目绑定').length, 1)
  assert.match(panel.visibleText(), /已绑定到本项目/)
})

test('a rejected binding displays its error beside the asset action', async t => {
  const assetId = 'mem-binding-rejected'
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: {
      confirmed: true, can_manage: true, scope_digest: 'scope-current',
      scope: { team_id: teamId, task_id: taskId, shared_memory_bindings: [] },
    },
    memoryAssets: [{ id: assetId, title: 'Binding rejected asset' }],
    onMemoryAction: async () => { throw new Error('room notes exceed the 4096 byte limit') },
  })

  await panel.click('绑定到本项目')

  assert.equal(panel.memoryCalls[0].asset_id, assetId)
  assert.equal(panel.buttons('解除本项目绑定').length, 0)
  let card = panel.button('绑定到本项目').parent
  while (card && !(card.type === 'div' && card.props.style?.border === '1px solid #d1d5db')) card = card.parent
  assert.ok(card, 'Expected the asset card')
  const localStatus = card.findAllByProps({ role: 'status' })
  assert.equal(localStatus.length, 1, 'The asset card must show the operation result')
  assert.match(localStatus[0].children.join(''), /共享记忆操作失败.*4096 byte limit/)
})

test('existing memory binding controls remain disabled for a viewer', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: {
      confirmed: true, can_manage: false,
      scope: { team_id: teamId, task_id: taskId, shared_memory_bindings: [] },
    },
    memoryAssets: [{ id: 'mem-existing-team-asset', title: 'Existing shared memory' }],
  })

  assert.equal(panel.button('绑定到本项目').props.disabled, true)
  assert.deepEqual(panel.memoryCalls, [])
})

test('confirmed project can explicitly create and bind a native public memory source', async t => {
  const initialBinding = {
    confirmed: true,
    can_manage: true,
    scope_digest: 'digest-before',
    scope: {
      team_id: teamId,
      task_id: taskId,
      roles: { [member.member_id]: { agent_id: firstAgent } },
      shared_memory_bindings: [],
    },
  }
  const sourceId = `chat_memory-${teamId}-public-source`
  const initializedBinding = {
    ...initialBinding,
    scope_digest: 'digest-after',
    scope: {
      ...initialBinding.scope,
      shared_memory_source: { asset_id: sourceId, status: 'ready' },
      shared_memory_bindings: [{ memory_id: sourceId, enabled: true, bound_agent_ids: [firstAgent] }],
    },
  }
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: initialBinding,
    memoryAssets: [],
    onMemoryAction: async params => ({
      response: { scope: initializedBinding.scope, request_id: params.request_id },
      binding: initializedBinding,
      assets: [{ id: sourceId, title: 'hermes-shared' }],
    }),
  })

  assert.match(panel.visibleText(), /创建并绑定公共记忆来源/)
  await panel.click('创建并绑定公共记忆来源')

  assert.equal(panel.memoryCalls.length, 1)
  assert.equal(panel.memoryCalls[0].action, 'initialize-shared-memory')
  assert.equal(panel.memoryCalls[0].expected_scope_digest, 'digest-before')
  assert.ok(panel.memoryCalls[0].request_id)
  assert.match(panel.visibleText(), new RegExp(sourceId))
  assert.doesNotMatch(panel.visibleText(), /等待管理员首次提交内容/)
})

test('legacy shared permissions stay administrator-only until the owner saves a different mode', async t => {
  const panel = await openPanel(t, () => wrap(profile()), { memoryBinding: sharedBinding() })

  assert.equal(panel.byLabel(sharedPermissionLabel).props.value, 'admin_only')
  assert.deepEqual(panel.byLabel(sharedPermissionLabel).findAllByType('option').map(option => option.props.value), ['admin_only', 'all_members'])
  assert.match(panel.visibleText(), /当前生效写入权限：仅管理员/)
  await panel.change(sharedPermissionLabel, 'all_members')
  assert.match(panel.visibleText(), /当前生效写入权限：仅管理员/)
  assert.doesNotMatch(panel.visibleText(), /当前生效写入权限：全体成员/)
  assert.deepEqual(panel.memoryCalls, [])
})

test('saving shared permissions sends one guarded policy and explicit guidance request and preserves the saved result over stale refresh', async t => {
  const initialBinding = sharedBinding()
  const savedScope = {
    ...initialBinding.scope,
    shared_memory_policy: { writer_member_id: member.member_id, policy_version: 2, mode: 'all_members' },
  }
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: initialBinding,
    onMemoryAction: async () => ({ response: {
      scope: savedScope, scope_digest: 'scope-saved',
      guidance_sync: { status: 'complete', agents: { [firstAgent]: { status: 'saved', refresh: { status: 'refreshed', total: 1, refreshed: 1 } } } },
    } }),
    onMemoryBindingQuery: async () => initialBinding,
  })

  await panel.change(sharedPermissionLabel, 'all_members')
  await panel.click(saveSharedPermissionsLabel)
  assert.equal(panel.memoryCalls.length, 1)
  const [request] = panel.memoryCalls
  assert.ok(request.request_id)
  assert.deepEqual(request, {
    room_id: roomId, session_id: sessionId,
    action: 'configure-shared-memory-admin', request_id: request.request_id,
    member_id: member.member_id, mode: 'all_members',
    expected_scope_digest: 'scope-before', sync_agent_guidance: true,
  })
  assert.equal(panel.byLabel(sharedPermissionLabel).props.value, 'all_members')
  assert.match(panel.visibleText(), /当前生效写入权限：全体成员/)
  assert.match(panel.status(), /配置已保存.*Agent 协作说明同步已完成/)
  assert.match(panel.status(), /已保存 1.*已一致 0.*失败 0/)
  await panel.click(syncSharedGuidanceLabel)
  assert.equal(panel.memoryCalls[1].expected_scope_digest, 'scope-saved')
})

test('partial native guidance sync keeps the successful policy save and reports profile and refresh failures separately', async t => {
  const initialBinding = sharedBinding()
  const savedBinding = sharedBinding({ writer_member_id: member.member_id, policy_version: 2, mode: 'all_members' }, { scope_digest: 'scope-saved' })
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: initialBinding,
    onMemoryAction: async () => ({ binding: savedBinding, response: {
      scope: savedBinding.scope, scope_digest: savedBinding.scope_digest,
      guidance_sync: { status: 'partial', agents: {
        [firstAgent]: { status: 'saved', refresh: { status: 'pending', total: 2, refreshed: 1, failed: 1 } },
        [secondAgent]: { status: 'failed', error_code: 'native_owner_required' },
      } },
    } }),
  })

  await panel.change(sharedPermissionLabel, 'all_members')
  await panel.click(saveSharedPermissionsLabel)
  assert.match(panel.visibleText(), /当前生效写入权限：全体成员/)
  assert.match(panel.status(), /配置已保存.*Agent 协作说明或会话刷新未完成/)
  assert.match(panel.status(), /已保存 1.*失败 1.*会话刷新待完成 1/)
  assert.doesNotMatch(panel.status(), /同步已完成/)
  assert.equal(panel.button(syncSharedGuidanceLabel).props.disabled, false)
})

test('explicit guidance retry uses the current scope guard without changing policy or claiming an administrator acknowledgement', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding({ writer_member_id: member.member_id, policy_version: 3, mode: 'all_members' }),
    onMemoryAction: async () => ({ response: { guidance_sync: { status: 'complete', agents: {
      [firstAgent]: { status: 'unchanged', refresh: { status: 'no_sessions', total: 0, refreshed: 0 } },
    } } } }),
  })

  assert.deepEqual(panel.memoryCalls, [])
  await panel.change(sharedPermissionLabel, 'admin_only')
  await panel.click(syncSharedGuidanceLabel)
  const [request] = panel.memoryCalls
  assert.ok(request.request_id)
  assert.deepEqual(request, {
    room_id: roomId, session_id: sessionId,
    action: 'sync-shared-memory-guidance', request_id: request.request_id,
    expected_scope_digest: 'scope-before',
  })
  assert.match(panel.visibleText(), /当前生效写入权限：全体成员/)
  assert.match(panel.status(), /Agent 协作说明同步已完成.*已保存 0.*已一致 1.*失败 0/)
  assert.doesNotMatch(panel.status(), /配置已保存|管理员已查询确认/)
  assert.doesNotMatch(panel.visibleText(), /只有选定的管理员 Agent|由管理员调用保存工具|公共记忆由管理员 Agent 提交/)
})

test('shared request cards show stored actor identity and administrator review independently of extraction status', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding({ writer_member_id: member.member_id, policy_version: 3, mode: 'all_members' }, {
      shared_requests: [
        { request_id: 'request-pending', status: 'verified', actor: { member_id: member.member_id, profile: 'Original Profile', handle: 'original-handle' }, admin_review: 'pending' },
        { request_id: 'request-reviewed', status: 'extracting', actor: { member_id: 'another-member', profile: 'Reviewer', handle: 'reviewer' }, admin_review: 'reviewed' },
        { request_id: 'request-legacy', status: 'accepted' },
      ],
    }),
  })

  assert.match(panel.visibleText(), /提交成员：@original-handle · Original Profile · member-fixture/)
  assert.match(panel.visibleText(), /提交成员：@reviewer · Reviewer · another-member/)
  assert.equal(panel.visibleText().split('待管理员查询确认').length - 1, 1)
  assert.equal(panel.visibleText().split('管理员已查询确认').length - 1, 1)
  assert.match(panel.visibleText(), /管理员下次普通群聊.*group_shared_memory_status/)
  assert.match(panel.visibleText(), /不会额外唤起管理员.*面板提示不代表管理员已知情/)
  assert.deepEqual(panel.memoryCalls, [])
})

test('shared permission and native guidance controls stay closed for a viewer', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(undefined, { can_manage: false }),
  })

  assert.equal(panel.byLabel(sharedPermissionLabel).props.disabled, true)
  assert.equal(panel.button(saveSharedPermissionsLabel).props.disabled, true)
  assert.equal(panel.button(syncSharedGuidanceLabel).props.disabled, true)
  assert.deepEqual(panel.memoryCalls, [])
})

test('all-members mode stays configured while a removed administrator makes writing unavailable', async t => {
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding({ writer_member_id: 'removed-member', policy_version: 3, mode: 'all_members' }),
  })

  assert.match(panel.visibleText(), /已配置写入模式：全体成员/)
  assert.match(panel.visibleText(), /当前写入状态：暂不可用.*管理员已不在当前群/)
  assert.doesNotMatch(panel.visibleText(), /当前生效写入权限：全体成员|全体成员可按当前群权限调用保存工具|当前已绑定成员可调用/)
  await panel.change('共享记忆管理员 Agent', member.member_id)
  assert.equal(panel.button(saveSharedPermissionsLabel).props.disabled, false)
  assert.deepEqual(panel.memoryCalls, [])
})

test('a disabled public source makes configured all-members writing unavailable without locking owner configuration', async t => {
  const binding = sharedBinding({ writer_member_id: member.member_id, policy_version: 3, mode: 'all_members' })
  binding.scope.shared_memory_source = { asset_id: 'public-source', enabled: false }
  const panel = await openPanel(t, () => wrap(profile()), { memoryBinding: binding })

  assert.match(panel.visibleText(), /已配置写入模式：全体成员/)
  assert.match(panel.visibleText(), /当前写入状态：暂不可用.*公共记忆来源已停用/)
  assert.doesNotMatch(panel.visibleText(), /当前生效写入权限：全体成员|全体成员可按当前群权限调用保存工具|当前已绑定成员可调用/)
  assert.equal(panel.byLabel(sharedPermissionLabel).props.disabled, false)
  assert.equal(panel.button(saveSharedPermissionsLabel).props.disabled, false)
  assert.deepEqual(panel.memoryCalls, [])
})

test('a lost save response reloads committed permissions and leaves native guidance outcome unknown until explicit retry', async t => {
  let committed = false
  const savedBinding = sharedBinding({ writer_member_id: member.member_id, policy_version: 2, mode: 'all_members' }, { scope_digest: 'scope-committed' })
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(),
    onMemoryAction: async params => {
      if (params.action === 'configure-shared-memory-admin') {
        committed = true
        throw new Error('RPC request timed out after 60000ms')
      }
      return { response: { guidance_sync: { status: 'complete', agents: {
        [firstAgent]: { status: 'unchanged', refresh: { status: 'no_sessions' } },
      } } } }
    },
    onMemoryBindingQuery: async binding => committed ? savedBinding : binding,
  })

  await panel.change(sharedPermissionLabel, 'all_members')
  await panel.click(saveSharedPermissionsLabel)
  assert.equal(panel.byLabel(sharedPermissionLabel).props.value, 'all_members')
  assert.match(panel.visibleText(), /已配置写入模式：全体成员/)
  assert.match(panel.status(), /操作结果待确认.*重新读取已确认配置已保存.*Agent 协作说明.*结果未知/)
  assert.doesNotMatch(panel.status(), /操作失败|同步已完成/)
  assert.equal(panel.memoryCalls.length, 1)
  await panel.click(syncSharedGuidanceLabel)
  assert.equal(panel.memoryCalls[1].expected_scope_digest, 'scope-committed')
  assert.match(panel.status(), /Agent 协作说明同步已完成/)
})

test('a lost save response with an unavailable reload preserves the last readable scope and reports an unknown outcome', async t => {
  let responseLost = false
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(),
    onMemoryAction: async () => {
      responseLost = true
      throw new Error('transport connection closed')
    },
    onMemoryBindingQuery: async binding => {
      if (responseLost) throw new Error('network is unavailable')
      return binding
    },
  })

  await panel.change(sharedPermissionLabel, 'all_members')
  await panel.click(saveSharedPermissionsLabel)
  assert.match(panel.visibleText(), /已配置写入模式：仅管理员/)
  assert.match(panel.status(), /操作结果待确认.*无法重新读取当前配置.*上次读取.*Agent 协作说明.*结果未知/)
  assert.doesNotMatch(panel.status(), /配置已保存|操作失败|同步已完成/)
  assert.equal(panel.memoryCalls.length, 1)
})

test('a timeout cannot confirm the requested policy save when reloaded administrator differs', async t => {
  let responseLost = false
  const observedBinding = sharedBinding({ writer_member_id: 'another-administrator', policy_version: 3, mode: 'all_members' }, { scope_digest: 'scope-observed' })
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(),
    onMemoryAction: async () => {
      responseLost = true
      throw Object.assign(new Error('RPC request timeout'), { code: 'ETIMEDOUT' })
    },
    onMemoryBindingQuery: async binding => responseLost ? observedBinding : binding,
  })

  await panel.change(sharedPermissionLabel, 'all_members')
  await panel.click(saveSharedPermissionsLabel)
  assert.match(panel.visibleText(), /已配置写入模式：全体成员/)
  assert.match(panel.status(), /操作结果待确认.*重新读取的配置与本次请求不一致/)
  assert.doesNotMatch(panel.status(), /配置已保存|操作失败/)
})

test('a typed backend rejection stays a failed configuration instead of implying an uncertain commit', async t => {
  let queriesAfterRejection = 0
  let rejected = false
  const panel = await openPanel(t, () => wrap(profile()), {
    memoryBinding: sharedBinding(),
    onMemoryAction: async () => {
      rejected = true
      throw Object.assign(new Error('Plugin command error: scope digest changed'), { code: 'scope_conflict' })
    },
    onMemoryBindingQuery: async binding => {
      if (rejected) queriesAfterRejection += 1
      return binding
    },
  })

  await panel.change(sharedPermissionLabel, 'all_members')
  await panel.click(saveSharedPermissionsLabel)
  assert.match(panel.status(), /共享记忆操作失败.*scope digest changed/)
  assert.doesNotMatch(panel.status(), /操作结果待确认|配置已保存/)
  assert.equal(queriesAfterRejection, 0)
})

test('opening reads the selected Agent fresh each time', async t => {
  let reads = 0
  const panel = await openPanel(t, () => wrap(profile({ ...initialAgent, name: `Tencent name ${++reads}` })))
  assert.match(panel.optionText(firstLink), /Old catalog name/)
  await panel.click(openLabel)
  assert.equal(panel.byLabel(nameLabel).props.value, 'Tencent name 1')
  assert.equal(panel.byLabel(descriptionLabel).props.value, initialAgent.description)
  assert.equal(panel.byLabel(promptLabel).props.value, initialAgent.prompt)
  await panel.click('关闭编辑')
  await panel.click(openLabel)
  assert.equal(panel.byLabel(nameLabel).props.value, 'Tencent name 2')
  assert.deepEqual(panel.agentCalls, [{ ...target, action: 'get' }, { ...target, action: 'get' }])
})

test('manually inserted shared guidance is generic and repeated clicks preserve one copy', async t => {
  const panel = await openPanel(t, () => wrap(profile()))
  await panel.click(openLabel)
  await panel.click('插入公共记忆维护说明')
  const inserted = panel.byLabel(promptLabel).props.value
  assert.ok(inserted.startsWith(`${initialAgent.prompt}\n\n`))
  assert.match(inserted, /本轮插件.*当前身份.*写入权限/)
  assert.match(inserted, /tool_search.*group_shared_memory_status/)
  assert.doesNotMatch(inserted, new RegExp(`${roomId}|${taskId}|${member.member_id}`))
  await panel.click('插入公共记忆维护说明')
  assert.equal(panel.byLabel(promptLabel).props.value, inserted)
  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get'])
})

test('existing managed shared guidance does not receive another manually inserted block', async t => {
  const managedPrompt = `${initialAgent.prompt}\n<!-- hermes-shared-memory-guidance:v1 -->\nExisting native guidance\n<!-- /hermes-shared-memory-guidance -->`
  const panel = await openPanel(t, () => wrap(profile({ ...initialAgent, prompt: managedPrompt })))
  await panel.click(openLabel)
  await panel.click('插入公共记忆维护说明')
  assert.equal(panel.byLabel(promptLabel).props.value, managedPrompt)
})

test('existing Agent source selector offers all modes and saves local-first combined guidance', async t => {
  let savedPrompt = ''
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile())
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, prompt: savedPrompt }, {
      profile_digest: 'digest-with-local-skills',
      refresh: { status: 'refreshed', refreshed: 1, total: 1 },
    }))
  })

  await panel.click(openLabel)
  const selector = panel.byLabel(existingSkillPolicyLabel)
  assert.equal(selector.props.value, 'local')
  assert.deepEqual(selector.findAllByType('option').map(option => [option.props.value, option.children.join('')]), [
    ['local', '本地技能池'],
    ['both', '本地 + Memory Hub'],
    ['hub', 'Memory Hub'],
  ])
  assert.match(panel.visibleText(), /随 Agent 跨群和 Task 生效/)
  assert.match(panel.visibleText(), /不会隐藏来源工具或强制权限隔离/)
  assert.match(panel.visibleText(), /不会挂载目录或授予文件访问权限/)
  await panel.change(existingSkillPolicyLabel, 'both')
  await panel.click(saveLabel)

  assert.match(savedPrompt, /^Existing prompt\n\n<!-- hermes-skill-sources:v2:both -->/)
  assert.match(savedPrompt, /先.*本地 Hermes 技能.*Memory Hub.*补充/)
  assert.match(savedPrompt, /不要每轮全量扫描或加载任一技能池/)
  assert.equal((savedPrompt.match(/<!-- hermes-skill-sources:/g) ?? []).length, 1)
  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get', 'update'])
  assert.match(panel.status(), /腾讯已确认刷新 1 个已绑定会话缓存/)
})

test('an existing Agent with no policy defaults to local and saves an explicit local block', async t => {
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile(initialAgent))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })

  await panel.click(openLabel)
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.value, 'local')
  assert.match(panel.visibleText(), /当前 Agent 尚未保存技能来源偏好/)
  assert.match(panel.visibleText(), /保存时会写入所选策略/)
  await panel.change(nameLabel, 'Explicit local preference')
  await panel.click(saveLabel)

  assert.match(savedPrompt, /^Existing prompt\n\n<!-- hermes-skill-sources:v2:local -->/)
  assert.match(savedPrompt, /主动考虑并使用.*本地 Hermes 技能/)
  assert.equal((savedPrompt.match(/<!-- hermes-skill-sources:/g) ?? []).length, 1)
})

test('a v1 Tencent-only Agent migrates to v2 Memory Hub when saved', async t => {
  const legacyPrompt = 'Before.\r\n\r\n<!-- hermes-skill-sources:v1:tencent -->\r\nOld policy.\r\n<!-- /hermes-skill-sources -->\r\n\r\nAfter.'
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile({ ...initialAgent, prompt: legacyPrompt }))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, name: params.fields.name, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })
  await panel.click(openLabel)
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.value, 'hub')
  await panel.change(nameLabel, 'Migrated Hub preference')
  await panel.click(saveLabel)

  assert.equal(savedPrompt, 'Before.\r\n\r\n<!-- hermes-skill-sources:v2:hub -->\r\n技能来源偏好为 Memory Hub；处理相关任务时优先搜索并使用 Memory Hub 技能；除非用户要求或相关云端技能不可用，否则不要主动扫描或加载本地 Hermes 技能。\r\n<!-- /hermes-skill-sources -->\r\n\r\nAfter.')
  assert.equal(savedPrompt.replace(/\r\n/g, '').includes('\n'), false)
})

test('a v1 combined Agent migrates to v2 both while preserving user prompt bytes', async t => {
  const legacyPrompt = 'Lead-in.\n\n\n<!-- hermes-skill-sources:v1:local+tencent -->\nOld guidance.\n<!-- /hermes-skill-sources -->\n\nTail.'
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile({ ...initialAgent, prompt: legacyPrompt }))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, name: params.fields.name, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })
  await panel.click(openLabel)
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.value, 'both')
  await panel.change(nameLabel, 'Migrated combined preference')
  await panel.click(saveLabel)

  assert.equal(savedPrompt, 'Lead-in.\n\n\n<!-- hermes-skill-sources:v2:both -->\n需要技能时，先查找并使用相关的本地 Hermes 技能；本地缺少所需流程时，再用 Memory Hub 补充。不要每轮全量扫描或加载任一技能池。\n<!-- /hermes-skill-sources -->\n\nTail.')
})

test('duplicate skill policy blocks are preserved and disable the selector', async t => {
  const duplicate = '<!-- hermes-skill-sources:v1:tencent -->\nPolicy one.\n<!-- /hermes-skill-sources -->\n\n<!-- hermes-skill-sources:v1:local+tencent -->\nPolicy two.\n<!-- /hermes-skill-sources -->'
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile({ ...initialAgent, prompt: duplicate }))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, name: params.fields.name, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })
  await panel.click(openLabel)
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.disabled, true)
  await panel.change(nameLabel, 'Name with preserved duplicate policy')
  await panel.click(saveLabel)

  assert.equal(savedPrompt, duplicate)
  assert.equal((savedPrompt.match(/<!-- hermes-skill-sources:/g) ?? []).length, 2)
})

test('removing a damaged marker enables the selector and saves the selected v2 mode', async t => {
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile({ ...initialAgent, prompt: 'User text\n<!-- hermes-skill-sources:v9:broken' }))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })
  await panel.click(openLabel)
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.disabled, true)
  await panel.change(promptLabel, 'Repaired user text')
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.disabled, false)
  await panel.change(existingSkillPolicyLabel, 'both')
  await panel.click(saveLabel)

  assert.match(savedPrompt, /^Repaired user text\n\n<!-- hermes-skill-sources:v2:both -->/)
  assert.equal((savedPrompt.match(/<!-- hermes-skill-sources:/g) ?? []).length, 1)
})

test('a CRLF policy replacement preserves all surrounding prompt bytes', async t => {
  const managedPrompt = 'Lead-in.\r\n\r\n\r\n<!-- hermes-skill-sources:v1:local+tencent -->\r\nOld policy.\r\n<!-- /hermes-skill-sources -->\r\n\r\nTail.'
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile({ ...initialAgent, prompt: managedPrompt }))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })
  await panel.click(openLabel)
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.value, 'both')
  await panel.change(existingSkillPolicyLabel, 'local')
  await panel.click(saveLabel)

  assert.equal(savedPrompt, 'Lead-in.\r\n\r\n\r\n<!-- hermes-skill-sources:v2:local -->\r\n技能来源偏好为本地技能池；处理相关任务时，主动考虑并使用当前 Profile 配置的本地 Hermes 技能；不要主动检索 Memory Hub 技能。不要每轮全量扫描或加载技能池。\r\n<!-- /hermes-skill-sources -->\r\n\r\nTail.')
  assert.equal(savedPrompt.replace(/\r\n/g, '').includes('\n'), false)
})

test('editing prompt text keeps a middle skill policy between its original surrounding sections', async t => {
  const managedPrompt = 'Lead-in.\n<!-- hermes-skill-sources:v2:both -->\nOld policy.\n<!-- /hermes-skill-sources -->\nTail.'
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile({ ...initialAgent, prompt: managedPrompt }))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })
  await panel.click(openLabel)
  assert.equal(panel.byLabel(promptLabel).props.value, 'Lead-in.\n\nTail.')
  await panel.change(promptLabel, 'Lead-in.\n\nEdited tail.')
  await panel.change(existingSkillPolicyLabel, 'hub')
  await panel.click(saveLabel)

  assert.equal(savedPrompt, 'Lead-in.\n\n<!-- hermes-skill-sources:v2:hub -->\n技能来源偏好为 Memory Hub；处理相关任务时优先搜索并使用 Memory Hub 技能；除非用户要求或相关云端技能不可用，否则不要主动扫描或加载本地 Hermes 技能。\n<!-- /hermes-skill-sources -->\n\nEdited tail.')
})

test('editing a CRLF prompt keeps a middle skill policy in place and preserves CRLF', async t => {
  const managedPrompt = 'Lead-in.\r\n<!-- hermes-skill-sources:v2:both -->\r\nOld policy.\r\n<!-- /hermes-skill-sources -->\r\nTail.'
  let savedPrompt
  const panel = await openPanel(t, async params => {
    if (params.action === 'get') return wrap(profile({ ...initialAgent, prompt: managedPrompt }))
    savedPrompt = params.fields.prompt
    return wrap(profile({ ...initialAgent, prompt: savedPrompt }, { refresh: { status: 'no_sessions', total: 0, refreshed: 0 } }))
  })
  await panel.click(openLabel)
  await panel.change(promptLabel, 'Edited lead-in.\r\n\r\nTail.')
  await panel.change(existingSkillPolicyLabel, 'hub')
  await panel.click(saveLabel)

  assert.equal(savedPrompt, 'Edited lead-in.\r\n\r\n<!-- hermes-skill-sources:v2:hub -->\r\n技能来源偏好为 Memory Hub；处理相关任务时优先搜索并使用 Memory Hub 技能；除非用户要求或相关云端技能不可用，否则不要主动扫描或加载本地 Hermes 技能。\r\n<!-- /hermes-skill-sources -->\r\n\r\nTail.')
  assert.equal(savedPrompt.replace(/\r\n/g, '').includes('\n'), false)
})

test('malformed or unsupported skill policy markers remain visible and cannot be edited', async t => {
  const damagedPrompt = 'Keep user text.\n<!-- hermes-skill-sources:v3:hub -->\nunfinished user text'
  const panel = await openPanel(t, () => wrap(profile({ ...initialAgent, prompt: damagedPrompt })))
  await panel.click(openLabel)

  assert.equal(panel.byLabel(promptLabel).props.value, damagedPrompt)
  assert.equal(panel.byLabel(existingSkillPolicyLabel).props.disabled, true)
  assert.match(panel.visibleText(), /标记不完整或版本未知.*请先手动修复/)
  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get'])
})

test('new Agents default to local skills and persist one explicit v2 policy', async t => {
  const panel = await openPanel(t, () => wrap(profile()))
  await panel.click('新建 Agent')
  await panel.change(`${member.profile} 的 Agent 名称`, 'Local default role')
  assert.equal(panel.byLabel(newSkillPolicyLabel).props.value, 'local')
  assert.deepEqual(panel.byLabel(newSkillPolicyLabel).findAllByType('option').map(option => [option.props.value, option.children.join('')]), [
    ['local', '本地技能池'],
    ['both', '本地 + Memory Hub'],
    ['hub', 'Memory Hub'],
  ])
  await panel.click('创建并绑定 Agent')

  assert.equal(panel.setupCalls.length, 1)
  assert.match(panel.setupCalls[0].prompt, /^<!-- hermes-skill-sources:v2:local -->\n/)
  assert.match(panel.setupCalls[0].prompt, /主动考虑并使用.*本地 Hermes 技能/)
  assert.equal((panel.setupCalls[0].prompt.match(/<!-- hermes-skill-sources:/g) ?? []).length, 1)
})

test('new Agents can select Memory Hub and migrate pasted v1 guidance', async t => {
  const panel = await openPanel(t, () => wrap(profile()))
  await panel.click('新建 Agent')
  await panel.change(`${member.profile} 的 Agent 名称`, 'Hub selected role')
  await panel.change(`${member.profile} 的 Agent 提示词`, 'Keep this new role prompt.\n\n<!-- hermes-skill-sources:v1:local+tencent -->\nOld guidance.\n<!-- /hermes-skill-sources -->')
  assert.equal(panel.byLabel(newSkillPolicyLabel).props.value, 'both')
  await panel.change(newSkillPolicyLabel, 'hub')
  await panel.click('创建并绑定 Agent')

  assert.match(panel.setupCalls[0].prompt, /^Keep this new role prompt\.\n\n<!-- hermes-skill-sources:v2:hub -->/)
  assert.match(panel.setupCalls[0].prompt, /优先搜索并使用 Memory Hub 技能/)
  assert.equal((panel.setupCalls[0].prompt.match(/<!-- hermes-skill-sources:/g) ?? []).length, 1)
})

test('new Agents cannot be created with a malformed or unsupported policy marker', async t => {
  const panel = await openPanel(t, () => wrap(profile()))
  await panel.click('新建 Agent')
  await panel.change(`${member.profile} 的 Agent 名称`, 'Damaged policy role')
  await panel.change(`${member.profile} 的 Agent 提示词`, '<!-- hermes-skill-sources:v8:unknown')
  assert.equal(panel.byLabel(newSkillPolicyLabel).props.disabled, true)
  assert.equal(panel.button('创建并绑定 Agent').props.disabled, true)
  assert.match(panel.visibleText(), /请手动修复后再选择策略/)
  assert.deepEqual(panel.setupCalls, [])
})

test('new Agents normalize a valid pasted policy to the selected v2 policy', async t => {
  const panel = await openPanel(t, () => wrap(profile()))
  await panel.click('新建 Agent')
  await panel.change(`${member.profile} 的 Agent 名称`, 'Pasted policy role')
  await panel.change(`${member.profile} 的 Agent 提示词`, 'User prompt\n\n<!-- hermes-skill-sources:v1:local+tencent -->\nOld guidance.\n<!-- /hermes-skill-sources -->')
  assert.equal(panel.byLabel(newSkillPolicyLabel).props.value, 'both')
  await panel.change(newSkillPolicyLabel, 'local')
  await panel.click('创建并绑定 Agent')

  assert.match(panel.setupCalls[0].prompt, /^User prompt\n\n<!-- hermes-skill-sources:v2:local -->/)
  assert.equal((panel.setupCalls[0].prompt.match(/<!-- hermes-skill-sources:/g) ?? []).length, 1)
})

test('new Agent prompt preserves surrounding CRLF when changing the source selection', async t => {
  const panel = await openPanel(t, () => wrap(profile()))
  await panel.click('新建 Agent')
  await panel.change(`${member.profile} 的 Agent 名称`, 'CRLF source role')
  await panel.change(`${member.profile} 的 Agent 提示词`, 'Before.\r\n\r\n<!-- hermes-skill-sources:v1:tencent -->\r\nOld.\r\n<!-- /hermes-skill-sources -->\r\n\r\nAfter.')
  await panel.change(newSkillPolicyLabel, 'local')
  await panel.click('创建并绑定 Agent')

  assert.equal(panel.setupCalls[0].prompt, 'Before.\r\n\r\n<!-- hermes-skill-sources:v2:local -->\r\n技能来源偏好为本地技能池；处理相关任务时，主动考虑并使用当前 Profile 配置的本地 Hermes 技能；不要主动检索 Memory Hub 技能。不要每轮全量扫描或加载技能池。\r\n<!-- /hermes-skill-sources -->\r\n\r\nAfter.')
  assert.equal(panel.setupCalls[0].prompt.replace(/\r\n/g, '').includes('\n'), false)
})

test('saving clears optional fields and preserves the selected role while refresh can be retried', async t => {
  const updatedAgent = { ...initialAgent, name: 'Updated name', description: '', prompt: '' }
  const panel = await openPanel(t, ({ action }) => {
    if (action === 'get') return wrap(profile())
    const refresh = action === 'update'
      ? { status: 'pending', refreshed: 1, total: 2 }
      : { status: 'refreshed', refreshed: 2, total: 2 }
    return wrap(profile(updatedAgent, { profile_digest: 'digest-saved', refresh }))
  })
  await panel.click(openLabel)
  await panel.change(nameLabel, '   ')
  assert.equal(panel.button(saveLabel).props.disabled, true)
  await panel.change(nameLabel, updatedAgent.name)
  await panel.change(descriptionLabel, '')
  await panel.change(promptLabel, '')
  await panel.click(saveLabel)

  const [, update] = panel.agentCalls
  assert.ok(update.request_id)
  assert.deepEqual(update, {
    ...target,
    action: 'update',
    request_id: update.request_id,
    expected_digest: 'digest-opened',
    fields: {
      name: 'Updated name', description: '',
      prompt: '<!-- hermes-skill-sources:v2:local -->\n技能来源偏好为本地技能池；处理相关任务时，主动考虑并使用当前 Profile 配置的本地 Hermes 技能；不要主动检索 Memory Hub 技能。不要每轮全量扫描或加载技能池。\n<!-- /hermes-skill-sources -->',
    },
  })
  assert.equal(panel.byLabel(roleLabel).props.value, firstLink)
  assert.match(panel.optionText(firstLink), /Updated name/)
  assert.match(panel.optionText(secondLink), /Reviewer in catalog/)
  assert.equal(panel.byLabel(descriptionLabel).props.value, '')
  assert.equal(panel.byLabel(promptLabel).props.value, '')
  assert.match(panel.status(), /资料已保存.*1\/2.*尚待同步/)

  await panel.click(retryRefreshLabel)
  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get', 'update', 'refresh'])
  assert.deepEqual(panel.agentCalls[2], { ...target, action: 'refresh' })
  assert.match(panel.status(), /腾讯已确认刷新 2 个已绑定会话缓存/)
  assert.equal(panel.buttons(retryRefreshLabel).length, 0)
  assert.equal(panel.byLabel(roleLabel).props.value, firstLink)
})

test('an unsaved follow-up draft disables refresh retry until the fields are restored', async t => {
  const savedAgent = { ...initialAgent, name: 'Saved name' }
  const panel = await openPanel(t, ({ action }) => action === 'get'
    ? wrap(profile())
    : wrap(profile(savedAgent, { profile_digest: 'digest-saved', refresh: { status: 'pending', refreshed: 0, total: 1 } })))
  await panel.click(openLabel)
  await panel.change(nameLabel, savedAgent.name)
  await panel.click(saveLabel)
  assert.equal(panel.button(retryRefreshLabel).props.disabled, false)

  for (const [label, savedValue] of [
    [nameLabel, savedAgent.name],
    [descriptionLabel, savedAgent.description],
    [promptLabel, savedAgent.prompt],
  ]) {
    await panel.change(label, 'Unsaved follow-up draft')
    assert.equal(panel.button(retryRefreshLabel).props.disabled, true, `${label} has an unsaved edit`)
    assert.match(panel.visibleText(), /先[^\n]*(保存[^\n]*(关闭|取消)|关闭[^\n]*保存|取消[^\n]*保存)/)
    await panel.change(label, savedValue)
    assert.equal(panel.button(retryRefreshLabel).props.disabled, false, `${label} matches the saved profile`)
  }
  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get', 'update'])
})

test('reopening an Agent can refresh its sessions without another profile save', async t => {
  const panel = await openPanel(t, ({ action }) => wrap(profile(initialAgent, action === 'get'
    ? {} : { refresh: { status: 'pending', refreshed: 0, total: 1 } })))
  await panel.click(openLabel)
  await panel.click('刷新会话缓存')
  assert.match(panel.status(), /尚待同步/)
  await panel.click('关闭编辑')
  await panel.click(openLabel)
  await panel.click('刷新会话缓存')
  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get', 'refresh', 'get', 'refresh'])
})

test('a pending save retry disables refresh retry even when the fields match the loaded profile', async t => {
  const savedAgent = { ...initialAgent, name: 'Saved name' }
  let saves = 0
  const panel = await openPanel(t, ({ action }) => {
    if (action === 'get') return wrap(profile())
    if (++saves === 2) throw new Error('Save reply unavailable')
    return wrap(profile(savedAgent, { profile_digest: 'digest-saved', refresh: { status: 'pending', refreshed: 0, total: 1 } }))
  })
  await panel.click(openLabel)
  await panel.change(nameLabel, savedAgent.name)
  await panel.click(saveLabel)
  await panel.click(saveLabel)

  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get', 'update', 'update'])
  assert.deepEqual(panel.agentCalls[2].fields, panel.agentCalls[1].fields)
  assert.equal(panel.button('重试保存').props.disabled, false)
  assert.equal(panel.button(retryRefreshLabel).props.disabled, true)
  assert.match(panel.status(), /Save reply unavailable.*重试保存/)
})

test('another owner’s profile is visible with all edit controls disabled', async t => {
  const panel = await openPanel(t, () => wrap(profile(initialAgent, { editable: false })))
  await panel.click(openLabel)
  assert.equal(panel.byLabel(nameLabel).props.value, initialAgent.name)
  for (const label of [nameLabel, descriptionLabel, promptLabel]) {
    assert.equal(panel.byLabel(label).props.disabled, true)
  }
  assert.equal(panel.button(saveLabel).props.disabled, true)
  assert.equal(panel.button('插入公共记忆维护说明').props.disabled, true)
  assert.match(panel.status(), /当前以只读方式显示/)
  assert.deepEqual(panel.agentCalls, [{ ...target, action: 'get' }])
})

test('a failed save retains the update identity and draft for an explicit retry', async t => {
  let updates = 0
  const updatedAgent = { ...initialAgent, name: 'Retried name' }
  const panel = await openPanel(t, ({ action }) => {
    if (action === 'get') return wrap(profile())
    if (++updates === 1) throw new Error('Save reply unavailable')
    return wrap(profile(updatedAgent, {
      profile_digest: 'digest-saved',
      refresh: { status: 'no_sessions', refreshed: 0, total: 0 },
    }))
  })
  await panel.click(openLabel)
  await panel.change(nameLabel, updatedAgent.name)
  await panel.click(saveLabel)
  assert.match(panel.status(), /Save reply unavailable.*重试保存/)
  assert.equal(panel.byLabel(nameLabel).props.value, updatedAgent.name)
  assert.equal(panel.byLabel(nameLabel).props.disabled, true)
  await panel.click('重试保存')
  assert.deepEqual(panel.agentCalls.map(call => call.action), ['get', 'update', 'update'])
  assert.ok(panel.agentCalls[1].request_id)
  assert.deepEqual(panel.agentCalls[2], panel.agentCalls[1])
  assert.match(panel.status(), /资料已保存.*未发现已绑定会话/)
})

test('a role change discards a pending read from the old role', async t => {
  const late = deferred()
  const reviewer = { ...initialAgent, agent_id: secondAgent, name: 'Fresh reviewer' }
  const panel = await openPanel(t, params => params.task_link_id === firstLink ? late.promise : wrap(profile(reviewer)))
  await panel.click(openLabel)
  assert.match(panel.status(), /正在读取腾讯 Agent/)
  await panel.change(roleLabel, secondLink)
  await panel.click(openLabel)
  assert.equal(panel.byLabel(nameLabel).props.value, reviewer.name)
  await act(async () => { late.resolve(wrap(profile())) })
  assert.equal(panel.byLabel(roleLabel).props.value, secondLink)
  assert.equal(panel.byLabel(nameLabel).props.value, reviewer.name)
  assert.deepEqual(panel.agentCalls, [
    { ...target, action: 'get' },
    { ...target, action: 'get', task_link_id: secondLink },
  ])
})

test('a role change discards a pending save result before it can update the catalog', async t => {
  const late = deferred()
  const panel = await openPanel(t, ({ action }) => action === 'get' ? wrap(profile()) : late.promise)
  await panel.click(openLabel)
  await panel.change(nameLabel, 'Late save')
  await panel.click(saveLabel)
  assert.match(panel.status(), /正在保存腾讯 Agent/)
  await panel.change(roleLabel, secondLink)
  await act(async () => {
    late.resolve(wrap(profile({ ...initialAgent, name: 'Late save' }, { refresh: { status: 'no_sessions' } })))
  })
  assert.equal(panel.byLabel(roleLabel).props.value, secondLink)
  assert.match(panel.optionText(firstLink), /Old catalog name/)
  assert.equal(panel.buttons(openLabel).length, 1)
})

test('unmounting the panel invalidates a pending editor result', async t => {
  const late = deferred()
  const panel = await openPanel(t, () => late.promise)
  await panel.click(openLabel)
  assert.equal(panel.agentCalls.length, 1)
  await panel.unmount()
  let applied = false
  await act(async () => {
    late.resolve({
      get agent() {
        applied = true
        return initialAgent
      },
      profile_digest: 'digest-opened',
      editable: true,
    })
  })
  assert.equal(applied, false)
})
