<template>
  <div
    class="h-full overflow-y-auto"
    :style="padding"
  >
    <div class="mx-auto flex max-w-7xl flex-col gap-4 p-3 md:p-6">
      <header class="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 class="text-2xl font-semibold">流量统计</h1>
        </div>
        <button
          class="btn btn-sm"
          :disabled="busy"
          @click="reload"
        >
          {{ busy ? '加载中…' : '刷新' }}
        </button>
      </header>

      <details
        v-if="!statsAutoMode"
        class="base-container p-4"
        :open="!status"
      >
        <summary class="cursor-pointer font-medium">统计服务连接</summary>
        <form
          class="mt-4 grid gap-3 md:grid-cols-3"
          @submit.prevent="connect"
        >
          <label class="flex flex-col gap-1 text-sm"
            >服务地址
            <input
              v-model="serviceUrl"
              class="input w-full"
              placeholder="留空使用当前站点"
            />
          </label>
          <label class="flex flex-col gap-1 text-sm"
            >采集源 ID
            <input
              v-model="sourceId"
              class="input w-full"
              required
              placeholder="nikki-home"
            />
          </label>
          <label class="flex flex-col gap-1 text-sm"
            >访问令牌（当前标签页会话）
            <input
              v-model="token"
              class="input w-full"
              type="password"
              autocomplete="off"
              required
            />
          </label>
          <p class="text-xs opacity-60 md:col-span-3">
            每个 Nikki 后端分别绑定服务与采集源 ID。令牌仅保存在当前标签页会话中。
          </p>
          <button
            class="btn btn-primary btn-sm justify-self-start"
            :disabled="busy"
          >
            连接并加载
          </button>
        </form>
      </details>

      <p
        v-if="error"
        role="alert"
        class="alert alert-error text-sm"
      >
        {{ error }}
      </p>
      <template v-if="status">
        <div
          class="base-container flex flex-wrap items-center gap-3 p-4 text-sm"
          role="status"
        >
          <span
            class="badge"
            :class="status.healthy ? 'badge-success' : 'badge-warning'"
            >{{ status.healthy ? '采集中' : '采集异常' }}</span
          >
          <span>{{ status.controller_label || status.source_id }}</span>
          <span class="opacity-60"
            >最后采样：{{ date(status.last_sample) }} · {{ status.interval }} 秒间隔 · 保留
            {{ status.retention_days }} 天</span
          >
        </div>
        <div
          role="tablist"
          class="tabs tabs-box self-start"
        >
          <button
            v-for="item in tabs"
            :key="item.key"
            role="tab"
            class="tab"
            :class="{ 'tab-active': tab === item.key }"
            :aria-selected="tab === item.key"
            @click="tab = item.key"
          >
            {{ item.label }}
          </button>
        </div>

        <template v-if="tab === 'stats'">
          <form
            class="base-container grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-4"
            @submit.prevent="reload"
          >
            <label class="flex flex-col gap-1 text-sm"
              >时间范围
              <select
                v-model="period"
                class="select w-full"
                @change="reload"
              >
                <option value="15m">最近 15 分钟</option>
                <option value="1h">最近 1 小时</option>
                <option value="6h">最近 6 小时</option>
                <option value="today">今日</option>
                <option value="yesterday">昨日</option>
                <option value="week">最近七天</option>
                <option value="month">本月</option>
              </select>
            </label>
            <label class="flex flex-col gap-1 text-sm"
              >统计维度
              <select
                v-model="dimension"
                class="select w-full"
                @change="reload"
              >
                <option
                  v-for="d in dimensions"
                  :key="d.key"
                  :value="d.key"
                >
                  {{ d.label }}
                </option>
              </select>
            </label>
            <label class="flex flex-col gap-1 text-sm"
              >设备
              <select
                v-model="deviceFilter"
                class="select w-full"
                @change="reload"
              >
                <option value="">全部设备</option>
                <option
                  v-for="d in deviceOptions"
                  :key="d.id"
                  :value="d.id"
                >
                  {{ d.label }}
                </option>
              </select>
            </label>
            <label class="flex flex-col gap-1 text-sm"
              >应用分类
              <select
                v-model="appFilter"
                class="select w-full"
                @change="reload"
              >
                <option value="">全部分类</option>
                <option
                  v-for="c in appCategories"
                  :key="c.id"
                  :value="c.id"
                >
                  {{ c.label }}
                </option>
              </select>
            </label>
            <label class="flex flex-col gap-1 text-sm"
              >分流策略（完整名称）
              <input
                v-model="policyFilter"
                class="input w-full"
                placeholder="全部策略"
              />
            </label>
            <label class="flex flex-col gap-1 text-sm"
              >来源 IP<input
                v-model="ipFilter"
                class="input w-full"
                placeholder="全部地址"
            /></label>
            <label class="flex flex-col gap-1 text-sm"
              >VPS<input
                v-model="vpsFilter"
                class="input w-full"
                placeholder="全部 VPS"
            /></label>
            <div class="flex items-end gap-2">
              <button
                class="btn btn-primary"
                :disabled="busy"
              >
                查询</button
              ><button
                type="button"
                class="btn"
                @click="clearFilters"
              >
                清除筛选
              </button>
            </div>
          </form>

          <div
            v-if="activeFilterChips.length"
            class="flex flex-wrap items-center gap-2 text-xs"
          >
            <span class="opacity-60">当前筛选：</span>
            <button
              v-for="chip in activeFilterChips"
              :key="chip.key"
              type="button"
              class="badge badge-outline hover:badge-error cursor-pointer gap-1 px-2.5 py-2.5"
              @click="chip.clear()"
            >
              <span>{{ chip.label }}</span>
              <span aria-hidden="true">×</span>
            </button>
          </div>

          <template v-if="summary">
            <div class="grid gap-3 sm:grid-cols-3">
              <div
                v-for="card in totalCards"
                :key="card.label"
                class="base-container p-5"
              >
                <div class="text-sm opacity-60">{{ card.label }}</div>
                <div class="mt-2 text-2xl font-semibold tabular-nums">{{ bytes(card.value) }}</div>
                <div
                  v-if="card.sub"
                  class="mt-1 text-xs tabular-nums opacity-60"
                >
                  {{ card.sub }}
                </div>
              </div>
            </div>
            <div
              v-if="splitSummary.total > 0"
              class="base-container flex flex-col gap-2 px-4 py-3 text-xs"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="flex items-center gap-2">
                  <span class="bg-primary/80 inline-block h-2.5 w-2.5 rounded-sm" />
                  <span>代理 {{ bytes(splitSummary.proxy) }} ({{ splitSummary.proxyPct }}%)</span>
                </span>
                <span class="flex items-center gap-2">
                  <span class="bg-base-content/25 inline-block h-2.5 w-2.5 rounded-sm" />
                  <span>直连 {{ bytes(splitSummary.direct) }} ({{ splitSummary.directPct }}%)</span>
                </span>
              </div>
              <div class="bg-base-content/20 flex h-2 w-full overflow-hidden rounded-full">
                <div
                  class="bg-primary/80 h-full transition-all"
                  :style="{ width: `${splitSummary.proxyPct}%` }"
                />
              </div>
            </div>
            <div class="base-container p-4">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <h2 class="font-medium">
                  流量趋势
                  <span class="text-xs font-normal opacity-60"
                    >{{ stepLabel }} · 代理/直连堆叠 · 可横向滚动</span
                  >
                </h2>
              </div>
              <p
                v-if="!filledSeries.length"
                class="py-8 text-center text-sm opacity-60"
              >
                该时段暂无已归属流量
              </p>
              <div
                v-else
                class="mt-4 overflow-x-auto"
              >
                <div
                  class="flex h-40 items-end gap-2"
                  :style="{ minWidth: `${Math.max(filledSeries.length * 42, 240)}px` }"
                >
                  <div
                    v-for="point in filledSeries"
                    :key="point.at"
                    class="flex h-full w-16 shrink-0 flex-col justify-end gap-1"
                    :title="pointTooltip(point)"
                  >
                    <div
                      v-if="point.total > 0"
                      class="flex flex-col justify-end overflow-hidden rounded-t"
                      :style="{ height: `${Math.max(2, (point.total / seriesMax) * 110)}px` }"
                    >
                      <span
                        v-if="point.direct > 0"
                        class="bg-base-content/25 block w-full"
                        :style="{ height: `${(point.direct / point.total) * 100}%` }"
                      />
                      <span
                        v-if="point.proxy > 0"
                        class="bg-primary/80 block w-full"
                        :style="{ height: `${(point.proxy / point.total) * 100}%` }"
                      />
                    </div>
                    <span
                      v-else
                      class="bg-base-300/60 h-0.5 rounded-t"
                    />
                    <span class="text-center text-[10px] opacity-60">{{
                      slotLabel(point.at)
                    }}</span>
                  </div>
                </div>
              </div>
            </div>
            <div class="base-container overflow-x-auto p-4">
              <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2
                  class="font-medium"
                  :title="
                    dimension === 'vps'
                      ? '中转与落地各计一次，同一 VPS 的协议合并；各行流量有重叠，占比以连接总量为基准，不能相加。'
                      : undefined
                  "
                >
                  {{ dimensions.find((d) => d.key === dimension)?.label }}排行
                </h2>
                <span
                  v-if="canDrillDown"
                  class="text-xs opacity-50"
                >
                  点击任意行可下钻筛选
                </span>
              </div>
              <table class="table w-full">
                <thead>
                  <tr>
                    <th>名称</th>
                    <th>上传</th>
                    <th>下载</th>
                    <th>合计</th>
                    <th>占比</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="row in summary.rows"
                    :key="row.key"
                    class="hover:bg-base-200"
                    :class="canDrillDown ? 'cursor-pointer' : ''"
                    @click="drillDown(row)"
                  >
                    <td class="max-w-64 break-all whitespace-normal">
                      <span class="inline-flex items-center gap-2">
                        <span
                          v-if="row.color"
                          class="inline-block h-2.5 w-2.5 shrink-0 rounded-full"
                          :style="{ backgroundColor: row.color }"
                        />
                        <span>{{ row.label }}</span>
                      </span>
                      <span
                        v-if="dimension === 'source_ip' && getStatsDeviceLabel(row.key)"
                        class="mt-1 block text-xs opacity-60"
                        >{{ getStatsDeviceLabel(row.key) }}</span
                      >
                      <span
                        v-if="row.current_name"
                        class="mt-1 block text-xs opacity-60"
                        >当前：{{ row.current_name }}</span
                      >
                      <span
                        v-if="
                          dimension === 'app' &&
                          row.proxy_bytes !== undefined &&
                          row.upload + row.download > 0
                        "
                        class="mt-1 block text-xs tabular-nums opacity-50"
                      >
                        代理 {{ percent(row.proxy_bytes, row.upload + row.download) }}
                      </span>
                    </td>
                    <td class="whitespace-nowrap tabular-nums">{{ bytes(row.upload) }}</td>
                    <td class="whitespace-nowrap tabular-nums">{{ bytes(row.download) }}</td>
                    <td class="whitespace-nowrap tabular-nums">
                      {{ bytes(row.upload + row.download) }}
                    </td>
                    <td>
                      {{
                        percent(
                          row.upload + row.download,
                          summary.total.upload + summary.total.download,
                        )
                      }}
                    </td>
                  </tr>
                  <tr v-if="!summary.rows.length">
                    <td
                      colspan="5"
                      class="py-10 text-center opacity-60"
                    >
                      暂无数据。首次采样建立基线，后续流量才开始累计。
                    </td>
                  </tr>
                </tbody>
              </table>
              <p
                v-if="summary.truncated"
                class="mt-2 text-xs opacity-60"
              >
                最多显示前 500 项，总计包含全部项目。
              </p>
              <p
                v-if="dimension === 'vps' && summary.unmapped_nodes?.length"
                class="mt-2 text-xs opacity-60"
              >
                未识别节点（{{ summary.unmapped_nodes.length }}）：{{
                  summary.unmapped_nodes.join('、')
                }}
              </p>
            </div>
            <div class="base-container space-y-2 p-4 text-xs opacity-70">
              <p>
                连接采样统计，非供应商账单；仅包含经过该 Mihomo 的流量。目标 IP 为内核报告值，可能是
                fake-ip。
              </p>
              <p>
                所选时段内核总增量：↑ {{ bytes(summary.coverage.upload) }} / ↓
                {{ bytes(summary.coverage.download) }}；全部连接归属量：↑
                {{ bytes(summary.coverage.observed_upload) }} / ↓
                {{ bytes(summary.coverage.observed_download) }}。
              </p>
              <p>
                未归属差额：↑
                {{ bytes(Math.max(0, summary.coverage.upload - summary.coverage.observed_upload)) }}
                / ↓
                {{
                  bytes(
                    Math.max(0, summary.coverage.download - summary.coverage.observed_download),
                  )
                }}。差额与采集状态为全局口径，不受上方设备等筛选影响。
              </p>
              <p>
                基线 {{ eventCount('baseline') }} 次 · 重启/计数重置 {{ eventCount('reset') }} 次 ·
                重连/间隔异常 {{ eventCount('gap') }} 次 · 请求失败
                {{ eventCount('fetch_error') }}
                次。断线及基线期间的流量不回填，短连接及关闭前尾部流量可能漏采。
              </p>
            </div>
          </template>
        </template>

        <template v-if="tab === 'devices'">
          <div class="base-container p-4">
            <h2 class="font-medium">{{ deviceId ? '编辑设备' : '添加设备' }}</h2>
            <form
              class="mt-3 grid gap-3 md:grid-cols-2"
              @submit.prevent="saveDevice"
            >
              <label class="flex flex-col gap-1 text-sm"
                >机器名称<input
                  v-model="deviceName"
                  class="input w-full"
                  required
                  maxlength="100"
                  placeholder="例如：MacBook"
              /></label>
              <label class="flex flex-col gap-1 text-sm"
                >IP 地址（每行一个，支持 IPv4 / IPv6）<textarea
                  v-model="deviceIPs"
                  class="textarea w-full"
                  rows="3"
                  placeholder="192.168.50.10"
                />
              </label>
              <p class="text-xs opacity-60 md:col-span-2">
                一个设备可绑定多个地址。绑定与解绑从保存后生效，历史归属不重写；修改机器名称会更新历史显示。清空地址即可解除绑定。
              </p>
              <div class="flex gap-2">
                <button
                  class="btn btn-primary btn-sm"
                  :disabled="busy"
                >
                  保存设备</button
                ><button
                  type="button"
                  class="btn btn-sm"
                  @click="resetDevice"
                >
                  清空表单
                </button>
              </div>
            </form>
          </div>
          <div class="grid gap-3 md:grid-cols-2">
            <button
              v-for="d in devices"
              :key="d.id"
              class="base-container hover:bg-base-300/40 p-4 text-left"
              @click="editDevice(d)"
            >
              <div class="font-medium">{{ d.name }}</div>
              <div class="mt-2 text-sm break-all opacity-60">
                {{ d.ips.join(' · ') || '暂无绑定地址' }}
              </div>
              <div class="text-primary mt-2 text-xs">编辑绑定</div>
            </button>
          </div>
          <p
            v-if="!devices.length"
            class="p-6 text-center opacity-60"
          >
            添加设备后，连接列表和统计将显示机器名称。
          </p>
        </template>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { usePaddingForViews } from '@/composables/use-padding-for-views'
