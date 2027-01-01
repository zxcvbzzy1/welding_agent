<script setup>
import { computed } from 'vue'
import { DislikeFilled, DislikeOutlined, LikeFilled, LikeOutlined } from '@ant-design/icons-vue'
import HumanQuestionCard from '@/components/HumanQuestionCard.vue'
import UserAvatar from '@/components/UserAvatar.vue'
import { useAgentStore } from '@/stores/agents'
import { useAuthStore } from '@/stores/auth'
import { useChatStore } from '@/stores/chat'
import { conversationResult, dispatchCard, peerMessage } from '@/utils/dispatch'
import { formatTime, quoteSummary, statusTag } from '@/utils/messages'
import ConversationResult from './ConversationResult.vue'
import CreationCard from './CreationCard.vue'
import DispatchCard from './DispatchCard.vue'
import MessageActions from './MessageActions.vue'
import MessageParts from './MessageParts.vue'

const props = defineProps({ message: { type: Object, required: true } })
defineEmits(['reply', 'quote', 'preview', 'edit-file', 'selection-edit', 'expand'])
const agents = useAgentStore()
const auth = useAuthStore()
const chat = useChatStore()

function senderName(item) {
  if (item.metadata?.source === 'lead_agent') return '主智能体'
  if (item.metadata?.source === 'peer_agent') return `子会话「${item.metadata.sender.title}」`
  if (item.sender_type === 'user') return '你'
  return agents.name(item.sender_id, chat.runs[item.run_id]?.agents?.find(card => card.agent_id === item.sender_id)?.agent_name)
}
const mine = computed(() => props.message.sender_type === 'user')
const name = computed(() => senderName(props.message))
// 同一组里其他会话的智能体发来的消息，和用户的消息一样放在右边。
const peer = computed(() => peerMessage(props.message))
const fromLead = computed(() => props.message.metadata?.source === 'lead_agent')
const fromAgent = computed(() => fromLead.value || Boolean(peer.value))
const notifyOnly = computed(() => Boolean(props.message.metadata?.sender?.notify_only))
const avatar = computed(() => mine.value ? (fromAgent.value ? '' : auth.user?.avatar_url) : agents.avatar(props.message.sender_id))
const question = computed(() => props.message.metadata?.source === 'human_question' ? props.message.metadata.question : null)
const creation = computed(() => props.message.metadata?.source === 'creation' ? props.message.metadata.creation : null)
const dispatched = computed(() => dispatchCard(props.message))
const result = computed(() => conversationResult(props.message))
// 助手创建会话时以用户的名义发出的第一条消息
const delegated = computed(() => mine.value && props.message.metadata?.source === 'assistant')
const status = computed(() => mine.value ? statusTag(props.message.status) : null)
const related = computed(() => {
  // 最终回复总是针对启动任务的消息，不用再显示一次引用。运行中的答复要说明答复的是哪一条。
  const source = props.message.metadata?.source
  if (source && source !== 'agent_message') return null
  return chat.messages.find(item => item.message_id === (props.message.reply_to || props.message.quote_of)) || null
})
const rating = computed(() => props.message.metadata?.source === 'agent_reply' ? props.message.metadata.rating || '' : null)
const rate = value => chat.rate(props.message, value).catch(() => {})
</script>

<template>
  <ConversationResult v-if="result" :message="message" />
  <article v-else class="message-row" :class="{ mine }">
    <UserAvatar class="message-avatar" :src="avatar" :name="mine && !fromAgent ? auth.user?.display_name : name" />
    <div class="message-bubble">
      <div class="message-meta">
        <strong>{{ name }}</strong>
        <span>{{ formatTime(message.created_at) }}</span>
        <a-tag v-if="delegated" title="由 AgentHub 助手创建会话时发出，内容经过你确认">助手代发</a-tag>
        <a-tag v-if="status" :color="status.color">{{ status.label }}</a-tag>
        <a-tag v-if="notifyOnly" title="由其他会话的智能体发出，不需要答复">通知</a-tag>
        <a-tag v-else-if="fromLead" title="由来源会话的主智能体发出，完成后结果会送回去">派发</a-tag>
        <a-tag v-else-if="peer" title="由其他会话的智能体发出，处理完以后回复会送回去">来自会话</a-tag>
        <MessageActions v-if="rating === null && !dispatched" :message="message" @reply="$emit('reply', message)" @quote="$emit('quote', message)"
          @preview="$emit('preview', message)" @edit-file="$emit('edit-file', $event)" />
      </div>
      <div v-if="related" class="message-quote-ref">
        <span class="quote-ref-tag">{{ message.reply_to ? '回复' : '引用' }}</span>
        <strong>{{ senderName(related) }}</strong>
        <span class="quote-ref-text">{{ quoteSummary(related) }}</span>
      </div>
      <HumanQuestionCard v-if="question" :question="question" can-answer
        :submit="payload => chat.answerQuestion(message.run_id, question.confirmation_id, payload)" />
      <CreationCard v-else-if="creation" :creation="creation" />
      <DispatchCard v-else-if="dispatched" :card="dispatched" />
      <MessageParts v-else :message="peer?.message || message" @selection-edit="$emit('selection-edit', $event)"
        @expand="$emit('expand', $event)" @file-deleted="chat.markFileDeleted" />
      <div v-if="rating !== null" class="message-foot">
        <a-button type="text" size="small" title="好评" aria-label="好评" :aria-pressed="rating === 'good'" @click="rate('good')">
          <template #icon><LikeFilled v-if="rating === 'good'" /><LikeOutlined v-else /></template>
        </a-button>
        <a-button type="text" size="small" title="差评" aria-label="差评" :aria-pressed="rating === 'bad'" @click="rate('bad')">
          <template #icon><DislikeFilled v-if="rating === 'bad'" /><DislikeOutlined v-else /></template>
        </a-button>
        <MessageActions :message="message" @reply="$emit('reply', message)" @quote="$emit('quote', message)"
          @preview="$emit('preview', message)" @edit-file="$emit('edit-file', $event)" />
      </div>
    </div>
  </article>
</template>

<style scoped>
.message-foot { display: flex; gap: 2px; align-items: center; margin: 8px 0 0 -5px; }
.message-foot > .ant-btn { width: 26px; height: 26px; color: var(--muted); }
.message-foot > .ant-btn[aria-pressed='true'] { color: var(--accent); }
</style>
