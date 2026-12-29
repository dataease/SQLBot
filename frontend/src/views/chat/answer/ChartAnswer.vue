<script setup lang="ts">
import BaseAnswer from './BaseAnswer.vue'
import { Chat, chatApi, ChatInfo, type ChatMessage, ChatRecord, questionApi } from '@/api/chat.ts'
import { AuthApi } from '@/api/login'
import { useAssistantStore } from '@/stores/assistant'
import { useUserStore } from '@/stores/user'
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ChartBlock from '@/views/chat/chat-block/ChartBlock.vue'
import JSONBig from 'json-bigint'

const props = withDefaults(
  defineProps<{
    recordId?: number
    chatList?: Array<ChatInfo>
    currentChatId?: number
    currentChat?: ChatInfo
    message?: ChatMessage
    loading?: boolean
    reasoningName: 'sql_answer' | 'chart_answer' | Array<'sql_answer' | 'chart_answer'>
  }>(),
  {
    recordId: undefined,
    chatList: () => [],
    currentChatId: undefined,
    currentChat: () => new ChatInfo(),
    message: undefined,
    loading: false,
  }
)

const emits = defineEmits([
  'finish',
  'error',
  'stop',
  'scrollBottom',
  'update:loading',
  'update:chatList',
  'update:currentChat',
  'update:currentChatId',
])

const index = computed(() => {
  if (props.message?.index) {
    return props.message.index
  }
  if (props.message?.index === 0) {
    return 0
  }
  return -1
})

const _currentChatId = computed({
  get() {
    return props.currentChatId
  },
  set(v) {
    emits('update:currentChatId', v)
  },
})

const _currentChat = computed({
  get() {
    return props.currentChat
  },
  set(v) {
    emits('update:currentChat', v)
  },
})

const _chatList = computed({
  get() {
    return props.chatList
  },
  set(v) {
    emits('update:chatList', v)
  },
})

const _loading = computed({
  get() {
    return props.loading
  },
  set(v) {
    emits('update:loading', v)
  },
})

const { t } = useI18n()
let activeRequest: AbortController | undefined

async function checkWorkspace(record: ChatRecord, signal: AbortSignal) {
  const user = useUserStore()
  if (useAssistantStore().getAssistant || !user.getUid || !user.getOid) return

  // Read the server's workspace without updating the open page or its cached identity.
  const info: { id: string | number; oid: string | number } | null = await AuthApi.info({
    requestOptions: { silent: true },
    signal,
    timeout: 3000,
  }).catch(() => null)
  const records = props.currentChat.records
  if (
    signal.aborted ||
    records[records.length - 1] !== record ||
    !info?.oid ||
    String(info.id) !== user.getUid ||
    String(info.oid) === user.getOid
  ) {
    return
  }

  record.error = t('qa.workspace_changed')
  ElMessageBox.confirm(t('qa.ask_failed'), {
    tip: record.error,
    confirmButtonText: t('qa.refresh_page'),
    cancelButtonText: t('common.cancel'),
    autofocus: false,
    callback: (action: string) => {
      if (action === 'confirm') window.location.reload()
    },
  })
}