import { prettyBytesHelper } from '@/helper/utils'
import { activeBackend } from '@/store/setup'
import {
  getStatsDeviceLabel,
  saveStatsConfig,
  statsConfig,
  statsRequest,
  statsToken,
  statsAutoMode,
  syncStatsDevices,
  ensureAutoStats,
  verifyStatsSource,
  type Device,
  type StatsStatus,
  type StatsSummary,
} from '@/store/traffic-stats'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

const { padding } = usePaddingForViews()
const serviceUrl = ref(statsConfig.value?.url ?? '')
const sourceId = ref(statsConfig.value?.sourceId ?? '')
const token = ref(statsToken.value)
const busy = ref(false)
const error = ref('')
const status = ref<StatsStatus | null>(null)
const summary = ref<StatsSummary | null>(null)
const devices = ref<Device[]>([])
const tabs = [
  { key: 'stats', label: '统计概览' },
  { key: 'devices', label: '设备绑定' },
]
const tab = ref('stats')
const dimensions = [
  { key: 'device', label: '设备' },
  { key: 'app', label: '应用分类' },
  { key: 'policy', label: '分流策略' },
  { key: 'node', label: '代理节点' },
  { key: 'vps', label: 'VPS' },
  { key: 'source_ip', label: '来源 IP' },
  { key: 'host', label: '目标域名' },
  { key: 'target_ip', label: '目标 IP' },
]
const appCategories = [
  { id: 'ai', label: 'AI / LLM' },
  { id: 'streaming', label: '视频与流媒体' },
  { id: 'dev', label: '开发与代码' },
  { id: 'apple', label: 'Apple / iCloud' },
  { id: 'social', label: '社交与通讯' },
  { id: 'cloud', label: '云服务与办公' },
  { id: 'smart', label: '智能家居 / IoT' },
  { id: 'gaming', label: '游戏与下载' },
  { id: 'homelab', label: '自建与内网' },
  { id: 'other', label: '其他流量' },
]
const dimension = ref('device')
const period = ref('today')
const deviceFilter = ref('')
const appFilter = ref('')
const policyFilter = ref('')
const nodeFilter = ref('')
const ipFilter = ref('')
const vpsFilter = ref('')
const deviceId = ref('')
const deviceName = ref('')
const deviceIPs = ref('')

