<script lang="ts" setup>
import { ref, reactive, onMounted, computed, watch, nextTick, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { datasourceApi } from '@/api/datasource'
import icon_upload_outlined from '@/assets/svg/icon_upload_outlined.svg'
import icon_searchOutline_outlined from '@/assets/svg/icon_search-outline_outlined.svg'
import { encrypted } from './js/aes'
import { ElMessage } from 'element-plus-secondary'
import type { FormInstance, FormRules, UploadFile } from 'element-plus-secondary'
import icon_form_outlined from '@/assets/svg/icon_form_outlined.svg'
import FixedSizeList from 'element-plus-secondary/es/components/virtual-list/src/components/fixed-size-list.mjs'
import { debounce } from 'lodash-es'
import { Plus } from '@element-plus/icons-vue'
import { getSupportedVersion, haveSchema } from '@/views/ds/js/ds-type'
import { setSize } from '@/utils/utils'
import EmptyBackground from '@/views/dashboard/common/EmptyBackground.vue'
import icon_fileExcel_colorful from '@/assets/datasource/icon_excel.png'
import IconOpeDelete from '@/assets/svg/icon_delete.svg'
import { useCache } from '@/utils/useCache'
import ExcelDetailDialog from './ExcelDetailDialog.vue'
import icon_visible_outlined from '@/assets/embedded/icon_visible_outlined.svg'

const props = withDefaults(
  defineProps<{
    activeName: string
    activeType: string
    activeStep: number
    isDataTable: boolean
  }>(),
  {
    activeName: '',
    activeType: '',
    activeStep: 0,
    isDataTable: false,
  }
)

type SavedTable = {
  table_name: string
  table_comment?: string | null
  custom_comment?: string | null
}

const dsFormRef = ref<FormInstance>()
const excelDetailDialogRef = ref<InstanceType<typeof ExcelDetailDialog>>()
const emit = defineEmits(['refresh', 'changeActiveStep', 'close'])
const isCreate = ref(true)
const isEditTable = ref(false)
const checkList = ref<any>([])
const tableList = ref<any>([])
const excelUploadSuccess = ref(false)
const tableListLoading = ref(false)
const tableListLoadingV1 = ref(false)
const checkLoading = ref(false)
const dialogTitle = ref('')
const getUploadURL = import.meta.env.VITE_API_BASE_URL + '/datasource/parseExcel'
const saveLoading = ref<boolean>(false)
const uploadLoading = ref(false)
const { t } = useI18n()
const schemaList = ref<any>([])

const rules = reactive<FormRules>({
  name: [
    {
      required: true,
      message: t('datasource.please_enter') + t('common.empty') + t('ds.name'),
      trigger: 'blur',
    },
    { min: 1, max: 50, message: t('ds.form.validate.name_length'), trigger: 'blur' },
  ],
  type: [
    {
      required: true,
      message: t('datasource.Please_select') + t('common.empty') + t('ds.type'),
      trigger: 'change',
    },
  ],
  host: [
    {
      required: true,
      message: t('datasource.please_enter') + t('common.empty') + t('ds.form.host'),
      trigger: 'blur',
    },
  ],
  port: [
    {
      required: true,
      message: t('datasource.please_enter') + t('common.empty') + t('ds.form.port'),
      trigger: 'blur',
    },
  ],
  database: [
    {
      required: true,
      message: t('datasource.please_enter') + t('common.empty') + t('ds.form.database'),
      trigger: 'blur',
    },
  ],
  mode: [{ required: true, message: 'Please choose mode', trigger: 'change' }],
  sheets: [{ required: true, message: t('user.upload_file'), trigger: 'change' }],
  dbSchema: [
    {
      required: true,
      message: t('datasource.please_enter') + t('common.empty') + 'Schema',
      trigger: 'blur',
    },
  ],
  filename: [
    {
      required: true,
      message: t('datasource.please_enter') + t('common.empty') + t('ds.form.file_path'),
      trigger: 'blur',
    },
  ],
})

const dialogVisible = ref<boolean>(false)
const savedConnection = ref('')
const connectionFields = [
  'host',
  'port',
  'username',
  'database',
  'dbSchema',
  'mode',
  'engine',
  'ssl',
  'sslrootcert',
  'sslcert',
  'sslkey',
  'sslInsecureSkipVerify',
  'extraJdbc',
] as const
const connectionSnapshot = () => JSON.stringify(connectionFields.map((field) => form.value[field]))
const passwordPlaceholder = computed(() =>
  savedConnection.value !== connectionSnapshot()
    ? t('ds.form.changed_connection_password')
    : t('ds.form.keep_saved_value')
)
const form = ref<any>({
  name: '',
  description: '',
  type: props.activeType,
  configuration: '',
  driver: '',
  host: '',
  port: 0,
  username: '',
  password: '',
  database: '',
  extraJdbc: '',
  dbSchema: '',
  filename: '',
  sheets: [],
  mode: 'service_name',
  timeout: 30,
  lowVersion: false,
  ssl: false,
  sslrootcert: '',
  sslcert: '',
  sslkey: '',
  sslInsecureSkipVerify: false,
  poolSize: 5,
  engine: 'hive',
  kerberosMode: false,
  kerberosPrincipal: '',
  kerberosService: '',
  kerberosHost: '',
  kerberosConf: '',
  kerberosKeytab: '',
  kerberosConfigured: false,
})
const supportedVersion = computed(() => getSupportedVersion(form.value.type))

const close = () => {
  dialogVisible.value = false
  isCreate.value = true
  emit('changeActiveStep', 0)
  emit('close')
  isEditTable.value = false
  checkList.value = []
  tableList.value = []
  excelUploadSuccess.value = false
  saveLoading.value = false
}

const { wsCache } = useCache()
const token = wsCache.get('user.token')
const headers = ref<any>({ 'X-SQLBOT-TOKEN': `Bearer ${token}` })

const initForm = (item: any, editTable: boolean = false) => {
  isEditTable.value = false
  keywords.value = ''
  dsFormRef.value!.clearValidate()
  if (item) {
    form.value.password = ''
    form.value.extraJdbc = ''
    dialogTitle.value = editTable ? t('ds.form.title.choose_tables') : t('ds.form.title.edit')
    isCreate.value = false
    form.value.id = item.id
    form.value.name = item.name
    form.value.description = item.description
    form.value.type = item.type
    form.value.configuration = item.configuration
    if (item.configuration) {
      const configuration = JSON.parse(item.configuration)
      form.value.host = configuration.host
      form.value.port = configuration.port
      form.value.username = configuration.username
      form.value.database = configuration.database
      form.value.extraJdbc = configuration.extraJdbc ?? ''
      form.value.dbSchema = configuration.dbSchema
      form.value.filename = configuration.filename
      form.value.sheets = configuration.sheets
      form.value.mode = configuration.mode
      form.value.timeout = configuration.timeout ? configuration.timeout : 30
      form.value.lowVersion =
        configuration.lowVersion !== null && configuration.lowVersion !== undefined
          ? configuration.lowVersion
          : true
      form.value.ssl =
        configuration.ssl !== null && configuration.ssl !== undefined ? configuration.ssl : false
      form.value.sslrootcert = configuration.sslrootcert ?? ''
      form.value.sslcert = configuration.sslcert ?? ''
      form.value.sslkey = configuration.sslkey ?? ''
      form.value.sslInsecureSkipVerify = configuration.sslInsecureSkipVerify ?? false
      form.value.poolSize =
        configuration.poolSize !== null && configuration.poolSize !== undefined
          ? configuration.poolSize
          : 5
      form.value.engine = configuration.engine ? configuration.engine : 'hive'
      form.value.kerberosMode = configuration.kerberosMode ?? false
      form.value.kerberosPrincipal = configuration.kerberosPrincipal ?? ''
      form.value.kerberosService = configuration.kerberosService ?? ''
      form.value.kerberosHost = configuration.kerberosHost ?? ''
      form.value.kerberosConf = ''
      form.value.kerberosKeytab = ''
      form.value.kerberosConfigured = configuration.kerberosConfigured ?? false
    }

    savedConnection.value = connectionSnapshot()

    if (editTable) {
      dialogTitle.value = t('ds.form.choose_tables')
      emit('changeActiveStep', 2)
      isEditTable.value = true
      isCreate.value = false
      // request tables and check tables

      tableListLoadingV1.value = true
      datasourceApi
        .tableList(item.id)
        .then((res: SavedTable[]) => {
          checkList.value = res.map((ele) => ele.table_name)
          if (item.type === 'excel') {
            tableList.value = form.value.sheets
            nextTick(() => {
              handleCheckedTablesChange([...checkList.value])
            })
          } else {
            tableListLoading.value = true
            datasourceApi
              .getTables(item.id)
              .then((table) => {
                if (item.type === 'impala') {
                  const saved = new Map(res.map((row) => [row.table_name, row]))
                  table.forEach((row: any) => {
                    const local = saved.get(row.tableName)
                    // Only tableComment is sent back when saving the selection.
                    row.displayComment =
                      local?.custom_comment?.trim() || (row.tableComment ?? local?.table_comment)
                  })
                }
                tableList.value = table
                checkList.value = checkList.value.filter((ele: string) => {
                  return table
                    .map((ele: any) => {
                      return ele.tableName
                    })
                    .includes(ele)
                })
                nextTick(() => {
                  handleCheckedTablesChange([...checkList.value])
                })
              })
              .finally(() => {
                tableListLoading.value = false
              })
          }
        })
        .finally(() => {
          tableListLoadingV1.value = false
        })
    }
  } else {
    dialogTitle.value = t('ds.form.title.add')
    isCreate.value = true
    isEditTable.value = false
    checkList.value = []
    tableList.value = []
    form.value = {
      name: '',
      description: '',
      type: 'mysql',
      configuration: '',
      driver: '',
      host: '',
      port: 0,
      username: '',
      password: '',
      database: '',
      extraJdbc: '',
      dbSchema: '',
      filename: '',
      sheets: [],
      mode: 'service_name',
      timeout: 30,
      lowVersion: false,
      ssl: false,
      sslrootcert: '',
      sslcert: '',
      sslkey: '',
      sslInsecureSkipVerify: false,
      poolSize: 5,
      engine: 'hive',
      kerberosMode: false,
      kerberosPrincipal: '',
      kerberosService: '',
      kerberosHost: '',
      kerberosConf: '',
      kerberosKeytab: '',
      kerberosConfigured: false,
    }
  }
  dialogVisible.value = true
}

const validateKerberosFiles = () => {
  const { type, kerberosMode, kerberosConfigured, kerberosConf, kerberosKeytab } = form.value
  if (type !== 'impala' || !kerberosMode || kerberosConfigured) return true
  if (kerberosConf && kerberosKeytab) return true

  if (!kerberosConf && !kerberosKeytab) {
    ElMessage.error(t('ds.form.kerberos_files_required'))
  } else {
    const file = kerberosConf ? 'keytab' : 'krb5.conf'
    ElMessage.error(t('ds.form.kerberos_file_required', { file }))
  }
  return false
}

const save = async (formEl: FormInstance | undefined) => {
  if (!formEl) return
  if (!isEditTable.value && !validateKerberosFiles()) return
  await formEl.validate(async (valid) => {
    if (valid) {
      const list = tableList.value
        .filter((ele: any) => {
          return checkTableList.value.includes(ele.tableName)
        })
        .map((ele: any) => {
          return { table_name: ele.tableName, table_comment: ele.tableComment }
        })

      if (checkTableList.value.length > 30) {
        const excessive = await ElMessageBox.confirm(t('common.excessive_tables_selected'), {
          tip: t('common.to_continue_saving', { msg: checkTableList.value.length }),
          confirmButtonText: t('common.save'),
          cancelButtonText: t('common.cancel'),
          confirmButtonType: 'primary',
          type: 'warning',
          customClass: 'confirm-with_icon',
          autofocus: false,
        })

        if (excessive !== 'confirm') return
      }
      saveLoading.value = true

      const requestObj = buildConf()
      if (form.value.id) {
        if (!isEditTable.value) {
          // only update datasource config info
          datasourceApi
            .update(requestObj)
            .then(() => {
              close()
              emit('refresh')
            })
            .finally(() => {
              saveLoading.value = false
            })
        } else {
          // save table and field
          datasourceApi
            .chooseTables(form.value.id, list)
            .then(() => {
              close()
              emit('refresh')
            })
            .finally(() => {
              saveLoading.value = false
            })
        }
      } else {
        requestObj.tables = list
        datasourceApi
          .add(requestObj)
          .then(() => {
            close()
            emit('refresh')
          })
          .finally(() => {
            saveLoading.value = false
          })
      }
    }
  })
}

const readKerberosFile = async (upload: UploadFile, field: 'kerberosConf' | 'kerberosKeytab') => {
  const file = upload.raw
  if (!file) return
  try {
    const limit = field === 'kerberosConf' ? 65536 : 262144
    if (file.size > limit || file.size === 0) throw new Error('size')
    if (field === 'kerberosConf') {
      form.value[field] = await file.text()
    } else {
      const bytes = new Uint8Array(await file.arrayBuffer())
      let binary = ''
      for (const byte of bytes) binary += String.fromCharCode(byte)
      form.value[field] = btoa(binary)
    }
  } catch {
    form.value[field] = ''
    ElMessage.error(t('ds.form.kerberos_file_error'))
  }
}

const buildConf = () => {
  form.value.configuration = encrypted(
    JSON.stringify({
      host: form.value.host,
      port: form.value.port,
      username: form.value.type === 'impala' && form.value.kerberosMode ? '' : form.value.username,
      password:
        form.value.type === 'impala' && form.value.kerberosMode
          ? ''
          : form.value.id && !form.value.password
            ? undefined
            : form.value.password,
      database: form.value.database,
      extraJdbc:
        form.value.type === 'impala' && form.value.kerberosMode ? '' : form.value.extraJdbc,
      dbSchema: form.value.dbSchema,
      filename: form.value.filename,
      sheets: form.value.sheets,
      mode: form.value.mode,
      timeout: form.value.timeout,
      lowVersion: form.value.lowVersion,
      ssl: form.value.ssl,
      sslrootcert: form.value.sslrootcert,
      sslcert: form.value.sslcert,
      sslkey: form.value.sslkey,
      sslInsecureSkipVerify: form.value.sslInsecureSkipVerify,
      poolSize: form.value.poolSize,
      engine: form.value.engine,
      kerberosMode: form.value.type === 'impala' && form.value.kerberosMode,
      kerberosPrincipal: form.value.kerberosPrincipal,
      kerberosHost: form.value.kerberosHost,
      kerberosService:
        form.value.kerberosService || (form.value.type === 'impala' ? 'impala' : 'hive'),
      kerberosConf: form.value.id && !form.value.kerberosConf ? undefined : form.value.kerberosConf,
      kerberosKeytab:
        form.value.id && !form.value.kerberosKeytab ? undefined : form.value.kerberosKeytab,
    })
  )
  const obj = JSON.parse(JSON.stringify(form.value))
  delete obj.driver
  delete obj.host
  delete obj.port
  delete obj.username
  delete obj.password
  delete obj.database
  delete obj.extraJdbc
  delete obj.dbSchema
  delete obj.filename
  delete obj.sheets
  delete obj.mode
  delete obj.timeout
  delete obj.lowVersion
  delete obj.ssl
  delete obj.sslrootcert
  delete obj.sslcert
  delete obj.sslkey
  delete obj.sslInsecureSkipVerify
  delete obj.poolSize
  delete obj.engine
  delete obj.kerberosMode
  delete obj.kerberosPrincipal
  delete obj.kerberosService
  delete obj.kerberosHost
  delete obj.kerberosConf
  delete obj.kerberosKeytab
  delete obj.kerberosConfigured
  return obj
}

const validateConnection = async (formEl: FormInstance | undefined) => {
  if (!formEl) return false
  const valid = await formEl.validate(() => {})
  return valid && validateKerberosFiles()
}

const check = async () => {
  if (!(await validateConnection(dsFormRef.value))) return
  const requestObj = buildConf()
  datasourceApi.check(requestObj).then((res: any) => {
    if (res) {
      ElMessage({
        message: t('ds.form.connect.success'),
        type: 'success',
        showClose: true,
      })
    } else {
      ElMessage({
        message: t('ds.form.connect.failed'),
        type: 'error',
        showClose: true,
      })
    }
  })
}
const getSchema = debounce(() => {
  schemaList.value = []
  const requestObj = buildConf()
  datasourceApi.getSchema(requestObj).then((res: any) => {
    schemaList.value = (res || []).map((item: any) => ({ label: item, value: item }))
  })
}, 300)

onBeforeUnmount(() => (saveLoading.value = false))

const next = debounce(async (formEl: FormInstance | undefined) => {
  if (!(await validateConnection(formEl))) return
  if (form.value.type === 'excel') {
    // next, show tables
    if (excelUploadSuccess.value) {
      emit('changeActiveStep', props.activeStep + 1)
    }
  } else {
    if (checkLoading.value) return
    // check status if success do next
    const requestObj = buildConf()
    checkLoading.value = true
    datasourceApi
      .check(requestObj)
      .then((res: boolean) => {
        if (res) {
          emit('changeActiveStep', props.activeStep + 1)
          // request tables
          datasourceApi.getTablesByConf(requestObj).then((res: any) => {
            tableList.value = res
          })
        } else {
          ElMessage({
            message: t('ds.form.connect.failed'),
            type: 'error',
            showClose: true,
          })
        }
      })
      .finally(() => {
        checkLoading.value = false
      })
  }
}, 300)

const preview = debounce(() => {
  emit('changeActiveStep', props.activeStep - 1)
}, 200)

const beforeUpload = (rawFile: any) => {
  setFile(rawFile)
  if (rawFile.size / 1024 / 1024 > 50) {
    ElMessage.error(t('common.not_exceed_50mb'))
    return false
  }
  uploadLoading.value = true
  return true
}
let fileDetail: any = null
const onSuccess = (response: any) => {
  fileDetail = response.data
  excelDetailDialogRef.value?.init(response.data)
  excelUploadSuccess.value = true
  uploadLoading.value = false
}

const openFile = () => {
  onSuccess({
    data: fileDetail,
  })
}

const saveExcel = (excel: any) => {
  form.value.filename = excel.filename
  form.value.sheets = excel.sheets
  tableList.value = excel.sheets
}

const onError = (e: any) => {
  ElMessage.error(e.toString())
  uploadLoading.value = false
}

onMounted(() => {
  setTimeout(() => {
    dsFormRef.value!.clearValidate()
  }, 100)
})

const keywords = ref('')
const selectionComment = (row: any) =>
  form.value.type === 'impala' ? row.displayComment || row.tableComment || '' : ''
const tableListWithSearch = computed(() => {
  if (!keywords.value) return tableList.value
  const keyword = keywords.value.toLowerCase()
  return tableList.value.filter(
    (ele: any) =>
      ele.tableName.toLowerCase().includes(keyword) ||
      selectionComment(ele).toLowerCase().includes(keyword)
  )
})

watch(keywords, () => {
  const tableNameArr = tableListWithSearch.value.map((ele: any) => ele.tableName)
  checkList.value = checkTableList.value.filter((ele) => tableNameArr.includes(ele))
  const checkedCount = checkList.value.length
  checkAll.value = checkedCount === tableListWithSearch.value.length
  isIndeterminate.value = checkedCount > 0 && checkedCount < tableListWithSearch.value.length
})

watch(
  () => props.activeType,
  (val) => {
    form.value.type = val
  }
)
const fileSize = ref('-')
const clearFile = () => {
  fileSize.value = ''
  form.value.filename = ''
  form.value.sheets = []
  tableList.value = []
}

const setFile = (file: any) => {
  fileSize.value = setSize(file.size)
}

const checkAll = ref(false)
const isIndeterminate = ref(false)
const checkTableList = ref([] as any[])

const handleCheckAllChange = (val: any) => {
  checkList.value = val
    ? [
        ...new Set([
          ...tableListWithSearch.value.map((ele: any) => ele.tableName),
          ...checkList.value,
        ]),
      ]
    : []
  isIndeterminate.value = false
  const tableNameArr = tableListWithSearch.value.map((ele: any) => ele.tableName)
  checkTableList.value = val
    ? [...new Set([...tableNameArr, ...checkTableList.value])]
    : checkTableList.value.filter((ele) => !tableNameArr.includes(ele))
}

const handleCheckedTablesChange = (value: any[]) => {
  const checkedCount = value.length
  checkAll.value = checkedCount === tableListWithSearch.value.length
  isIndeterminate.value = checkedCount > 0 && checkedCount < tableListWithSearch.value.length
  const tableNameArr = tableListWithSearch.value.map((ele: any) => ele.tableName)
  checkTableList.value = [
    ...new Set([...checkTableList.value.filter((ele) => !tableNameArr.includes(ele)), ...value]),
  ]
}

const tableListSave = () => {
  save(dsFormRef.value)
}

defineExpose({
  initForm,
  tableListSave,
})
</script>

<template>
  <div
    v-loading="uploadLoading || saveLoading || checkLoading"
    class="model-form"
    :class="(!isCreate || activeStep === 2) && 'edit-form'"
  >
    <div v-if="isCreate && activeStep !== 2" class="model-name">
      {{ activeName }}
      <span v-if="supportedVersion" style="margin-left: 8px; color: #8f959e; font-size: 12px">
        {{ t('ds.form.support_version') }}:&nbsp;{{ supportedVersion }}
      </span>
    </div>
    <div class="form-content">
      <el-form
        v-show="activeStep === 1"
        ref="dsFormRef"
        :model="form"
        label-position="top"
        label-width="auto"
        :rules="rules"
        @submit.prevent
      >
        <el-form-item :label="t('ds.name')" prop="name">
          <el-input
            v-model="form.name"
            clearable
            :placeholder="$t('datasource.please_enter') + $t('common.empty') + t('ds.name')"
          />
        </el-form-item>
        <el-form-item :label="t('ds.form.description')">
          <el-input
            v-model="form.description"
            :placeholder="
              $t('datasource.please_enter') + $t('common.empty') + t('ds.form.description')
            "
            :rows="2"
            show-word-limit
            maxlength="200"
            clearable
            type="textarea"
          />
        </el-form-item>
        <div v-if="form.type === 'excel'">
          <el-form-item prop="sheets" :label="t('ds.form.file')">
            <div v-if="form.filename" class="pdf-card">
              <img :src="icon_fileExcel_colorful" width="40px" height="40px" />
              <div class="file-name">
                <div class="name">{{ form.filename }}</div>
                <div class="size">{{ form.filename.split('.')[1] }} - {{ fileSize }}</div>
              </div>
              <div
                style="
                  width: 40px;
                  margin-left: auto;
                  display: flex;
                  align-items: center;
                  justify-content: space-between;
                "
              >
                <el-icon v-if="!form.id" class="action-btn" size="16" @click="openFile">
                  <icon_visible_outlined></icon_visible_outlined>
                </el-icon>
                <el-icon v-if="!form.id" class="action-btn" size="16" @click="clearFile">
                  <IconOpeDelete></IconOpeDelete>
                </el-icon>
              </div>
            </div>
            <el-upload
              v-if="form.filename && !form.id"
              class="upload-user"
              accept=".xlsx,.xls,.csv"
              :headers="headers"
              :action="getUploadURL"
              :before-upload="beforeUpload"
              :on-error="onError"
              :on-success="onSuccess"
              :show-file-list="false"
              :file-list="form.sheets"
            >
              <el-button text style="line-height: 22px; height: 22px">
                {{ $t('common.re_upload') }}
              </el-button>
            </el-upload>
            <el-upload
              v-else-if="!form.id"
              class="upload-user"
              accept=".xlsx,.xls,.csv"
              :headers="headers"
              :action="getUploadURL"
              :before-upload="beforeUpload"
              :on-success="onSuccess"
              :on-error="onError"
              :show-file-list="false"
              :file-list="form.sheets"
            >
              <el-button secondary>
                <el-icon size="16" style="margin-right: 4px">
                  <icon_upload_outlined></icon_upload_outlined>
                </el-icon>
                {{ t('user.upload_file') }}</el-button
              >
            </el-upload>
            <span v-if="!form.filename" class="not_exceed">{{ $t('common.not_exceed_50mb') }}</span>
          </el-form-item>
        </div>
        <div v-if="form.type === 'sqlite'" style="margin-top: 16px">
          <el-form-item :label="t('ds.form.file_path')" prop="filename">
            <el-input
              v-model="form.filename"
              clearable
              :placeholder="
                $t('datasource.please_enter') + $t('common.empty') + t('ds.form.file_path')
              "
            />
          </el-form-item>
        </div>
        <div v-if="form.type !== 'excel' && form.type !== 'sqlite'" style="margin-top: 16px">
          <el-form-item
            :label="form.type !== 'es' ? t('ds.form.host') : t('ds.form.address')"
            prop="host"
          >
            <el-input
              v-model="form.host"
              clearable
              :placeholder="
                $t('datasource.please_enter') +
                $t('common.empty') +
                (form.type !== 'es' ? t('ds.form.host') : t('ds.form.address'))
              "
            />
          </el-form-item>
          <el-form-item v-if="form.type !== 'es'" :label="t('ds.form.port')" prop="port">
            <el-input
              v-model="form.port"
              clearable
              :placeholder="$t('datasource.please_enter') + $t('common.empty') + t('ds.form.port')"
            />
          </el-form-item>
          <el-form-item v-if="form.type === 'impala'" :label="t('ds.form.authentication_method')">
            <el-select v-model="form.kerberosMode" class="authentication-select">
              <el-option :label="t('ds.form.ldap_auth')" :value="false" />
              <el-option label="Kerberos" :value="true" />
            </el-select>
          </el-form-item>
          <el-form-item
            v-if="!(form.type === 'impala' && form.kerberosMode)"
            :label="t('ds.form.username')"
          >
            <el-input
              v-model="form.username"
              clearable
              :placeholder="
                $t('datasource.please_enter') + $t('common.empty') + t('ds.form.username')
              "
            />
          </el-form-item>
          <template v-if="form.type === 'impala' && form.kerberosMode">
            <el-form-item
              :label="t('ds.form.kerberos_principal')"
              prop="kerberosPrincipal"
              :rules="[
                {
                  required: true,
                  whitespace: true,
                  message: t('ds.form.kerberos_principal_hint'),
                  trigger: 'blur',
                },
              ]"
            >
              <el-input
                v-model="form.kerberosPrincipal"
                :placeholder="t('ds.form.kerberos_principal_hint')"
              />
            </el-form-item>
            <el-form-item :label="t('ds.form.kerberos_host')">
              <el-input
                v-model="form.kerberosHost"
                :placeholder="t('ds.form.kerberos_host_hint')"
              />
            </el-form-item>
            <el-form-item label="krb5.conf">
              <el-upload
                accept=".conf"
                :auto-upload="false"
                :show-file-list="false"
                :on-change="(file: UploadFile) => readKerberosFile(file, 'kerberosConf')"
              >
                <el-button :icon="Plus">{{ t('user.upload_file') }}</el-button>
              </el-upload>
              <span v-if="form.kerberosConf" class="kerberos-file-status">{{
                t('ds.form.kerberos_selected')
              }}</span>
            </el-form-item>
            <el-form-item label="keytab">
              <el-upload
                accept=".keytab"
                :auto-upload="false"
                :show-file-list="false"
                :on-change="(file: UploadFile) => readKerberosFile(file, 'kerberosKeytab')"
              >
                <el-button :icon="Plus">{{ t('user.upload_file') }}</el-button>
              </el-upload>
              <span v-if="form.kerberosKeytab" class="kerberos-file-status">{{
                t('ds.form.kerberos_selected')
              }}</span>
            </el-form-item>
            <el-alert
              class="kerberos-credentials-hint"
              :closable="false"
              type="info"
              :title="
                t(
                  form.kerberosConfigured
                    ? 'ds.form.kerberos_saved'
                    : 'ds.form.kerberos_upload_hint'
                )
              "
            />
          </template>
          <el-form-item
            v-if="!(form.type === 'impala' && form.kerberosMode)"
            :label="t('ds.form.password')"
          >
            <el-input
              v-model="form.password"
              clearable
              :placeholder="
                form.id
                  ? passwordPlaceholder
                  : $t('datasource.please_enter') + $t('common.empty') + t('ds.form.password')
              "
              type="password"
              show-password
            />
          </el-form-item>
          <el-form-item
            v-if="form.type !== 'dm' && form.type !== 'es'"
            :label="t('ds.form.database')"
            prop="database"
          >
            <el-input
              v-model="form.database"
              clearable
              :placeholder="
                $t('datasource.please_enter') + $t('common.empty') + t('ds.form.database')
              "
            />
          </el-form-item>
          <el-form-item
            v-if="form.type === 'oracle'"
            :label="t('ds.form.connect_mode')"
            prop="mode"
          >
            <el-radio-group v-model="form.mode">
              <el-radio value="service_name">{{ t('ds.form.mode.service_name') }}</el-radio>
              <el-radio value="sid">{{ t('ds.form.mode.sid') }}</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="form.type === 'hive'" :label="t('ds.form.engine')" prop="engine">
            <el-radio-group v-model="form.engine">
              <el-radio value="hive">{{ t('ds.form.engine_hive') }}</el-radio>
              <el-radio value="spark">{{ t('ds.form.engine_spark') }}</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item
            v-if="form.type === 'sqlServer'"
            :label="t('ds.form.low_version')"
            prop="low_version"
          >
            <el-checkbox v-model="form.lowVersion" :label="t('ds.form.low_version')" />
          </el-form-item>
          <el-form-item
            v-if="form.type === 'mysql' || form.type === 'doris' || form.type === 'ck'"
            :label="t('ds.form.ssl')"
            prop="ssl"
          >
            <el-switch v-model="form.ssl" />
          </el-form-item>
          <el-form-item
            v-if="form.type === 'ck' && form.ssl"
            :label="t('ds.form.ssl_root_cert')"
            prop="sslrootcert"
          >
            <el-input
              v-model="form.sslrootcert"
              clearable
              :placeholder="t('ds.form.ssl_root_cert_tip')"
            />
          </el-form-item>
          <el-form-item v-if="form.type === 'ck' && form.ssl" prop="sslInsecureSkipVerify">
            <el-checkbox v-model="form.sslInsecureSkipVerify">
              {{ t('ds.form.ssl_skip_verify') }}
            </el-checkbox>
            <div class="ssl-skip-verify-warning">
              {{ t('ds.form.ssl_skip_verify_warning') }}
            </div>
          </el-form-item>
          <el-form-item
            v-if="form.type !== 'es' && !(form.type === 'impala' && form.kerberosMode)"
            :label="t('ds.form.extra_jdbc')"
          >
            <el-input
              v-model="form.extraJdbc"
              clearable
              :placeholder="
                $t('datasource.please_enter') + $t('common.empty') + t('ds.form.extra_jdbc')
              "
            />
          </el-form-item>
          <el-form-item v-if="haveSchema.includes(form.type)" class="schema-label" prop="dbSchema">
            <template #label>
              <span class="name">Schema<i class="required" /></span>
              <el-button text size="small" @click="getSchema">
                <template #icon>
                  <Icon name="icon_add_outlined">
                    <Plus class="svg-icon" />
                  </Icon>
                </template>
                {{ t('datasource.get_schema') }}
              </el-button>
            </template>
            <el-select
              v-model="form.dbSchema"
              filterable
              :placeholder="$t('datasource.please_enter') + $t('common.empty') + 'Schema'"
            >
              <el-option
                v-for="item in schemaList"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>
          </el-form-item>
          <el-form-item v-if="form.type !== 'es'" :label="t('ds.form.timeout')" prop="timeout">
            <el-input-number
              v-model="form.timeout"
              clearable
              :min="0"
              :max="300"
              controls-position="right"
            />
          </el-form-item>
          <el-form-item
            v-if="form.type !== 'es' && !(form.type === 'impala' && form.kerberosMode)"
            :label="t('ds.form.pool_size')"
            prop="poolSize"
          >
            <el-input-number
              v-model="form.poolSize"
              clearable
              :min="1"
              :max="500"
              controls-position="right"
            />
          </el-form-item>
        </div>
      </el-form>
      <div
        v-show="activeStep === 2"
        v-loading="tableListLoading || tableListLoadingV1"
        class="select-data_table"
      >
        <div class="title">
          {{ $t('ds.form.choose_tables') }} ({{ checkTableList.length }}/ {{ tableList.length }})
        </div>
        <el-input
          v-model="keywords"
          clearable
          style="width: 100%; margin-bottom: 16px"
          :placeholder="$t('datasource.search')"
        >
          <template #prefix>
            <el-icon>
              <icon_searchOutline_outlined class="svg-icon" />
            </el-icon>
          </template>
        </el-input>
        <div class="container">
          <div class="select-all">
            <el-checkbox
              v-model="checkAll"
              :indeterminate="isIndeterminate"
              @change="handleCheckAllChange"
            >
              {{ t('datasource.select_all') }}
            </el-checkbox>
          </div>
          <EmptyBackground
            v-if="!!keywords && !tableListWithSearch.length"
            :description="$t('datasource.relevant_content_found')"
            img-type="tree"
            style="width: 100%"
          />
          <el-checkbox-group
            v-else
            v-model="checkList"
            style="position: relative"
            @change="handleCheckedTablesChange"
          >
            <FixedSizeList
              :item-size="32"
              :data="tableListWithSearch"
              :total="tableListWithSearch.length"
              :width="800"
              :height="460"
              :scrollbar-always-on="true"
              class-name="ed-select-dropdown__list"
              layout="vertical"
            >
              <template #default="{ index, style }">
                <div class="list-item_primary" :style="style">
                  <el-checkbox :label="tableListWithSearch[index].tableName">
                    <el-icon size="16" style="margin-right: 8px">
                      <icon_form_outlined></icon_form_outlined>
                    </el-icon>
                    {{ tableListWithSearch[index].tableName }}
                    <span
                      v-if="selectionComment(tableListWithSearch[index])"
                      class="selection-comment"
                      :title="selectionComment(tableListWithSearch[index])"
                    >
                      {{ selectionComment(tableListWithSearch[index]) }}
                    </span>
                  </el-checkbox>
                </div>
              </template>
            </FixedSizeList>
          </el-checkbox-group>
        </div>
      </div>
    </div>
    <div class="draw-foot">
      <el-button secondary @click="close">{{ t('common.cancel') }}</el-button>
      <el-button v-show="form.type !== 'excel' && !isDataTable" secondary @click="check">
        {{ t('ds.check') }}
      </el-button>
      <el-button v-show="activeStep !== 0 && isCreate" secondary @click="preview">
        {{ t('ds.previous') }}
      </el-button>
      <el-button v-show="activeStep === 1 && isCreate" type="primary" @click="next(dsFormRef)">
        {{ t('common.next') }}
      </el-button>
      <el-button v-show="activeStep === 2 || !isCreate" type="primary" @click="save(dsFormRef)">
        {{ t('common.save') }}
      </el-button>
    </div>
  </div>
  <ExcelDetailDialog ref="excelDetailDialogRef" @finish="saveExcel" />
