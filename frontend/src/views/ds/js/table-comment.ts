type TableComment = {
  custom_comment?: string | null
  table_comment?: string | null
}

export function tableCommentText(type: string, table: TableComment): string {
  if (type === 'impala' && !table.custom_comment?.trim()) return table.table_comment || ''
  return table.custom_comment || ''
}