const deviceOptions = computed(() => {
  const counts = new Map<string, number>()
  for (const d of devices.value) counts.set(d.name, (counts.get(d.name) ?? 0) + 1)
  return devices.value.map((d) => ({
    id: d.id,
    label: (counts.get(d.name) ?? 0) > 1 && d.ips.length ? `${d.name} (${d.ips[0]})` : d.name,
  }))
})

const activeFilterChips = computed(() => {
  const chips: { key: string; label: string; clear: () => void }[] = []
  if (deviceFilter.value) {
    const dev = devices.value.find((d) => d.id === deviceFilter.value)
    chips.push({
      key: 'device',
      label: `设备：${dev?.name ?? deviceFilter.value}`,
      clear: () => {
        deviceFilter.value = ''
        void reload()
      },
    })
  }
  if (appFilter.value) {
    const cat = appCategories.find((c) => c.id === appFilter.value)
    chips.push({
      key: 'app',
      label: `应用：${cat?.label ?? appFilter.value}`,
      clear: () => {
        appFilter.value = ''
        void reload()
      },
    })
  }
  if (policyFilter.value.trim()) {
    chips.push({
      key: 'policy',
      label: `策略：${policyFilter.value.trim()}`,
      clear: () => {
        policyFilter.value = ''
        void reload()
      },
    })
  }
  if (nodeFilter.value.trim()) {
    chips.push({
      key: 'node',
      label: `节点：${nodeFilter.value.trim()}`,
      clear: () => {
        nodeFilter.value = ''
        void reload()
      },
    })
  }
  if (ipFilter.value.trim()) {
    chips.push({
      key: 'ip',
      label: `来源 IP：${ipFilter.value.trim()}`,
      clear: () => {
        ipFilter.value = ''
        void reload()
      },
    })
  }
  if (vpsFilter.value.trim()) {
    chips.push({
      key: 'vps',
      label: `VPS：${vpsFilter.value.trim()}`,
      clear: () => {
        vpsFilter.value = ''
        void reload()
      },
    })
  }
  return chips
})

