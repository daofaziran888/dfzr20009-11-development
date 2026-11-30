<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div><h2>{{ meta.name }}</h2><p class="page-desc">{{ meta.desc }}</p></div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">登记{{ meta.entity }}</button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">导出{{ meta.name }}清单</button>
      </div>
    </header>
    <div v-if="crossModules.length" class="cross-nav">
      <span class="cross-nav-label">关联模块：</span>
      <RouterLink v-for="cm in crossModules" :key="cm.key" :to="`/${cm.key}`" class="cross-nav-link">{{ cm.label }}</RouterLink>
    </div>
    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span><strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>
    <p class="status-legend"><span v-for="item in statusSummary" :key="item.status" class="legend-item">{{ item.status }}：{{ item.count }}</span></p>
    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item"><span>{{ field }}</span><input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" /></label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>
    <div class="table-scroll"><table class="data-table">
      <thead><tr>
        <th v-for="column in meta.fields" :key="column">{{ column }}</th>
        <th>当前状态</th><th v-if="linkedStatusCol">关联状态</th><th>可执行动作</th>
      </tr></thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">
            <template v-if="isCrossRef(column) && row[crossRefIdField(column)]">
              <RouterLink :to="`/${crossRefTarget(column)}`" class="cross-ref-link">{{ row[column] ?? '—' }}</RouterLink>
            </template>
            <template v-else>{{ row[column] ?? '—' }}</template>
          </td>
          <td><span class="status-badge" :class="statusClass(String(row.status))">{{ row.status }}</span></td>
          <td v-if="linkedStatusCol">
            <span v-if="linkedStatusText(row)" class="status-badge" :class="statusClass(linkedStatusText(row) || '')">{{ linkedStatusText(row) }}</span>
            <span v-else class="no-link-status">—</span>
          </td>
          <td class="row-actions">
            <button v-for="action in meta.actions" :key="action" class="link" type="button" :data-testid="`action-${row.id}-${action}`" @click="runAction(action, row)">{{ action }}</button>
            <button v-for="form in meta.forms ?? []" :key="form.action" class="link" type="button" :data-testid="`action-${row.id}-${form.action}`" @click="openActionForm(form, row)">{{ form.label }}</button>
            <button v-if="meta.credential" class="link" type="button" :data-testid="`credential-${row.id}`" @click="viewCredential(row)">查看凭据</button>
          </td>
        </tr>
        <tr v-if="!rows.length"><td :colspan="meta.fields.length + (linkedStatusCol ? 3 : 2)" class="empty-state">暂无{{ meta.name }}数据，可先登记{{ meta.entity }}</td></tr>
      </tbody>
    </table></div>
    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field"><span>{{ field }}</span>
          <select v-if="isCrossRef(field) && crossRefOptions(field).length" v-model="createValues[field]" :data-testid="`create-${field}`">
            <option value="">— 请选择 —</option>
            <option v-for="opt in crossRefOptions(field)" :key="opt.id" :value="opt.label">{{ opt.label }}（ID:{{ opt.id }}）</option>
          </select>
          <input v-else v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <input v-if="crossRefIdFieldValue" type="hidden" v-model="createValues[crossRefIdFieldValue]" />
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">{{ creating ? '提交中…' : '确认登记' }}</button>
        </div>
      </form>
    </div>
    <div v-if="showCredential" class="modal-backdrop" data-testid="credential-modal">
      <div class="modal credential-modal">
        <h3>{{ credentialTitle }}</h3>
        <p v-if="credentialError" class="error-text" role="alert">{{ credentialError }}</p>
        <template v-else-if="credentialData">
          <p class="credential-summary">
            <span :class="['status-badge', credentialData.完整 ? 'status-confirmed' : 'status-pending']">
              {{ credentialData.exists === false ? '尚未建立凭据' : credentialData.完整 ? '两部分签字齐全' : '签字缺项' }}
            </span>
            <span v-if="credentialData.有效 === false" class="status-badge status-withdrawn">当前无效</span>
          </p>
          <dl v-if="credentialData.缺项 && credentialData.缺项.length" class="credential-missing">
            <dt>缺项</dt>
            <dd v-for="item in credentialData.缺项" :key="item">{{ item }}</dd>
          </dl>
          <table class="data-table credential-table">
            <thead><tr><th>部分</th><th>签字归属</th><th>签字人</th><th>分数</th><th>签字时间</th><th>状态</th></tr></thead>
            <tbody>
              <tr v-for="part in credentialParts" :key="part.label">
                <td>{{ part.label }}</td>
                <td>{{ part.value?.签字归属 ?? '—' }}</td>
                <td>{{ part.value?.签字人 ?? '—' }}</td>
                <td>{{ part.value?.分数 ?? '—' }}</td>
                <td>{{ part.value?.发生时间 ?? '—' }}</td>
                <td>{{ part.value?.授权状态 ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
          <h4>服务端受理的实际签字</h4>
          <table class="data-table credential-table">
            <thead><tr><th>签单</th><th>部分</th><th>签字人</th><th>分数</th><th>状态</th><th>决定</th></tr></thead>
            <tbody>
              <tr v-for="sheet in credentialSheets" :key="String(sheet.签单ID)">
                <td>{{ sheet.签单ID }}</td><td>{{ sheet.部分 }}</td><td>{{ sheet.签字人 }}</td>
                <td>{{ sheet.分数 }}</td><td>{{ sheet.status ?? '—' }}</td><td>{{ sheet.决定 ?? '—' }}</td>
              </tr>
              <tr v-if="!credentialSheets.length"><td colspan="6" class="empty-state">还没有受理的签字</td></tr>
            </tbody>
          </table>
          <p v-if="credentialData.可保留原案" class="credential-note">凭据缺项，原申报已保留，可在补签后继续办理。</p>
        </template>
        <p v-else>正在读取凭据…</p>
        <div class="page-actions">
          <button class="btn" type="button" data-testid="credential-close" @click="showCredential = false">关闭</button>
        </div>
      </div>
    </div>
    <div v-if="actionForm" class="modal-backdrop" data-testid="action-form-modal">
      <form class="modal" @submit.prevent="submitActionForm">
        <h3>{{ actionForm.form.label }}（记录 {{ actionForm.row.id }}）</h3>
        <p class="page-desc">{{ actionForm.row['考核项目'] ?? actionForm.row['申报级别'] ?? '' }} · {{ actionForm.row['参评学员'] ?? '' }}</p>
        <label v-for="field in actionForm.form.fields" :key="field.key" class="create-field">
          <span>{{ field.label }}</span>
          <input
            v-model="actionForm.values[field.key]"
            :type="field.type === 'number' ? 'number' : 'text'"
            :step="field.type === 'number' ? 'any' : undefined"
            :placeholder="field.placeholder"
            :data-testid="`form-${field.key}`"
          />
        </label>
        <p v-if="actionError" class="error-text" role="alert">{{ actionError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="actionForm = null">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-action-form" :disabled="submittingAction">{{ submittingAction ? '提交中…' : '提交' }}</button>
        </div>
      </form>
    </div>
    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
      <span v-else-if="noticeMessage" class="notice-text">{{ noticeMessage }}</span>
    </footer>
  </section>
</template>
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { createEntry, downloadEntries, fetchCredential, listEntries, moduleMeta, runAction as applyAction } from '@/api/backend-service'
import type { ActionForm, CredentialView, EntryRow } from '@/data/types'
const CROSS_REF_MAP: Record<string, { field: string; idField: string; targetModule: string }[]> = {
  workshop:[],lineage:[{field:'师承关系',idField:'workshop_id',targetModule:'workshop'}],technique:[],
  apprentice:[{field:'指导师傅',idField:'lineage_id',targetModule:'lineage'},{field:'所学技艺',idField:'technique_id',targetModule:'technique'}],
  artifact:[{field:'所用技法',idField:'technique_id',targetModule:'technique'}],exhibition:[{field:'参展作品',idField:'artifact_id',targetModule:'artifact'}],
  review:[{field:'技艺类别',idField:'apprentice_id',targetModule:'apprentice'}],funding:[],training:[{field:'课程名称',idField:'funding_id',targetModule:'funding'}],
  assessment:[{field:'参评学员',idField:'apprentice_id',targetModule:'apprentice'}],media:[],archive:[],exchange:[],comparison:[],
  material:[],tool_maintenance:[],publish:[{field:'成果类型',idField:'artifact_id',targetModule:'artifact'}],community:[],
}
const CROSS_MODULE_LINKS: Record<string, { key: string; label: string }[]> = {
  workshop:[{key:'lineage',label:'谱系脉络'}],lineage:[{key:'workshop',label:'工坊名录'},{key:'apprentice',label:'授徒记录'}],
  technique:[{key:'artifact',label:'作品收录'},{key:'apprentice',label:'授徒记录'}],
  apprentice:[{key:'lineage',label:'谱系脉络'},{key:'technique',label:'技艺步骤'},{key:'assessment',label:'考核评估'},{key:'review',label:'评级申报'}],
  artifact:[{key:'technique',label:'技艺步骤'},{key:'exhibition',label:'展览排期'},{key:'publish',label:'成果发布'}],
  exhibition:[{key:'artifact',label:'作品收录'}],review:[{key:'apprentice',label:'授徒记录'},{key:'assessment',label:'考核评估'}],
  funding:[{key:'training',label:'培训课程'}],training:[{key:'funding',label:'传承经费'}],
  assessment:[{key:'apprentice',label:'授徒记录'},{key:'review',label:'评级申报'}],
  media:[],archive:[],exchange:[],comparison:[],material:[{key:'tool_maintenance',label:'工具养护'}],
  tool_maintenance:[{key:'material',label:'原料采购'}],publish:[{key:'artifact',label:'作品收录'}],community:[],
}
const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const noticeMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const crossRefCache = ref<Record<string, { id: number; label: string }[]>>({})
const linkedStatusCache = ref<Record<string, Record<number, string>>>({})
const crossRefs = computed(() => CROSS_REF_MAP[props.moduleKey] ?? [])
const crossModules = computed(() => CROSS_MODULE_LINKS[props.moduleKey] ?? [])
const linkedStatusCol = computed(() => crossRefs.value.length > 0)
function crossRefIdField(displayField: string): string { const r = crossRefs.value.find((r) => r.field === displayField); return r?.idField ?? '' }
function crossRefTarget(displayField: string): string { const r = crossRefs.value.find((r) => r.field === displayField); return r?.targetModule ?? '' }
function isCrossRef(field: string): boolean { return crossRefs.value.some((r) => r.field === field) }
function crossRefOptions(field: string): { id: number; label: string }[] { return crossRefCache.value[field] ?? [] }
function linkedStatusText(row: EntryRow): string | null {
  for (const ref of crossRefs.value) { const sid = linkedStatusCache.value[ref.targetModule]; if (sid && row[ref.idField] !== undefined) { const rid = Number(row[ref.idField]); if (!isNaN(rid) && sid[rid]) return sid[rid] } }
  return null
}
function statusClass(status: string): string {
  const m: Record<string,string> = {'已确认':'status-confirmed','已通过':'status-confirmed','待确认':'status-pending','已撤回':'status-withdrawn','草稿':'status-draft','不合格':'status-fail','未通过':'status-fail'}
  return m[status] ?? ''
}
async function fetchLinkedStatuses(moduleKey: string): Promise<Record<number, string>> {
  try { const payload = await listEntries(moduleKey, {}); const r: Record<number, string> = {}; for (const item of payload.items) r[Number(item.id)] = String(item.status ?? ''); return r } catch { return {} }
}
async function fetchCrossRefOptions(moduleKey: string): Promise<{ id: number; label: string }[]> {
  try { const payload = await listEntries(moduleKey, {}); return payload.items.map((item: any) => ({ id: Number(item.id), label: String(item['作品名称'] ?? item['工坊名称'] ?? item['课程名称'] ?? item['工序名称'] ?? item['学员姓名'] ?? item['师承关系'] ?? item['拨款来源'] ?? `记录${item.id}`) })) } catch { return [] }
}
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  { label: meta.metrics[2], value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length },
])
const statusSummary = computed(() => meta.statuses.map((status) => ({ status, count: rows.value.filter((row) => String(row.status) === status).length })))
const crossRefIdFieldValue = computed(() => { const r = crossRefs.value[0]; return r?.idField ?? '' })
function resetFilters() { filters.value = {}; void reload() }
async function exportRows() { errorMessage.value = ''; try { await downloadEntries(meta.key, filters.value) } catch (error) { errorMessage.value = error instanceof Error ? error.message : '导出失败' } }
function openCreate() { createValues.value = Object.fromEntries(meta.fields.map((field) => [field, ''])); errorMessage.value = ''; showCreate.value = true }
async function submitCreate() { creating.value = true; errorMessage.value = ''; try { const result = await createEntry(meta.key, createValues.value); if (!result.ok) throw new Error(result.message); showCreate.value = false; await reload() } catch (error) { errorMessage.value = error instanceof Error ? error.message : '登记失败' } finally { creating.value = false } }
async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''; noticeMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    await reload()
  } catch (error) { errorMessage.value = error instanceof Error ? error.message : '操作失败' }
}