const sendMessage = async () => {
  _loading.value = true

  const currentRecord = _currentChat.value.records[index.value]
  if (!currentRecord || _currentChatId.value === undefined) {
    _loading.value = false
    emits('error')
    return
  }

  const controller = new AbortController()
  activeRequest = controller
  const { signal } = controller

  function fail(message?: string) {
    if (signal.aborted) return
    currentRecord.error = message?.trim() || t('qa.question_failed')
    emits('error', currentRecord.id)
  }

  try {
    _currentChat.value.latest_record_time = new Date()
    _chatList.value.forEach((c: Chat) => {
      if (c.id === _currentChat.value.id) {
        c.latest_record_time = _currentChat.value.latest_record_time
      }
    })

    const param = {
      question: currentRecord.question,
      chat_id: _currentChatId.value,
    }
    const response: Response = await questionApi.add(param, controller)
    if (signal.aborted) return
    if (!response.ok || !response.body) {
      fail()
      // Cross-workspace questions can be rejected before the SSE stream starts.
      if (response.status === 403 || response.status === 500) {
        await checkWorkspace(currentRecord, signal)
      }
      return
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder('utf-8')

    let sql_answer = ''
    let chart_answer = ''

    let tempResult = ''

    while (!signal.aborted) {
      const { done, value } = await reader.read()
      if (signal.aborted) return
      // A successful question always sends a finish event before EOF.
      if (done) return fail()

      let chunk = decoder.decode(value, { stream: true })
      tempResult += chunk
      const split = tempResult.match(/data:.*}\n\n/g)
      if (split) {
        chunk = split.join('')
        tempResult = tempResult.replace(chunk, '')
      } else {
        continue
      }
      if (chunk && chunk.startsWith('data:{')) {
        if (split) {
          for (const str of split) {
            if (signal.aborted) return
            let data
            try {
              data = JSONBig.parse(str.replace('data:{', '{'))
            } catch (err) {
              console.error('JSON string:', str)
              throw err
            }

            if (data.code && data.code !== 200) {
              return fail(data.msg)
            }

            switch (data.type) {
              case 'id':
                currentRecord.id = data.id
                _currentChat.value.records[index.value].id = data.id
                break
              case 'regenerate_record_id':
                currentRecord.regenerate_record_id = data.regenerate_record_id
                _currentChat.value.records[index.value].regenerate_record_id =
                  data.regenerate_record_id
                break
              case 'question':
                currentRecord.question = data.question
                _currentChat.value.records[index.value].question = data.question
                break
              case 'info':
                console.info(data.msg)
                break
              case 'brief':
                _currentChat.value.brief = data.brief
                _chatList.value.forEach((c: Chat) => {
                  if (c.id === _currentChat.value.id) {
                    c.brief = _currentChat.value.brief
                  }
                })
                break
              case 'error':
                return fail(data.content)
              case 'sql-result':
                sql_answer += data.reasoning_content
                _currentChat.value.records[index.value].sql_answer = sql_answer
                break
              case 'sql':
                _currentChat.value.records[index.value].sql = data.content
                break
              case 'sql-data':
                getChatData(_currentChat.value.records[index.value].id)
                break
              case 'chart-result':
                chart_answer += data.reasoning_content
                _currentChat.value.records[index.value].chart_answer = chart_answer
                break
              case 'chart':
                _currentChat.value.records[index.value].chart = data.content
                break
              case 'datasource':
                if (!_currentChat.value.datasource) {
                  _currentChat.value.datasource = data.id
                }
                break
              case 'finish':
                emits('finish', currentRecord.id)
                return
            }
            await nextTick()
          }
        }
      }
    }
  } catch {
    fail()
  } finally {
    activeRequest = undefined
    _loading.value = false
  }
}

const loadingData = ref(false)

function getChatData(recordId?: number) {
  loadingData.value = true
  chatApi
    .get_chart_data(recordId)
    .then((response) => {
      _currentChat.value.records.forEach((record) => {
        if (record.id === recordId) {
          record.data = response
        }
      })
    })
    .finally(() => {
      loadingData.value = false
      emits('scrollBottom')
    })
}

function stop() {
  activeRequest?.abort()
  _loading.value = false
  emits('stop')
}

const enableThousandsSeparatorList = ref<Array<string>>([])
const showLabel = ref<boolean>(false)

onBeforeUnmount(() => {
  stop()
})

onMounted(() => {
  if (props.message?.record?.id && props.message?.record?.finish) {
    getChatData(props.message.record.id)
  }
})

defineExpose({ sendMessage, index: () => index.value, stop })
</script>

<template>
  <BaseAnswer v-if="message" :message="message" :reasoning-name="reasoningName" :loading="_loading">
    <ChartBlock
      v-model:show-label="showLabel"
      v-model:thousands-separator-list="enableThousandsSeparatorList"
      style="margin-top: 6px"
      :message="message"
      :record-id="recordId"
      :loading-data="loadingData"
    />
    <slot></slot>
    <template #tool>
      <slot name="tool"></slot>
    </template>
    <template #footer>
      <slot name="footer"></slot>
    </template>
  </BaseAnswer>
</template>

<style scoped lang="less"></style>