const splitSummary = computed(() => {
  const s = summary.value?.split
  const proxy = (s?.proxy_upload ?? 0) + (s?.proxy_download ?? 0)
  const direct = (s?.direct_upload ?? 0) + (s?.direct_download ?? 0)
  const total = proxy + direct
  const proxyPct = total ? Number(((proxy / total) * 100).toFixed(1)) : 0
  const directPct = total ? Number((100 - proxyPct).toFixed(1)) : 0
  return { proxy, direct, total, proxyPct, directPct }
})

const totalCards = computed(() => {
  const up = summary.value?.total.upload ?? 0
  const down = summary.value?.total.download ?? 0
  const s = summary.value?.split
  return [
    {
      label: '已归属上传',
      value: up,
      sub: s ? `代理 ${bytes(s.proxy_upload)} · 直连 ${bytes(s.direct_upload)}` : '',
    },
    {
      label: '已归属下载',
      value: down,
      sub: s ? `代理 ${bytes(s.proxy_download)} · 直连 ${bytes(s.direct_download)}` : '',
    },
    {
      label: '已归属合计',
      value: up + down,
      sub: splitSummary.value.total ? `代理占比 ${splitSummary.value.proxyPct}%` : '',
    },
  ]
})

const currentStep = computed(() => summary.value?.step ?? 3600)
const stepLabel = computed(() => {
  const s = currentStep.value
  if (s === 60) return '每分钟汇总'
  if (s < 3600) return `每 ${Math.round(s / 60)} 分钟汇总`
  return '每小时汇总'
})

