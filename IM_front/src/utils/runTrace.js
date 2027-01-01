// 把一次任务的运行事件整理成轨迹。每一项都有开始和结束时间，供时间线和事件列表使用。
export const traceKinds = ['model', 'tool', 'wait', 'other']

const texts = {
  'agent.think': ['思考', p => p.think || p.content],
  'agent.tool.reasoning': ['工具决策', p => p.reasoning || p.reason],
  'agent.final': ['回复', p => p.final || p.finish_reason],
  'planner.plan.generated': ['生成计划', p => planText(p.steps)],
  'planner.replan.reasoning': ['检查计划', p => [p.reason, planText(p.steps)].filter(Boolean).join('\n\n')],
  'planner.final': ['汇总结果', p => p.final],
}
const points = {
  'plan.step.started': '开始步骤', 'plan.step.failed': '步骤失败', 'plan.replan.rejected': '计划调整未通过校验',
  'agent.execution.failed': '执行失败', 'agent.execution.cancelled': '执行已取消', 'workflow.failed': '任务未完成',
}
const EXECUTION_END = /^agent\.execution\.(finished|failed|cancelled)$/
const RUN_END = /^workflow\.(finished|failed)$/
const BRIEF_ARGUMENTS = ['command', 'pattern', 'query', 'path', 'file_path', 'url', 'task', 'name', 'text']
const DELEGATE = 'delegate_agent'
const SHORTEST = 0.1 // 时间线至少这么长，单位秒

const json = value => typeof value === 'string' ? value : JSON.stringify(value, null, 2)
const firstLine = text => String(text || '').trim().split('\n')[0]
const planText = steps => (steps || []).map((step, index) => `${index + 1}. ${step.title || step.instruction || step.step_id}`).join('\n')
const executionKey = event => `${event.agent_id}:${event.execution_id || ''}`

function argumentBrief(args) {
  const key = BRIEF_ARGUMENTS.find(name => typeof args[name] === 'string' && args[name])
  if (key) return firstLine(args[key])
  return Object.keys(args).length ? JSON.stringify(args) : ''
}

class TraceBuilder {
  constructor(leadId) {
    this.leadId = leadId
    this.items = new Map()
    this.agents = new Map()
    this.modelCalls = new Map() // 每段执行最近一次模型调用，思考和回复都归到它名下
    this.compactions = new Map()
    this.executions = new Map()
    this.origin = this.last = null
    this.closed = false
  }

  add(event) {
    const p = event.payload || {}
    this.origin = Math.min(this.origin ?? event.created_at, event.created_at)
    this.last = Math.max(this.last ?? event.created_at, event.created_at)
    if (event.agent_id) this.agent(event, p)
    if (event.name.startsWith('llm.')) this.model(event, p)
    else if (texts[event.name]) this.text(event, p)
    else if (event.name.startsWith('tool.')) this.tool(event, p)
    else if (event.name.startsWith('human.confirmation.')) this.confirmation(event, p)
    else if (event.name.startsWith('context.compaction.')) this.compaction(event, p)
    else if (event.name.startsWith('artifacts.')) this.artifact(event, p)
    else if (event.name === 'user.message.delivered') this.message(event, p)
    else this.state(event, p)
  }

  agent(event, p) {
    const saved = this.agents.get(event.agent_id)
    const name = p.agent_name || saved?.name || ''
    this.agents.set(event.agent_id, { id: event.agent_id, name, parentId: p.parent_agent_id || saved?.parentId || '' })
  }

  put(id, event, item) {
    const saved = { id, agentId: event.agent_id || this.leadId, execution: executionKey(event), title: '', brief: '',
      start: event.created_at, end: null, point: false, failed: false, parts: [], ...item }
    this.items.set(id, saved)
    return saved
  }

  point(event, item) { return this.put(event.event_id, event, { kind: 'other', end: event.created_at, point: true, ...item }) }

