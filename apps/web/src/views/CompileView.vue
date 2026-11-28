<script setup lang="ts">
/** RUN-020 WP7：自然语言 → 测试用例编译工作台。
 *
 * 全部数据来自真实 API：
 * - `/intents`（需求列表）/ `POST /intents`（新建需求）
 * - `POST /intents/{id}/compile-draft`（解析 + 草稿 + 待确认问题）
 * - `POST /intents/{id}/compile`（候选 + 真实回放 ×2 + 进入审核队列）
 * - `GET /system/ai/summary`（AI 运行态：成本/错误率/三态分布）
 *
 * 不展示静态假数据；加载/空/失败/权限不足均有独立状态。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, api } from '../api'
import { authState, can } from '../auth'
import AsyncBlock from '../components/AsyncBlock.vue'
import PageHeader from '../components/PageHeader.vue'
import StatusBadge from '../components/StatusBadge.vue'
import { notify, notifyError } from '../toast'
import type { Intent } from '../types'

interface Span { kind: string; text: string; span: number[]; confidence: string; basis: string }
interface Question { code: string; question: string; options: string[]; blocking: boolean; detail: string }
interface Step { step_id: string; action: string; target?: { strategy: string; value: string } | null; value?: string | null; description?: string }
interface Assertion { assertion_id: string; description: string; kind: string; expected: Record<string, unknown>; oracle_id?: string | null }
interface OracleCandidate { assertion_id: string; expected_behavior: string; approved_by_agent: boolean; source: string }
interface Draft {
  intent_id?: string
  requirement: {
    scenario: string; page_id: string | null; page_label: string; object_name: string
    negative: boolean; expects_success: boolean; items: Span[]; unknowns: Span[]
  }
  steps: Step[]
  assertions: Assertion[]
  oracle_candidates: OracleCandidate[]
  questions: { blocking: boolean; blocking_codes: string[]; questions: Question[] }
  blocking: boolean
  provenance: string
  profile_ref: string
  warnings: string[]
  data_bindings: Record<string, string>
  llm_meta: Record<string, unknown>
  executable: string
  execution: Record<string, unknown>
  candidate?: { testcase_id: string; version: number; review_status: string } | null
}
interface CompileResult {
  intent_id: string
  status: string
  testcase: { testcase_id: string; version: number; review_status: string }
  executable: string
  execution: { runs?: { run_id: string; execution_status: string }[]; reasons?: string[] }
  provenance: string
  warnings: string[]
  questions: Draft['questions']
}
interface AISummary {
  data_available: boolean
  calls: number
  error_rate: number | null
  estimated_cost_usd: number | null
  provenance_breakdown?: Record<string, number>
  configured_provider?: string
  note?: string
}

const router = useRouter()
const intents = ref<Intent[]>([])
const selectedId = ref('')
const requirement = ref('')
const newTitle = ref('')
const loading = ref(true)
const error = ref('')
const busy = ref('')
const draft = ref<Draft | null>(null)
const compiled = ref<CompileResult | null>(null)
const blocked = ref<Draft['questions'] | null>(null)
const executionFailure = ref<CompileResult['execution'] | null>(null)
const answers = ref<Record<string, string>>({})
const ai = ref<AISummary | null>(null)
const aiError = ref('')

const allowed = (action: string): boolean =>
  authState.status?.auth_enabled === false || can(action)

const provenanceTone = computed(() => {
  const p = draft.value?.provenance ?? ''
  if (p === 'REAL_PROVIDER') return 'pass'
  if (p === 'FAKE_PROVIDER') return 'warn'
  return 'neutral'
})

async function load() {
  loading.value = true
  try {
    intents.value = await api.get<Intent[]>('/intents')
    if (!selectedId.value && intents.value.length) selectIntent(intents.value[0])
    error.value = ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
  try {
    ai.value = await api.get<AISummary>('/system/ai/summary')
  } catch (e) {
    aiError.value = e instanceof ApiError && e.status === 403
      ? '无权限查看 AI 运行摘要（需要 system.observe）'
      : e instanceof Error ? e.message : String(e)
  }
}

function selectIntent(intent: Intent) {
  selectedId.value = intent.intent_id
  requirement.value = intent.description || intent.title
  newTitle.value = intent.title
  draft.value = null
  compiled.value = null
  blocked.value = null
  executionFailure.value = null
  answers.value = {}
}

async function createIntent() {
  if (!newTitle.value.trim() || !requirement.value.trim()) {
    notify('请填写标题与需求描述')
    return
  }
  busy.value = 'create'
  try {
    const created = await api.post<Intent>('/intents', {
      title: newTitle.value.trim(),
      description: requirement.value.trim(),
      owner: 'qa-team',
    })
    notify('需求已创建：' + created.intent_id)
    await load()
    selectedId.value = created.intent_id
    newTitle.value = created.title
  } catch (e) {
    notifyError(e)
  } finally {
    busy.value = ''
  }
}

async function analyze() {
  if (!selectedId.value) {
    notify('请先选择或创建一条需求')
    return
  }
  busy.value = 'draft'
  compiled.value = null
  blocked.value = null
  executionFailure.value = null
  try {
    draft.value = await api.post<Draft>(`/intents/${selectedId.value}/compile-draft`, {
      requirement: requirement.value,
    })
  } catch (e) {
    notifyError(e)
  } finally {
    busy.value = ''
  }
}

async function compile() {
  if (!selectedId.value) {
    notify('请先选择或创建一条需求')
    return
  }
  busy.value = 'compile'
  blocked.value = null
  executionFailure.value = null
  try {
    const result = await api.post<CompileResult>(`/intents/${selectedId.value}/compile`, {
      requirement: requirement.value,
      answers: Object.keys(answers.value).length ? answers.value : undefined,
      verify: true,
    })
    compiled.value = result
    notify(`候选已生成并通过真实回放（${result.testcase.testcase_id} v${result.testcase.version}）`)
  } catch (e) {
    if (e instanceof ApiError && e.code === 'COMPILE_BLOCKED_BY_AMBIGUITY') {
      blocked.value =
        (e.detail.questions as Draft['questions'] | undefined) ??
        { blocking: true, blocking_codes: [e.code], questions: [] }
      notify('需要先回答阻断问题，未生成候选')
    } else if (e instanceof ApiError && e.code === 'PRECONDITION_FAILED') {
      executionFailure.value = { reasons: [e.message] }
      notify('真实回放未通过，候选未进入审核队列')
    } else {
      notifyError(e)
    }
  } finally {
    busy.value = ''
  }
}

function openTestcase() {
  if (compiled.value) router.push(`/testcases/${compiled.value.testcase.testcase_id}`)
}

onMounted(load)
</script>

<template>
  <PageHeader title="智能编译" sub="自然语言需求 → 需求解析 → 候选步骤/断言 → 真实回放 → 审核队列">
    <template #actions>
      <button class="ghost" :disabled="loading" @click="load">刷新</button>
      <button
        v-if="allowed('testcase.create')"
        class="primary" :disabled="busy !== '' || !selectedId"
        @click="compile"
      >
        {{ busy === 'compile' ? '真实回放中…' : '生成候选并验证' }}
      </button>
    </template>
  </PageHeader>

  <div class="grid c3">
    <section class="card" style="grid-column: span 2">
      <div class="card-head">
        <h2>需求</h2>
        <div class="actions">
          <select v-model="selectedId" aria-label="选择需求" @change="draft = null">
            <option value="">— 选择已有需求 —</option>
            <option v-for="i in intents" :key="i.intent_id" :value="i.intent_id">
              {{ i.title }}（{{ i.status }}）
            </option>
          </select>
        </div>
      </div>
      <div class="card-body">
        <AsyncBlock :loading="loading" :error="error" :empty="false">
          <label class="field">
            <span class="kvt">需求标题（新建时使用）</span>
            <input v-model="newTitle" maxlength="200" placeholder="例如：用户登录成功" />
          </label>
          <label class="field mt">
            <span class="kvt">自然语言需求</span>
            <textarea
              v-model="requirement" rows="5" maxlength="2000"
              placeholder="例如：用户登录成功。 / 错误密码时显示错误提示。 / 用户可以创建项目。"
            />
          </label>
          <div class="toolbar mt">
            <button  :disabled="busy !== '' || !requirement.trim()" @click="analyze">
              {{ busy === 'draft' ? '解析中…' : 'AI 解析需求' }}
            </button>
            <button
              v-if="allowed('testcase.create')"
               :disabled="busy !== '' || !requirement.trim()"
              @click="createIntent"
            >
              {{ busy === 'create' ? '创建中…' : '保存为新需求' }}
            </button>
            <span class="muted small">候选必须先通过真实浏览器回放 ×2 才进入审核队列</span>
          </div>
        </AsyncBlock>
      </div>
    </section>

    <section class="card">
      <div class="card-head"><h2>AI 运行态</h2></div>
      <div class="card-body">
        <p v-if="aiError" class="muted small">{{ aiError }}</p>
        <template v-else-if="ai">
          <dl class="kv">
            <dt>Provider</dt><dd class="mono">{{ ai.configured_provider || 'none' }}</dd>
            <dt>今日调用</dt><dd class="mono">{{ ai.calls }}</dd>
            <dt>错误率</dt>
            <dd class="mono">{{ ai.error_rate == null ? 'NOT_MEASURED' : (ai.error_rate * 100).toFixed(1) + '%' }}</dd>
            <dt>估算成本</dt>
            <dd class="mono">{{ ai.estimated_cost_usd == null ? 'NOT_MEASURED' : '$' + ai.estimated_cost_usd.toFixed(6) }}</dd>
            <dt>三态分布</dt>
            <dd class="mono">
              {{ Object.entries(ai.provenance_breakdown || {}).map(([k, v]) => `${k}=${v}`).join(' · ') || '—' }}
            </dd>
          </dl>
          <p class="muted small" style="margin-top: 8px">{{ ai.note }}</p>
        </template>
        <p v-else class="muted small">加载中…</p>
      </div>
    </section>
  </div>

  <AsyncBlock
    class="mt" :loading="false" :error="''"
    :empty="!draft && !blocked && !executionFailure"
    empty-text="输入需求后点击「AI 解析需求」"
  >
    <section v-if="blocked" class="card mt">
      <div class="card-head">
        <h2>阻断问题</h2>
        <div class="actions"><StatusBadge value="BLOCKED" /></div>
      </div>
      <div class="card-body">
        <p class="muted small">候选未生成。请回答阻断问题或调整需求后重试。</p>
        <div v-for="q in blocked.questions" :key="q.code" class="question">
          <div class="chip-row">
            <span class="badge fail">{{ q.code }}</span>
            <strong>{{ q.question }}</strong>
          </div>
          <p v-if="q.detail" class="muted small">{{ q.detail }}</p>
          <div class="toolbar">
            <input
              v-if="q.code === 'MISSING_EXPECTED_RESULT'"
              v-model="answers[q.code]" placeholder="补充预期结果（例如：项目列表）"
            />
            <span v-else class="muted small">选项：{{ q.options.join(' / ') }}</span>
          </div>
        </div>
        <button
          v-if="allowed('testcase.create')" class="btn primary mt"
          :disabled="busy !== ''" @click="compile"
        >
          应用回答并重试
        </button>
      </div>
    </section>

    <section v-if="executionFailure" class="card mt">
      <div class="card-head"><h2>真实回放失败</h2><div class="actions"><StatusBadge value="FAILED" /></div></div>
      <div class="card-body">
        <ul class="muted small">
          <li v-for="(r, idx) in executionFailure.reasons || []" :key="idx">{{ r }}</li>
        </ul>
        <p class="muted small">候选停留在 DRAFT，不可审核；先修复页面/步骤再重试。</p>
      </div>
    </section>

    <template v-if="draft">
      <div class="grid c2 mt">
        <section class="card">
          <div class="card-head">
            <h2>需求解析</h2>
            <div class="actions">
              <span class="badge" :class="provenanceTone">{{ draft.provenance }}</span>
              <span class="badge neutral">{{ draft.requirement.scenario }}</span>
            </div>
          </div>
          <div class="card-body">
            <dl class="kv">
              <dt>页面</dt><dd class="mono">{{ draft.requirement.page_id || '—' }} · {{ draft.requirement.page_label || '—' }}</dd>
              <dt>业务对象</dt><dd class="mono">{{ draft.requirement.object_name }}</dd>
              <dt>正/负向</dt><dd class="mono">{{ draft.requirement.negative ? '负向' : '正向' }}</dd>
              <dt>画像版本</dt><dd class="mono">{{ draft.profile_ref }}</dd>
              <dt>编译器</dt><dd class="mono">{{ String(draft.llm_meta.mode || 'rule_only') }}</dd>
            </dl>
            <div class="section-title mt">抽取条目（带来源与置信度）</div>
            <div class="chip-row">
              <span
                v-for="(item, idx) in draft.requirement.items" :key="idx"
                class="badge" :class="item.confidence === 'confirmed' ? 'info' : item.confidence === 'inferred' ? 'neutral' : 'warn'"
                :title="item.basis"
              >
                {{ item.kind }}：{{ item.text }}
              </span>
            </div>
            <p v-if="!draft.requirement.items.length" class="muted small">未抽取到条目</p>
          </div>
        </section>

        <section class="card">
          <div class="card-head"><h2>待确认 / 警告</h2></div>
          <div class="card-body">
            <div v-if="draft.questions.questions.length" class="chip-row">
              <span
                v-for="q in draft.questions.questions" :key="q.code"
                class="badge" :class="q.blocking ? 'fail' : 'warn'"
              >{{ q.code }}</span>
            </div>
            <p v-else class="muted small">无待确认问题</p>
            <ul v-if="draft.warnings.length" class="muted small mt">
              <li v-for="(w, idx) in draft.warnings" :key="idx">{{ w }}</li>
            </ul>
            <p v-if="draft.executable !== 'NOT_RUN'" class="mt">
              可执行性：<StatusBadge :value="draft.executable === 'true' ? 'PASSED' : 'FAILED'" />
            </p>
          </div>
        </section>
      </div>

      <section class="card mt">
        <div class="card-head">
          <h2>步骤（{{ draft.steps.length }}）</h2>
          <div class="actions">
            <button
              v-if="allowed('testcase.create')" class="primary" :disabled="busy !== '' || draft.blocking"
              @click="compile"
            >生成候选并真实回放</button>
          </div>
        </div>
        <div class="card-body tight scroll-x">
          <table>
            <thead><tr><th>ID</th><th>动作</th><th>目标</th><th>值</th><th>说明</th></tr></thead>
            <tbody>
              <tr v-for="s in draft.steps" :key="s.step_id">
                <td class="mono">{{ s.step_id }}</td>
                <td><span class="badge neutral">{{ s.action }}</span></td>
                <td class="mono">{{ s.target ? `${s.target.strategy}=${s.target.value}` : '—' }}</td>
                <td class="mono truncate" style="max-width: 240px">{{ s.value || '—' }}</td>
                <td class="small">{{ s.description || '' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="card mt">
        <div class="card-head"><h2>断言与 Oracle 候选（{{ draft.assertions.length }}）</h2></div>
        <div class="card-body tight scroll-x">
          <table>
            <thead><tr><th>ID</th><th>类型</th><th>描述</th><th>预期</th><th>Oracle</th></tr></thead>
            <tbody>
              <tr v-for="a in draft.assertions" :key="a.assertion_id">
                <td class="mono">{{ a.assertion_id }}</td>
                <td><span class="badge info">{{ a.kind }}</span></td>
                <td class="small">{{ a.description }}</td>
                <td class="mono truncate" style="max-width: 320px">{{ JSON.stringify(a.expected) }}</td>
                <td>
                  <span class="badge neutral">
                    {{ a.oracle_id ? a.oracle_id : '候选（需人工审批）' }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section v-if="compiled" class="card mt">
        <div class="card-head">
          <h2>编译结果</h2>
          <div class="actions">
            <StatusBadge :value="compiled.executable === 'true' ? 'PASSED' : 'FAILED'" />
            <button  @click="openTestcase">打开用例</button>
          </div>
        </div>
        <div class="card-body">
          <dl class="kv">
            <dt>用例</dt><dd class="mono">{{ compiled.testcase.testcase_id }} v{{ compiled.testcase.version }}</dd>
            <dt>审核状态</dt><dd class="mono">{{ compiled.testcase.review_status }}</dd>
            <dt>Provenance</dt><dd class="mono">{{ compiled.provenance }}</dd>
            <dt>回放</dt>
            <dd class="mono">
              {{ (compiled.execution.runs || []).map((r) => `${r.run_id}:${r.execution_status}`).join(' · ') || '—' }}
            </dd>
          </dl>
        </div>
      </section>
    </template>
  </AsyncBlock>
</template>

<style scoped>
.field { display: block; }
.field input, .field textarea { width: 100%; }
.question { border-top: 1px dashed var(--border); padding-top: 10px; margin-top: 10px; }
.question:first-of-type { border-top: none; margin-top: 0; padding-top: 0; }
</style>