type SeriesSlot = {
  at: number
  upload: number
  download: number
  proxy: number
  direct: number
  total: number
}

const filledSeries = computed<SeriesSlot[]>(() => {
  const raw = summary.value?.series ?? []
  if (!raw.length || !summary.value) return []
  const step = currentStep.value
  const splitMap = new Map((summary.value.split_series ?? []).map((p) => [p.at, p]))
  const bySlot = new Map(raw.map((p) => [p.at, p]))
  const startSlot = Math.floor(summary.value.start / step) * step
  const endSlot = Math.floor(Math.max(summary.value.end - 1, summary.value.start) / step) * step
  const maxSlots = 744
  if ((endSlot - startSlot) / step > maxSlots) {
    return raw.map((p) => {
      const sp = splitMap.get(p.at)
      const proxy = sp ? sp.proxy_upload + sp.proxy_download : p.upload + p.download
      const direct = sp ? sp.direct_upload + sp.direct_download : 0
      return {
        at: p.at,
        upload: p.upload,
        download: p.download,
        proxy,
        direct,
        total: p.upload + p.download,
      }
    })
  }
  const result: SeriesSlot[] = []
  for (let at = startSlot; at <= endSlot; at += step) {
    const p = bySlot.get(at)
    const sp = splitMap.get(at)
    const upload = p?.upload ?? 0
    const download = p?.download ?? 0
    const proxy = sp ? sp.proxy_upload + sp.proxy_download : upload + download
    const direct = sp ? sp.direct_upload + sp.direct_download : 0
    result.push({ at, upload, download, proxy, direct, total: upload + download })
  }
  return result
})