  model(event, p) {
    const id = `call-${p.call_id}`
    let item = this.items.get(id)
    if (!item && (event.name === 'llm.started' || event.name === 'llm.delta')) {
      item = this.put(id, event, { kind: 'model', title: '模型调用', model: p.model || '' })
      this.modelCalls.set(item.execution, item)
    }
    if (!item) return
    if (event.name === 'llm.delta') this.stream(item, p)
    if (event.name === 'llm.completed') { item.end = event.created_at; item.streaming = null }
    if (event.name === 'llm.call.updated') this.callStatus(item, event, p)
  }

  /** 重试会从头输出，丢弃上一次的内容。 */
  stream(item, p) {
    const text = item.streaming?.attempt === p.attempt ? item.streaming.text : ''
    item.streaming = { attempt: p.attempt, text: text + (p.delta || '') }
  }

  callStatus(item, event, p) {
    if (p.status === 'retrying') item.brief = `第 ${p.attempt} 次调用没有成功，正在重试`
    if (p.status === 'failed') Object.assign(item, { failed: true, brief: p.reason || '模型调用失败', parts: [{ text: p.reason || '模型调用失败' }] })
    if (p.terminal && item.end == null) { item.end = event.created_at; item.streaming = null }
  }

  text(event, p) {
    const [title, read] = texts[event.name]
    const text = read(p) || ''
    const call = this.modelCalls.get(executionKey(event))
    const item = call || this.point(event, { kind: 'model' })
    item.title = title
    if (text) { item.brief = firstLine(text); item.parts.push({ label: title, text }) }
  }

  tool(event, p) {
    const id = `tool-${p.call_id || event.event_id}`
    const args = p.arguments && typeof p.arguments === 'object' ? p.arguments : {}
    const item = this.items.get(id) || this.put(id, event, { kind: 'tool', tool: p.tool_name,
      title: p.tool_name === DELEGATE ? '请智能体参与' : p.tool_name || '工具', brief: argumentBrief(args),
      parts: Object.keys(args).length ? [{ label: '参数', text: json(args), code: true }] : [] })
    if (event.name === 'tool.called') return
    if (event.name === 'tool.permitted') {
      item.parts.push({ label: '审批', text: `按本会话权限自动允许${(p.permissions || []).map(entry => entry.label).join('、')}` })
      return
    }
    if (event.name === 'tool.retrying') { item.brief = firstLine(p.reason) || item.brief; return }
    item.end = event.created_at
    item.held = false
    item.failed = event.name === 'tool.failed'
    const respond = p.respond ?? p.reason
    if (respond != null) item.parts.push({ label: '结果', text: json(respond), code: true })
  }

  /** 工具在审批之前就发出了开始事件，等待的时间单独成为一项，工具从处理之后算起。 */
  confirmation(event, p) {
    const id = `confirmation-${p.confirmation_id}`
    let item = this.items.get(id)
    if (!item) {
      const tool = [...this.items.values()].findLast(value => value.kind === 'tool' && value.end == null && !value.held
        && value.agentId === event.agent_id && value.tool === p.tool_name)
      if (tool) tool.held = true
      item = this.put(id, event, { kind: 'wait', title: p.kind === 'question' ? '提问' : '审批', waitingTool: tool })
      item.reason = p.review_reason || p.reason || firstLine(p.questions?.[0]?.question)
    }
    const pending = p.status === 'pending'
    const result = pending ? '等待处理' : p.kind === 'question' ? '已处理' : p.approved ? '已允许' : '已拒绝'
    item.brief = [p.kind === 'question' ? '' : p.tool_name, result].filter(Boolean).join(' · ')
    item.parts = [item.reason && { text: item.reason }, ...(item.waitingTool?.parts.filter(part => part.label === '参数') || [])].filter(Boolean)
    if (pending) return
    item.end = event.created_at
    if (item.waitingTool?.held) Object.assign(item.waitingTool, { held: false, start: event.created_at })
  }

  compaction(event, p) {
    const key = executionKey(event)
    if (event.name.endsWith('.started')) {
      this.compactions.set(key, this.put(event.event_id, event, { kind: 'other', title: '正在压缩上下文' }))
      return
    }
    const item = this.compactions.get(key) || this.point(event, {})
    const failed = event.name.endsWith('.failed')
    const text = p.error || p.reason || ''
    Object.assign(item, { title: failed ? '上下文压缩未完成' : '已压缩上下文', failed, end: event.created_at,
      brief: firstLine(text), parts: text ? [{ text }] : [] })
    this.compactions.delete(key)
  }

