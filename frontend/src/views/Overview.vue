<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  api,
  dateTime,
  statusLabels,
  mergeTasks,
  runSummary,
  type TaskDelta,
  type Task,
  type Run,
} from '../api'
import { usePolling } from '../composables'
import Icon from '../components/Icon.vue'
const tasks = ref<Task[]>([])
const runs = ref<Run[]>([])
interface Metrics {
  cpu?: number
  rss_mb?: number
  children_mb?: number
  media_mb?: number
  lag_ms?: number
  queued: number
  queue_p95_ms: number | null
  p50_ms: number | null
  p95_ms: number | null
  p99_ms: number | null
  db_p95_ms: number | null
  http_requests: number
  push_success: number
  push_attempts: number
  browser_started: number
  browser_reaped: number
  platforms: Record<string, [number, number]>
}
const metrics = ref<Metrics>()
let version = ''
const { error } = usePolling(async (signal) => {
  const delta = await api<TaskDelta & { runs?: Run[]; metrics: Metrics }>(
    '/overview?version=' + version,
    { signal },
  )
  tasks.value = mergeTasks(tasks.value, delta)
  if (delta.runs) runs.value = delta.runs
  metrics.value = delta.metrics
  version = delta.version
})
function value(n: number | null | undefined, unit: string) {
  return n == null ? '—' : n.toLocaleString('zh-CN') + unit
}
function rate(a: number, b: number) {
  return b ? value(Math.round((a / b) * 1000) / 10, '%') : '—'
}
const active = computed(() => tasks.value.filter((t) => t.enabled).length)
const working = computed(
  () => tasks.value.filter((t) => ['queued', 'running'].includes(t.last_run?.status || '')).length,
)
const failed = computed(
  () =>
    tasks.value.filter((t) =>
      ['failed', 'partial', 'timeout', 'interrupted'].includes(t.last_run?.status || ''),
    ).length,
)
function name(id: string) {
  return tasks.value.find((t) => t.job_id === id)?.description || id
}
</script>
<template>
  <section>
    <div class="page-heading">
      <div>
        <div class="eyebrow">YOUR QUIET COMMAND CENTER</div>
        <h1>一切，尽在掌握。</h1>
        <p>把重复的事交给任务，把时间留给自己。</p>
      </div>
      <RouterLink class="button primary glass-interactive" to="/tasks"
        >管理任务 <Icon name="arrow" :size="17"
      /></RouterLink>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div class="hero glass">
      <div>
        <span class="pill"><span class="status-dot"></span>专注此刻 · 自动发生</span>
        <h2>让每一次变化<br /><span>都有回应。</span></h2>
        <p>监控、签到与消息推送，在一个轻盈的工作空间有序运行。</p>
        <RouterLink to="/config" class="text-link"
          >配置你的工作空间 <Icon name="arrow" :size="17"
        /></RouterLink>
      </div>
      <div class="hero-orbit" aria-hidden="true">
        <div class="orbit-ring"></div>
        <div class="orbit-core">w<span></span></div>
        <div class="orbit-chip chip-one"><Icon name="check" />有序执行</div>
        <div class="orbit-chip chip-two"><Icon name="data" />即时掌握</div>
      </div>
    </div>
    <div class="stats-grid">
      <article class="stat-card surface">
        <span class="stat-icon lavender"><Icon name="tasks" /></span><span>全部任务</span
        ><strong>{{ tasks.length }}<small>项</small></strong>
        <p>监控与日常自动化</p>
      </article>
      <article class="stat-card surface">
        <span class="stat-icon mint"><Icon name="check" /></span><span>已启用</span
        ><strong>{{ active }}<small>项</small></strong>
        <p>按你的节奏自动执行</p>
      </article>
      <article class="stat-card surface">
        <span class="stat-icon peach"><Icon name="refresh" /></span><span>进行中</span
        ><strong>{{ working }}<small>项</small></strong>
        <p>包含正在等待的任务</p>
      </article>
      <article class="stat-card surface">
        <span class="stat-icon rose"><Icon name="logs" /></span><span>需要关注</span
        ><strong>{{ failed }}<small>项</small></strong>
        <p>查看日志了解执行详情</p>
      </article>
    </div>
    <details class="performance surface" v-if="metrics" open>
      <summary>运行性能</summary>
      <dl>
        <div>
          <dt>CPU · 主进程</dt>
          <dd>{{ value(metrics.cpu, '%') }}</dd>
        </div>
        <div>
          <dt>内存 · 主进程 / 子进程</dt>
          <dd>{{ value(metrics.rss_mb, ' MiB') }} / {{ value(metrics.children_mb, ' MiB') }}</dd>
        </div>
        <div>
          <dt>事件循环延迟</dt>
          <dd>{{ value(metrics.lag_ms, ' ms') }}</dd>
        </div>
        <div>
          <dt>媒体目录</dt>
          <dd>{{ value(metrics.media_mb, ' MiB') }}</dd>
        </div>
        <div>
          <dt>等待执行 · 排队 P95</dt>
          <dd>{{ metrics.queued }} 项 · {{ value(metrics.queue_p95_ms, ' ms') }}</dd>
        </div>
        <div>
          <dt>任务耗时 P50 / P95 / P99（ms）</dt>
          <dd>
            {{
              [metrics.p50_ms, metrics.p95_ms, metrics.p99_ms].map((n) => value(n, '')).join(' / ')
            }}
          </dd>
        </div>
        <div>
          <dt>数据库锁等待 P95</dt>
          <dd>{{ value(metrics.db_p95_ms, ' ms') }}</dd>
        </div>
        <div>
          <dt>监控及公共 HTTP 请求</dt>
          <dd>{{ metrics.http_requests }} 次</dd>
        </div>
        <div>
          <dt>推送成功率</dt>
          <dd>
            {{ rate(metrics.push_success, metrics.push_attempts) }} · {{ metrics.push_attempts }} 次
          </dd>
        </div>
        <div>
          <dt>浏览器启动 / 回收</dt>
          <dd>{{ metrics.browser_started }} / {{ metrics.browser_reaped }}</dd>
        </div>
        <div v-for="(pair, id) in metrics.platforms" :key="id">
          <dt>{{ name(String(id)) }}成功率</dt>
          <dd>{{ rate(pair[0], pair[1]) }} · {{ pair[1] }} 个目标</dd>
        </div>
      </dl>
      <small class="muted">耗时分位数取最近 1,024 次采样，计数与成功率从服务启动时累计。</small>
    </details>
    <div class="section-heading">
      <h2>最近发生</h2>
      <RouterLink to="/tasks" class="text-link"
        >全部任务 <Icon name="arrow" :size="16"
      /></RouterLink>
    </div>
    <div class="surface activity">
      <div v-for="run in runs" :key="run.run_id" class="activity-row">
        <span class="activity-icon"
          ><Icon :name="run.status === 'success' ? 'check' : 'tasks'"
        /></span>
        <div class="grow">
          <strong>{{ name(run.job_id) }}</strong
          ><small>{{
            [dateTime(run.created_at), runSummary(run)].filter(Boolean).join(' · ')
          }}</small>
        </div>
        <span class="badge" :data-status="run.status">{{ statusLabels[run.status] }}</span>
      </div>
      <div v-if="!runs.length" class="empty">
        <Icon name="tasks" :size="32" />
        <h3>你的工作空间，准备就绪</h3>
        <p>启用或运行一个任务，执行动态会出现在这里。</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.performance {
  margin-top: 20px;
  padding: 20px 24px;
  font-variant-numeric: tabular-nums;
}
summary {
  font-weight: 650;
  cursor: pointer;
}
dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 18px;
  margin: 20px 0;
}
dt {
  color: var(--muted);
  font-size: 13px;
}
dd {
  margin: 5px 0 0;
  font-size: 16px;
  font-weight: 600;
}
</style>