const seriesMax = computed(() => Math.max(1, ...filledSeries.value.map((p) => p.total)))
const bytes = (n: number) => prettyBytesHelper(n, { binary: true })
const date = (at: number | null) =>
  at
    ? new Date(at * 1000).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
    : '尚未采样'
const slotLabel = (at: number) => {
  if (currentStep.value < 3600) {
    return new Date(at * 1000).toLocaleString('zh-CN', {
      timeZone: 'Asia/Shanghai',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  }
  return new Date(at * 1000).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    hour12: false,
  })
}
const pointTooltip = (point: SeriesSlot) =>
  `${date(point.at)}\n上传 ${bytes(point.upload)}，下载 ${bytes(point.download)}\n代理 ${bytes(point.proxy)} · 直连 ${bytes(point.direct)}`
const percent = (n: number, total: number) => `${total ? ((n / total) * 100).toFixed(1) : '0'}%`
const eventCount = (kind: string) => summary.value?.events.find((e) => e.kind === kind)?.count ?? 0

const canDrillDown = computed(() =>
  ['device', 'app', 'policy', 'node', 'vps', 'source_ip'].includes(dimension.value),
)
function drillDown(row: StatsSummary['rows'][number]) {
  if (!canDrillDown.value) return
  if (dimension.value === 'device') {
    if (row.key.startsWith('unbound:')) {
      ipFilter.value = row.source_ip ?? row.label
      dimension.value = 'host'
    } else {
      deviceFilter.value = row.key
      dimension.value = 'app'
    }
  } else if (dimension.value === 'app') {
    appFilter.value = row.key
    dimension.value = 'host'
  } else if (dimension.value === 'policy') {
    policyFilter.value = row.key
    dimension.value = 'host'
  } else if (dimension.value === 'node') {
    nodeFilter.value = row.key
    dimension.value = 'host'
  } else if (dimension.value === 'vps') {
    vpsFilter.value = row.key
    dimension.value = 'node'
  } else if (dimension.value === 'source_ip') {
    ipFilter.value = row.key
    dimension.value = 'host'
  }
  void reload()
}