// ---- 联合考评：动作表单与凭据查看 ----
const actionForm = ref<{ form: ActionForm; row: EntryRow; values: Record<string, string> } | null>(null)
const actionError = ref('')
const submittingAction = ref(false)
const showCredential = ref(false)
const credentialRow = ref<EntryRow | null>(null)
const credentialData = ref<CredentialView | null>(null)
const credentialError = ref('')
const credentialParts = computed(() => [
  { label: '实操分', value: credentialData.value?.实操分 ?? null },
  { label: '平时分', value: credentialData.value?.平时分 ?? null },
])
const credentialSheets = computed(() => credentialData.value?.受理签字 ?? [])
const credentialTitle = computed(() => `联合考评凭据（记录 ${credentialRow.value?.id ?? ''}）`)
function openActionForm(form: ActionForm, row: EntryRow) {
  actionError.value = ''
  actionForm.value = { form, row, values: Object.fromEntries(form.fields.map((field) => [field.key, ''])) }
}
async function submitActionForm() {
  if (!actionForm.value) return
  submittingAction.value = true; actionError.value = ''
  try {
    const values: Record<string, string> = {}
    for (const [key, value] of Object.entries(actionForm.value.values)) {
      if (String(value).trim() !== '') values[key] = String(value).trim()
    }
    const result = await applyAction(meta.key, Number(actionForm.value.row.id), actionForm.value.form.action, values)
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    actionForm.value = null
    await reload()
  } catch (error) {
    actionError.value = error instanceof Error ? error.message : '操作失败'
  } finally { submittingAction.value = false }
}
async function viewCredential(row: EntryRow) {
  credentialRow.value = row
  credentialData.value = null
  credentialError.value = ''
  showCredential.value = true
  const result = await fetchCredential(meta.key, Number(row.id))
  credentialData.value = result.data
  if (!result.ok) credentialError.value = result.message
}
let requestNumber = 0
async function reload() {
  const current = ++requestNumber; errorMessage.value = ''
  try { const payload = await listEntries(meta.key, filters.value); if (current !== requestNumber) return; rows.value = payload.items; total.value = payload.total } catch (error) { if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败' }
  const seen = new Set<string>()
  for (const ref of crossRefs.value) { if (!seen.has(ref.targetModule)) { seen.add(ref.targetModule); linkedStatusCache.value[ref.targetModule] = await fetchLinkedStatuses(ref.targetModule) } }
  for (const ref of crossRefs.value) { if (!crossRefCache.value[ref.field]) { crossRefCache.value[ref.field] = await fetchCrossRefOptions(ref.targetModule) } }
}
onMounted(reload)
</script>
<style scoped>
.cross-nav{display:flex;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--color-border,#e0e0e0);margin-bottom:12px;flex-wrap:wrap}
.cross-nav-label{font-size:.85rem;color:var(--color-text-secondary,#666)}
.cross-nav-link{padding:2px 10px;font-size:.82rem;border:1px solid var(--color-primary,#4a90d9);border-radius:12px;color:var(--color-primary,#4a90d9);text-decoration:none;background:var(--color-bg-subtle,#f5f8fc)}
.cross-nav-link:hover{background:var(--color-primary,#4a90d9);color:#fff}
.cross-ref-link{color:var(--color-primary,#4a90d9);text-decoration:none;border-bottom:1px dashed var(--color-primary,#4a90d9)}
.cross-ref-link:hover{color:var(--color-primary-dark,#357abd)}
.status-badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:.8rem;font-weight:500}
.status-confirmed{background:#e6f7e6;color:#2e7d32}
.status-pending{background:#fff3e0;color:#e65100}
.status-withdrawn{background:#fce4ec;color:#c62828}
.status-draft{background:#e3f2fd;color:#1565c0}
.status-fail{background:#ffebee;color:#b71c1c}
.no-link-status{color:var(--color-text-disabled,#ccc)}
.notice-text{color:#2e7d32}
.credential-modal{width:min(760px,100%)}
.credential-summary{display:flex;gap:8px;align-items:center;margin:8px 0}
.credential-missing{margin:8px 0 12px;padding:10px 12px;background:#fff8e1;border:1px solid #f0d58c;border-radius:8px;font-size:13px}
.credential-missing dt{font-weight:600;margin-bottom:4px}
.credential-missing dd{margin:2px 0 0 0}
.credential-table{margin:8px 0 14px}
.credential-note{font-size:13px;color:#8a5a00;background:#fff8e1;padding:8px 10px;border-radius:6px}
h4{margin:16px 0 4px;font-size:14px}
</style>