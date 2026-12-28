<template>
  <div
    class="h-full overflow-y-auto"
    :style="padding"
  >
    <div class="mx-auto flex max-w-5xl flex-col gap-4 p-3 md:p-6">
      <header class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex flex-wrap items-baseline gap-3">
          <h1 class="text-2xl font-semibold">时光机</h1>
          <span
            v-if="wanIp"
            class="badge badge-outline font-mono text-xs"
          >
            WAN {{ wanIp }}
          </span>
        </div>
        <button
          class="btn btn-sm"
          :disabled="busy"
          @click="reload(true)"
        >
          {{ busy ? '加载中…' : '刷新' }}
        </button>
      </header>

      <div class="base-container flex flex-col gap-3 p-4">
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="f in groupFilters"
            :key="f.id"
            type="button"
            class="btn btn-xs"
            :class="groupFilter === f.id ? 'btn-primary' : 'btn-ghost'"
            @click="selectGroup(f.id)"
          >
            {{ f.label }}
          </button>
        </div>
        <form
          class="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4"
          @submit.prevent="reload(true)"
        >
          <select
            v-model="days"
            class="select select-sm w-full"
            aria-label="时间范围"
            @change="reload(true)"
          >
            <option :value="1">今日</option>
            <option :value="3">最近 3 天</option>
            <option :value="7">最近 7 天</option>
            <option :value="30">最近 30 天</option>
          </select>
          <select
            v-model="deviceFilter"
            class="select select-sm w-full"
            aria-label="筛选设备"
            @change="reload(true)"
          >
            <option value="">全部设备</option>
            <option
              v-for="d in statsDevices"
              :key="d.id"
              :value="d.id"
            >
              {{ d.name }}
            </option>
          </select>
          <input
            v-model="keyword"
            class="input input-sm w-full"
            placeholder="搜索节点、设备、IP…"
            aria-label="搜索时光机事件"
          />
          <div class="flex gap-2">
            <button
              class="btn btn-primary btn-sm flex-1"
              :disabled="busy"
            >
              筛选
            </button>
            <button
              type="button"
              class="btn btn-sm"
              @click="clearFilters"
            >
              重置
            </button>
          </div>
        </form>
      </div>

      <p
        v-if="error"
        role="alert"
        class="alert alert-error text-sm"
      >
        {{ error }}
      </p>

      <div
        v-if="!daysGrouped.length && !busy"
        class="base-container py-12 text-center text-sm opacity-60"
      >
        当前筛选范围内暂无事件记录。策略切换、设备上下线、地址变更、公网 IP
        变更与系统状态会自动记入时光机。
      </div>

      <section
        v-for="day in daysGrouped"
        :key="day.dayKey"
        class="base-container divide-base-content/10 flex flex-col divide-y overflow-hidden"
      >
        <div
          class="bg-base-200/50 flex items-center justify-between px-4 py-2 text-xs font-medium opacity-75"
        >
          <span>{{ day.label }}</span>
          <span class="tabular-nums opacity-70">{{ day.rows.length }} 条</span>
        </div>
        <div
          v-for="row in day.rows"
          :key="row.id"
          class="flex flex-col px-4 py-3 text-sm"
        >
          <div class="flex items-start gap-3">
            <span
              class="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full"
              :class="toneClass(row.tone)"
            />
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium break-all">{{ row.title }}</span>
                <span class="badge badge-ghost badge-xs">{{ groupLabel(row.grp) }}</span>
                <span
                  v-if="row.count > 1"
                  class="badge badge-outline badge-xs tabular-nums"
                >
                  ×{{ row.count }}
                </span>
              </div>
              <p
                v-if="row.detail"
                class="mt-0.5 text-xs break-all opacity-65"
              >
                {{ row.detail }}
              </p>
              <button
                v-if="row.entries.length > 1"
                type="button"
                class="link link-hover mt-1 text-xs opacity-60"
                @click="toggleExpand(row.id)"
              >
                {{ expanded.has(row.id) ? '收起明细' : `展开 ${row.entries.length} 条明细` }}
              </button>
              <ul
                v-if="expanded.has(row.id) && row.entries.length > 1"
                class="border-base-content/15 mt-2 space-y-1 border-l-2 pl-3 text-xs opacity-75"
              >
                <li
                  v-for="sub in row.entries"
                  :key="sub.id"
                  class="flex flex-wrap items-baseline justify-between gap-2"
                >
                  <span class="break-all">{{ sub.title }} · {{ sub.detail }}</span>
                  <span class="shrink-0 font-mono text-[11px] opacity-60">{{
                    clock(sub.ts, true)
                  }}</span>
                </li>
              </ul>
            </div>
            <div class="shrink-0 text-right font-mono text-xs tabular-nums opacity-60">
              {{ clock(row.ts, true) }}
            </div>
          </div>
        </div>
      </section>

      <div
        v-if="nextUntil > 0"
        class="flex justify-center pb-4"
      >
        <button
          class="btn btn-sm"
          :disabled="busy"
          @click="loadMore"
        >
          {{ busy ? '加载中…' : '加载更早记录' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { usePaddingForViews } from '@/composables/use-padding-for-views'
import { activeBackend } from '@/store/setup'
import { ensureAutoStats, statsDevices, statsRequest } from '@/store/traffic-stats'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

type TimelineEntry = {
  id: number
  ts: number
  grp: string
  kind: string
  tone: string
  device: string
  device_name?: string
  title: string
  detail: string
}

type TimelineResponse = {
  entries: TimelineEntry[]
  next: number
  wan_ip?: string
}

type TimelineRow = {
  id: string
  ts: number
  startTs: number
  grp: string
  tone: string
  title: string
  detail: string
  count: number
  entries: TimelineEntry[]
}

const { padding } = usePaddingForViews()
const groupFilters = [
  { id: '', label: '全部事件' },
  { id: 'route', label: '策略切换' },
  { id: 'presence', label: '设备上下线' },
  { id: 'ip', label: '地址变更' },
  { id: 'wan', label: '宽带 WAN' },
  { id: 'operation', label: '操作记录' },
  { id: 'system', label: '系统状态' },
]

const groupFilter = ref('')
const days = ref(7)
const deviceFilter = ref('')
const keyword = ref('')
const busy = ref(false)
const error = ref('')
const wanIp = ref('')
const entries = ref<TimelineEntry[]>([])
const nextUntil = ref(0)
const expanded = ref<Set<string>>(new Set())

const groupLabel = (grp: string) => groupFilters.find((f) => f.id === grp)?.label ?? grp
const toneClass = (tone: string) => {
  if (tone === 'ok') return 'bg-success'
  if (tone === 'blue') return 'bg-info'
  if (tone === 'warn') return 'bg-warning'
  if (tone === 'bad') return 'bg-error'
  return 'bg-base-content/35'
}

const shanghaiParts = (tsSec: number) => {
  const d = new Date((tsSec + 8 * 3600) * 1000)
  return {
    y: d.getUTCFullYear(),
    m: d.getUTCMonth() + 1,
    day: d.getUTCDate(),
    hh: String(d.getUTCHours()).padStart(2, '0'),
    mm: String(d.getUTCMinutes()).padStart(2, '0'),
    ss: String(d.getUTCSeconds()).padStart(2, '0'),
  }
}

const clock = (tsSec: number, withSec = false) => {
  const p = shanghaiParts(tsSec)
  return withSec ? `${p.hh}:${p.mm}:${p.ss}` : `${p.hh}:${p.mm}`
}

const dayKeyOf = (tsSec: number) => {
  const p = shanghaiParts(tsSec)
  return `${p.y}-${String(p.m).padStart(2, '0')}-${String(p.day).padStart(2, '0')}`
}

const formatDayLabel = (dayKey: string) => {
  const nowSec = Date.now() / 1000
  const todayKey = dayKeyOf(nowSec)
  const yesterdayKey = dayKeyOf(nowSec - 86400)
  const md = dayKey.slice(5)
  if (dayKey === todayKey) return `今天 ${md}`
  if (dayKey === yesterdayKey) return `昨天 ${md}`
  return dayKey
}

function selectGroup(id: string) {
  groupFilter.value = id
  reload(true)
}

function toggleExpand(id: string) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

/** 借鉴 homelab-os 的智能折叠：批量上下线、设备抖动、连续重复事件自动合并。 */
function foldEntries(list: TimelineEntry[]): TimelineRow[] {
  const rows: TimelineRow[] = []
  let i = 0
  while (i < list.length) {
    const head = list[i]!
    // 1. 批量同时上线/离线（2 分钟内 >=3 台不同设备同为 online 或 offline）
    if (head.grp === 'presence' && (head.kind === 'online' || head.kind === 'offline')) {
      const batch: TimelineEntry[] = [head]
      let j = i + 1
      while (j < list.length) {
        const cur = list[j]!
        if (cur.grp === 'presence' && cur.kind === head.kind && head.ts - cur.ts <= 120) {
          batch.push(cur)
          j++
        } else break
      }
      const uniqueDevices = [...new Set(batch.map((b) => b.device_name || b.title))]
      if (uniqueDevices.length >= 3) {
        rows.push({
          id: `mass-${head.id}`,
          ts: head.ts,
          startTs: batch[batch.length - 1]!.ts,
          grp: 'presence',
          tone: head.tone,
          title: `${uniqueDevices.length} 台设备同时${head.kind === 'online' ? '上线' : '离线'}`,
          detail:
            uniqueDevices.length > 4
              ? `${uniqueDevices.slice(0, 4).join('、')} 等`
              : uniqueDevices.join('、'),
          count: batch.length,
          entries: batch,
        })
        i = j
        continue
      }
    }

    // 2. 同设备 10 分钟内反复上下线抖动（>=3 次）
    if (head.grp === 'presence' && head.device) {
      const flap: TimelineEntry[] = [head]
      let j = i + 1
      while (j < list.length) {
        const cur = list[j]!
        if (cur.grp === 'presence' && cur.device === head.device && head.ts - cur.ts <= 600) {
          flap.push(cur)
          j++
        } else break
      }
      if (flap.length >= 3) {
        const oldest = flap[flap.length - 1]!
        rows.push({
          id: `flap-${head.id}`,
          ts: head.ts,
          startTs: oldest.ts,
          grp: 'presence',
          tone: 'warn',
          title: `${head.device_name || head.title} 反复上下线`,
          detail: `${clock(oldest.ts)} 至 ${clock(head.ts)}，最后状态：${head.kind === 'online' ? '上线' : '离线'}`,
          count: flap.length,
          entries: flap,
        })
        i = j
        continue
      }
    }

    // 3. 10 分钟内完全相同的连续重复事件
    const rep: TimelineEntry[] = [head]
    let j = i + 1
    while (j < list.length) {
      const cur = list[j]!
      if (
        cur.grp === head.grp &&
        cur.kind === head.kind &&
        cur.title === head.title &&
        cur.detail === head.detail &&
        head.ts - cur.ts <= 600
      ) {
        rep.push(cur)
        j++
      } else break
    }
    rows.push({
      id: `row-${head.id}`,
      ts: head.ts,
      startTs: rep[rep.length - 1]!.ts,
      grp: head.grp,
      tone: head.tone,
      title: head.device_name && head.grp === 'presence' ? head.device_name : head.title,
      detail: head.detail,
      count: rep.length,
      entries: rep,
    })
    i = j
  }
  return rows
}

const daysGrouped = computed(() => {
  const folded = foldEntries(entries.value)
  const map = new Map<string, TimelineRow[]>()
  for (const row of folded) {
    const key = dayKeyOf(row.ts)
    const bucket = map.get(key)
    if (bucket) bucket.push(row)
    else map.set(key, [row])
  }
  return [...map.entries()].map(([dayKey, rows]) => ({
    dayKey,
    label: formatDayLabel(dayKey),
    rows,
  }))
})

let generation = 0
async function fetchPage(untilTs?: number, append = false) {
  const current = ++generation
  busy.value = true
  error.value = ''
  try {
    const now = Date.now() / 1000
    const cn = new Date((now + 8 * 3600) * 1000)
    const midnight =
      Date.UTC(cn.getUTCFullYear(), cn.getUTCMonth(), cn.getUTCDate()) / 1000 - 8 * 3600
    const since = days.value === 1 ? midnight : midnight - (days.value - 1) * 86400
    const query = new URLSearchParams({
      since: String(Math.floor(since)),
      until: String(untilTs ?? Math.ceil(now)),
      group: groupFilter.value,
      device: deviceFilter.value,
      q: keyword.value.trim(),
      limit: '120',
    })
    const res = await statsRequest<TimelineResponse>(`timeline?${query}`)
    if (current !== generation) return
    wanIp.value = res.wan_ip ?? ''
    entries.value = append ? [...entries.value, ...res.entries] : res.entries
    nextUntil.value = res.next
  } catch (e) {
    if (current !== generation) return
    error.value = e instanceof Error ? e.message : '时光机加载失败'
  } finally {
    if (current === generation) busy.value = false
  }
}

function reload(resetExpand = false) {
  if (resetExpand) expanded.value = new Set()
  void fetchPage(undefined, false)
}

function loadMore() {
  if (nextUntil.value > 0 && !busy.value) void fetchPage(nextUntil.value, true)
}

function clearFilters() {
  groupFilter.value = ''
  days.value = 7
  deviceFilter.value = ''
  keyword.value = ''
  reload(true)
}

watch(
  () => activeBackend.value?.uuid,
  () => {
    generation++
    entries.value = []
    nextUntil.value = 0
    void ensureAutoStats()
      .then(() => reload(true))
      .catch(() => reload(true))
  },
)

let timer: ReturnType<typeof setInterval>
onMounted(() => {
  void ensureAutoStats()
    .then(() => reload(true))
    .catch(() => reload(true))
  timer = setInterval(() => {
    if (document.visibilityState === 'visible' && !busy.value && nextUntil.value === 0) {
      void fetchPage(undefined, false)
    }
  }, 15000)
})
onUnmounted(() => {
  generation++
  clearInterval(timer)
})
</script>