function range() {
  const now = Date.now() / 1000
  if (period.value === '15m')
    return { start: Math.floor(now - 15 * 60), end: Math.ceil(now), step: 60 }
  if (period.value === '1h')
    return { start: Math.floor(now - 3600), end: Math.ceil(now), step: 180 }
  if (period.value === '6h')
    return { start: Math.floor(now - 6 * 3600), end: Math.ceil(now), step: 900 }
  const cn = new Date((now + 8 * 3600) * 1000)
  const midnight =
    Date.UTC(cn.getUTCFullYear(), cn.getUTCMonth(), cn.getUTCDate()) / 1000 - 8 * 3600
  const month = Date.UTC(cn.getUTCFullYear(), cn.getUTCMonth(), 1) / 1000 - 8 * 3600
  return {
    start:
      period.value === 'month'
        ? month
        : period.value === 'week'
          ? midnight - 6 * 86400
          : period.value === 'yesterday'
            ? midnight - 86400
            : midnight,
    end: period.value === 'yesterday' ? midnight : Math.ceil(now),
    step: 3600,
  }
}

let generation = 0
let activeAbort: AbortController | null = null
async function reload() {
  activeAbort?.abort()
  const controller = new AbortController()
  activeAbort = controller
  const current = ++generation
  busy.value = true
  error.value = ''
  try {
    const nextStatus = await verifyStatsSource()
    if (current !== generation) return
    const { start, end, step } = range()
    const query = new URLSearchParams({
      dimension: dimension.value,
      start: String(start),
      end: String(end),
      step: String(step),
      device: deviceFilter.value,
      app_category: appFilter.value,
      policy: policyFilter.value.trim(),
      node: nodeFilter.value.trim(),
      source_ip: ipFilter.value.trim(),
      vps: vpsFilter.value.trim(),
    })
    const [nextSummary, nextDevices] = await Promise.all([
      statsRequest<StatsSummary>(`summary?${query}`, undefined, {
        timeoutMs: 30000,
        signal: controller.signal,
      }),
      statsRequest<Device[]>('devices', undefined, { signal: controller.signal }),
    ])
    if (current !== generation) return
    status.value = nextStatus
    summary.value = nextSummary
    devices.value = nextDevices
    syncStatsDevices(nextDevices)
  } catch (e) {
    if (current !== generation || controller.signal.aborted) return
    error.value = e instanceof Error ? e.message : '统计服务连接失败'
    if (error.value.includes('采集源 ID 不一致')) {
      status.value = null
      summary.value = null
    }
  } finally {
    if (current === generation) busy.value = false
  }
}
async function connect() {
  try {
    saveStatsConfig({ url: serviceUrl.value, sourceId: sourceId.value }, token.value)
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '配置无效'
  }
}
function clearFilters() {
  deviceFilter.value =
    appFilter.value =
    policyFilter.value =
    nodeFilter.value =
    ipFilter.value =
    vpsFilter.value =
      ''
  void reload()
}
function resetDevice() {
  deviceId.value = deviceName.value = deviceIPs.value = ''
}
function editDevice(d: Device) {
  deviceId.value = d.id
  deviceName.value = d.name
  deviceIPs.value = d.ips.join('\n')
}
async function mutate(path: string, data: unknown) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await statsRequest(path, data)
    busy.value = false
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    busy.value = false
  }
}
async function saveDevice() {
  await mutate('devices', {
    id: deviceId.value,
    name: deviceName.value,
    ips: deviceIPs.value.split(/[\s,，]+/).filter(Boolean),
  })
  if (!error.value) resetDevice()
}
watch(
  () => activeBackend.value?.uuid,
  () => {
    generation++
    busy.value = false
    status.value = summary.value = null
    devices.value = []
    resetDevice()
    clearFilters()
    serviceUrl.value = statsConfig.value?.url ?? ''
    sourceId.value = statsConfig.value?.sourceId ?? ''
    token.value = statsToken.value
  },
)
let timer: ReturnType<typeof setInterval>
onMounted(() => {
  void ensureAutoStats()
    .then(() => reload())
    .catch(() => reload())
  timer = setInterval(() => {
    if (document.visibilityState === 'visible' && status.value && tab.value === 'stats')
      void reload()
  }, 15000)
})
onUnmounted(() => {
  generation++
  activeAbort?.abort()
  clearInterval(timer)
})
</script>