</template>

<style lang="less" scoped>
.model-form {
  width: calc(100% - 280px);
  position: absolute;
  right: 0;
  top: 56px;
  height: 100%;
  padding-bottom: 120px;
  overflow-y: auto;
  .model-name {
    height: 56px;
    width: 100%;
    padding-left: 24px;
    border-bottom: 1px solid #1f232926;
    font-weight: 500;
    font-size: 16px;
    line-height: 24px;
    display: flex;
    align-items: center;
  }

  .form-content {
    width: 800px;
    margin: 0 auto;
    padding-top: 24px;

    .upload-user {
      height: 32px;
      .ed-upload {
        width: 100% !important;
      }
    }

    .not_exceed {
      font-weight: 400;
      font-size: 14px;
      line-height: 22px;
      color: #8f959e;
      display: inline-block;
      width: 100%;
    }

    .pdf-card {
      width: 100%;
      height: 58px;
      display: flex;
      align-items: center;
      padding: 0 16px 0 12px;
      border: 1px solid #dee0e3;
      border-radius: 6px;

      .file-name {
        margin-left: 8px;
        .name {
          font-weight: 400;
          font-size: 14px;
          line-height: 22px;
        }

        .size {
          font-weight: 400;
          font-size: 12px;
          line-height: 20px;
          color: #8f959e;
        }
      }

      .ed-icon {
        position: relative;
        cursor: pointer;
        color: #646a73;

        &::after {
          content: '';
          background-color: #1f23291a;
          position: absolute;
          border-radius: 6px;
          width: 24px;
          height: 24px;
          transform: translate(-50%, -50%);
          top: 50%;
          left: 50%;
          display: none;
        }

        &:hover {
          &::after {
            display: block;
          }
        }
      }
    }

    .ed-form-item--default {
      margin-bottom: 16px;

      &.is-error {
        margin-bottom: 40px;
      }
    }
  }

  :deep(.draw-foot) {
    position: fixed;
    bottom: 0;
    right: 0;
    width: calc(100% - 280px);
    height: 64px;
    display: flex;
    align-items: center;
    justify-content: flex-end;
    border-top: 1px solid #1f232926;
    padding-right: 24px;
    background-color: #fff;
    z-index: 10;
  }

  &.edit-form {
    width: 100%;

    :deep(.draw-foot) {
      width: 100%;
    }
  }
  .select-data_table {
    padding-bottom: 24px;
    .title {
      font-weight: 500;
      font-size: 16px;
      line-height: 24px;
      margin: 0 0 16px 0;
    }
    .container {
      border: 1px solid #dee0e3;
      border-radius: 6px;
      overflow: hidden;

      .select-all {
        background: #f5f6f7;
        height: 40px;
        padding-left: 12px;
        display: flex;
        align-items: center;
        border-bottom: 1px solid #dee0e3;
      }

      :deep(.ed-checkbox__label) {
        display: inline-flex;
        align-items: center;
      }

      .selection-comment {
        margin-left: 12px;
        color: #646a73;
        overflow: hidden;
        white-space: nowrap;
        text-overflow: ellipsis;
      }

      :deep(.ed-vl__window) {
        scrollbar-width: none;
      }
    }
  }
}

.schema-label {
  ::v-deep(.ed-form-item__label) {
    display: flex !important;
    justify-content: space-between;
    padding-right: 0;

    &::after {
      display: none;
    }

    .name {
      .required::after {
        content: '*';
        color: #f54a45;
        margin-left: 2px;
      }
    }
  }
}
</style>

<style scoped>
.authentication-select {
  width: 100%;
}

.kerberos-file-status {
  margin-left: 12px;
}

.kerberos-credentials-hint {
  margin-bottom: 20px;
  padding: 12px 16px;
}

.ssl-skip-verify-warning {
  width: 100%;
  margin-top: 4px;
  color: var(--el-color-warning);
  font-size: 12px;
  line-height: 1.4;
}
</style>
