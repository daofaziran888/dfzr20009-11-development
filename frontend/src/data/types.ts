/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: unknown
}

/** 一个模块里需要额外弹出的联合考评动作表单。 */
export type ActionForm = {
  action: string
  label: string
  fields: { key: string; label: string; placeholder?: string; type?: 'text' | 'number' | 'datetime' }[]
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  forms?: ActionForm[]
  credential?: boolean
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

/** 联合考评凭据视图：服务端受理的实际签字与缺项。 */
export type CredentialView = {
  exists?: boolean
  完整?: boolean
  有效?: boolean
  缺项?: string[]
  可保留原案?: boolean
  实操分?: Record<string, unknown> | null
  平时分?: Record<string, unknown> | null
  受理签字?: Record<string, unknown>[]
  已消费凭据?: Record<string, unknown> | null
  [key: string]: unknown
}