  artifact(event, p) {
    this.point(event, { title: '产物', brief: p.artifact?.title || p.artifact?.file_path || p.artifact_type || '' })
  }

  /** 任务进行中用户发来的消息，时间是智能体读到的时间。 */
  message(event, p) {
    this.point(event, { title: '收到用户消息', brief: firstLine(p.text), parts: p.text ? [{ text: p.text }] : [] })
  }

  state(event, p) {
    if (event.name === 'agent.execution.started') this.executionStarted(event)
    if (points[event.name]) {
      const text = p.error || p.reason || p.status_reason || p.step?.instruction || ''
      this.point(event, { title: points[event.name], failed: !p.cancelled && /\.(failed|rejected)$/.test(event.name),
        brief: p.step?.title || p.step_title || firstLine(text), parts: text ? [{ text }] : [] })
    }
    if (EXECUTION_END.test(event.name)) this.close(event.created_at, item => item.execution === executionKey(event))
    if (RUN_END.test(event.name)) { this.closed = true; this.close(event.created_at, () => true) }
  }

  executionStarted(event) {
    const count = (this.executions.get(event.agent_id) || 0) + 1
    this.executions.set(event.agent_id, count)
    if (count > 1) this.point(event, { title: `第 ${count} 次执行` })
  }

  /** 执行中断时没有对应的结束事件，由执行或任务的结束来关闭。 */
  close(time, match) {
    for (const item of this.items.values()) {
      if (item.end != null || !match(item)) continue
      Object.assign(item, { end: time, streaming: null, brief: item.brief || '没有完成' })
    }
  }

  build() {
    const items = [...this.items.values()].filter(item => !item.held).map(item => this.finish(item)).sort((a, b) => a.start - b.start)
    const used = new Set(items.map(item => item.agentId))
    return { origin: this.origin ?? 0, end: (this.last ?? 0) - (this.origin ?? 0), closed: this.closed, items,
      agents: [...this.agents.values()].filter(agent => used.has(agent.id)) }
  }

  finish(item) {
    const { id, kind, agentId, tool, point, failed, model } = item
    const streaming = item.streaming?.text
    return { id, kind, agentId, tool, point, failed, model, title: streaming ? '正在输出' : item.title,
      brief: streaming ? firstLine(streaming) : item.brief, parts: streaming ? [{ text: streaming }] : item.parts,
      start: item.start - this.origin, end: item.end == null ? null : Math.max(item.end, item.start) - this.origin }
  }
}

/** 时间都换算成距离任务开始的秒数。还没有结束的项 end 为 null。 */
export function buildRunTrace(events, leadId = '') {
  const builder = new TraceBuilder(leadId)
  for (const event of events) builder.add(event)
  return builder.build()
}

/** 按当前时间补上还在进行的项的结束位置，界面据此画到“现在”。 */
export function settleTrace(trace, now) {
  const end = trace.closed ? trace.end : Math.max(trace.end, now - trace.origin)
  return { ...trace, start: 0, end: Math.max(end, SHORTEST), items: trace.items.map(item => ({ ...item, live: item.end == null, end: item.end ?? end })) }
}

/** 只留一个智能体的步骤，时间从它的第一步开始，到最后一步结束。 */
export function agentTrace(trace, agentId) {
  const items = trace.items.filter(item => item.agentId === agentId)
  if (!items.length) return { ...trace, items }
  const start = items[0].start
  return { ...trace, items, start, end: Math.max(start + SHORTEST, ...items.map(item => item.end)) }
}

/** 正在等其他智能体返回结果。这个工具一直处于执行中，不算实际的工作。 */
export function isDelegating(item) { return item.kind === 'tool' && item.tool === DELEGATE }
export function isWorking(item) { return !item.point && (item.kind === 'model' || item.kind === 'tool') && !isDelegating(item) }
