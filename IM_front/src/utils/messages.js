const RETRYABLE = new Set(['sent', 'failed', 'cancelled'])

export function formatTime(seconds) { return seconds ? new Date(seconds * 1000).toLocaleTimeString() : '' }
export function formatDateTime(seconds) { return seconds ? new Date(seconds * 1000).toLocaleString() : '' }

export function clip(text, length) { return text.length > length ? `${text.slice(0, length)}…` : text }

/** 复制、引用和列表里的摘要。产物只留标题，没有放进回答的产物不算在内。 */
export function plainText(message) {
  return splitParts(message).parts
    .map(({ part }) => part.type === 'artifact' ? part.title : part.text || part.diff || part.title || part.name || part.url || '')
    .filter(Boolean).join('\n').trim()
}

/** 分开回答的内容和智能体没有引用的产物。index 是原来的位置。单独查看一个产物时不折叠。 */
export function splitParts(message) {
  const items = (message?.content_parts || []).map((part, index) => ({ part, index }))
  const parts = items.filter(({ part }) => !part.metadata?.unplaced)
  return parts.length ? { parts, others: items.filter(({ part }) => part.metadata?.unplaced) } : { parts: items, others: [] }
}

export function quoteSummary(message) { return clip(plainText(message), 80) || '（无文本内容）' }

export function partArtifact(part) { return part.metadata?.artifact || part }

/** 产物所在的任务，文件修改都要指明任务。 */
export function artifactRunId(part, message) { return part.metadata?.artifact_source?.run_id || message?.run_id || '' }

/** 智能体回复可以重新生成；没有得到回复的用户消息可以重试。返回要重新执行的用户消息编号。 */
export function regenerateTarget(message) {
  const source = message.metadata?.source
  if (source === 'agent_reply') return message.metadata.reply_to || ''
  if (message.sender_type !== 'user' || source === 'human_answer') return ''
  return RETRYABLE.has(message.status) ? message.message_id : ''
}

/** 晚到的排队状态不能覆盖已经读到或已经开始执行的消息。重新发送时会有更晚的时间。 */
export function isStale(saved, incoming) {
  return incoming.status === 'queued' && Boolean(saved) && saved.status !== 'queued' && incoming.created_at <= saved.created_at
}

export function statusTag(status) {
  return {
    pending: { label: '等待执行', color: 'default' }, running: { label: '执行中', color: 'processing' },
    failed: { label: '失败', color: 'error' }, cancelled: { label: '已取消', color: 'warning' },
    // 任务进行中发送的消息
    delivered: { label: '运行中发送', color: 'default' }, undelivered: { label: '未送达', color: 'warning' },
  }[status] || null
}

/** 把选区修改请求写成发给智能体的消息。 */
export function selectionPrompt(target, request) {
  return [`请针对文件 ${target.file_path || '(当前文档)'} 中的下面这段选区进行修改：`,
    `\`\`\`\n${target.text.slice(0, 2000)}\n\`\`\``, `修改要求：${request}`,
    '请使用 diff_editor 工具的 propose_edit（基于完整文件内容）生成 Diff 供我确认。'].join('\n\n')
}
