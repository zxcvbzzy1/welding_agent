// 事件名称与 EVENTS.md 一致。浏览器只能收到这里登记过的名称。
export const conversationEventNames = [
  'conversation.created', 'conversation.updated',
  'message.created', 'message.updated', 'message.deleted', 'message.regenerated', 'message.action',
  'favorite.created', 'favorite.updated', 'favorite.deleted', 'file.deleted',
  'run.created', 'task.updated',
]

export const runEventNames = [
  'workflow.started', 'workflow.finished', 'workflow.failed',
  'agent.execution.started', 'agent.execution.finished', 'agent.execution.failed', 'agent.execution.cancelled',
  'llm.started', 'llm.delta', 'llm.completed', 'llm.call.updated',
  'agent.think', 'agent.tool.reasoning', 'agent.final',
  'tool.called', 'tool.succeeded', 'tool.failed', 'tool.retrying',
  'planner.plan.generated', 'planner.replan.reasoning', 'planner.final',
  'plan.generated', 'plan.replanned', 'plan.replan.rejected',
  'plan.step.started', 'plan.step.observed', 'plan.step.failed', 'plan.wave.completed', 'wave.completed',
  'human.confirmation.requested', 'human.confirmation.resolved',
  'context.usage.updated', 'context.compaction.started', 'context.compaction.finished', 'context.compaction.failed',
  'user.message.delivered',
  'artifacts.message', 'artifacts.image', 'artifacts.diff', 'artifacts.document', 'artifacts.web', 'artifacts.deploy',
  'artifacts.point_cloud', 'artifacts.robot_simulation',
]

export const streamEventNames = [...conversationEventNames, ...runEventNames]

export function isRunClosed(event) {
  return event.name === 'workflow.finished' || event.name === 'workflow.failed'
}
