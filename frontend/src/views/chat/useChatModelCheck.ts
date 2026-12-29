import { isAxiosError } from 'axios'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { chatApi } from '@/api/chat'
import { modelApi } from '@/api/system'
import { workspaceModelSettings } from '@/api/workspace'
import { useUserStore } from '@/stores/user'

export function useChatModelCheck() {
  const { t } = useI18n()
  const router = useRouter()
  const userStore = useUserStore()

  async function openSettings() {
    const oid = userStore.getOid
    const from = router.currentRoute.value
    try {
      const models: { default_model: boolean }[] = await modelApi.queryAll()
      // An empty platform needs its first model even if the workspace has an override.
      const settings = models.length ? await workspaceModelSettings(oid) : undefined
      if (!userStore.isAdmin || userStore.getOid !== oid || router.currentRoute.value !== from) {
        return
      }

      const valid = settings?.enable_custom_model
        ? settings.model_valid
        : models.some((model) => model.default_model)
      if (valid) {
        ElMessage.error(t('qa.error'))
        return
      }
      if (settings?.enable_custom_model) {
        await router.push({ path: '/system/workspace', query: { workspaceId: oid } })
      } else {
        await router.push('/system/model')
      }
    } catch (error) {
      // The request interceptor displays lookup errors. Stay on the current page.
      console.error(error)
    }
  }

  return async function checkChatModel() {
    try {
      await chatApi.checkLLMModel()
      return true
    } catch (error) {
      const message = isAxiosError(error) ? error.response?.data : undefined
      const isAdmin = userStore.isAdmin
      ElMessageBox.confirm(t('qa.ask_failed'), {
        confirmButtonType: 'primary',
        tip: typeof message === 'string' ? message : t('model.default_miss'),
        showCancelButton: isAdmin,
        confirmButtonText: isAdmin ? t('model.to_config') : t('datasource.got_it'),
        cancelButtonText: t('common.cancel'),
        customClass: 'confirm-no_icon',
        autofocus: false,
        showClose: false,
        callback: (action: string) => {
          if (isAdmin && action === 'confirm' && userStore.isAdmin) {
            void openSettings()
          }
        },
      })
      return false
    }
  }
}
