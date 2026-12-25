import mysql_ds from '@/assets/datasource/icon_mysql.png'
import excel from '@/assets/datasource/icon_excel.png'
import oracle from '@/assets/datasource/icon_oracle.png'
import pg from '@/assets/datasource/icon_PostgreSQL.png'
import sqlServer from '@/assets/datasource/icon_SQL_Server.png'
import ck from '@/assets/datasource/icon_ck.png'
import dm from '@/assets/datasource/icon_dm.png'
import doris from '@/assets/datasource/icon_doris.png'
import redshift from '@/assets/datasource/icon_redshift.png'
import es from '@/assets/datasource/icon_es.png'
import kingbase from '@/assets/datasource/icon_kingbase.png'
import starrocks from '@/assets/datasource/icon_starrocks.png'
import hive_icon from '@/assets/datasource/icon_hive.png'
import impala_icon from '@/assets/datasource/impala-ds.png'
import { i18n } from '@/i18n'

const t = i18n.global.t
export const dsType = [
  { label: t('ds.local_excelcsv'), value: 'excel' },
  { label: 'MySQL', value: 'mysql', supportedVersion: '5.6+' },
  { label: 'Oracle', value: 'oracle', supportedVersion: '12+' },
  { label: 'PostgreSQL', value: 'pg', supportedVersion: '9.6+' },
  { label: 'SQL Server', value: 'sqlServer', supportedVersion: '2012+' },
  { label: 'ClickHouse', value: 'ck' },
  { label: '达梦', value: 'dm' },
  { label: 'Apache Doris', value: 'doris' },
  { label: 'AWS Redshift', value: 'redshift' },
  { label: 'Elasticsearch', value: 'es', supportedVersion: '7+' },
  { label: 'Kingbase', value: 'kingbase' },
  { label: 'StarRocks', value: 'starrocks' },
  { label: 'Apache Hive', value: 'hive' },
  { label: 'Apache Impala', value: 'impala' },
]

export const getSupportedVersion = (type: string) =>
  dsType.find((item) => item.value === type)?.supportedVersion

export const dsTypeWithImg = [
  { name: t('ds.local_excelcsv'), type: 'excel', img: excel },
  { name: 'MySQL', type: 'mysql', img: mysql_ds },
  { name: 'Oracle', type: 'oracle', img: oracle },
  { name: 'PostgreSQL', type: 'pg', img: pg },
  { name: 'SQL Server', type: 'sqlServer', img: sqlServer },
  { name: 'ClickHouse', type: 'ck', img: ck },
  { name: '达梦', type: 'dm', img: dm },
  { name: 'Apache Doris', type: 'doris', img: doris },
  { name: 'AWS Redshift', type: 'redshift', img: redshift },
  { name: 'Elasticsearch', type: 'es', img: es },
  { name: 'Kingbase', type: 'kingbase', img: kingbase },
  { name: 'StarRocks', type: 'starrocks', img: starrocks },
  { name: 'Apache Hive', type: 'hive', img: hive_icon },
  { name: 'Apache Impala', type: 'impala', img: impala_icon },
]

export const haveSchema = ['sqlServer', 'pg', 'oracle', 'dm', 'redshift', 'kingbase']
