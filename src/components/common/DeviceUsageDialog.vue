<template>
  <DialogWrapper
    v-model="deviceUsageOpen"
    title="设备用量"
    box-class="md:max-w-3xl"
  >
    <div class="stats-integration-content flex flex-col gap-4 text-sm">
      <div class="flex flex-wrap items-center gap-2">
        <input
          v-model="month"
          type="month"
          class="input input-sm w-40"
          aria-label="设备用量月份"
        />
        <div
          class="join"
          role="group"
          aria-label="设备用量聚合方式"
        >
          <button
            type="button"
            class="btn btn-sm join-item"
            :class="viewMode === 'device' ? 'btn-primary' : ''"
            @click="viewMode = 'device'"
          >
            按设备
          </button>
          <button
            type="button"
            class="btn btn-sm join-item"
            :class="viewMode === 'ip' ? 'btn-primary' : ''"
            @click="viewMode = 'ip'"
          >
            按 IP
          </button>
        </div>
        <input
          v-model="search"
          class="input input-sm min-w-32 flex-1"
          placeholder="源主机 / IP"
          aria-label="筛选设备用量"
        />
        <button
          class="btn btn-sm"
          :disabled="busy"
          @click="load"
        >
          刷新
        </button>
      </div>
      <p
        v-if="error"
        class="text-error"
        role="alert"
      >
        {{ error }}
      </p>
      <div class="overflow-x-auto">
        <table class="table-sm table w-full table-fixed text-xs whitespace-nowrap md:text-sm">
          <thead>
            <tr>
              <th class="w-2/5">源主机 / IP</th>
              <th class="text-right">下载</th>
              <th class="text-right">上传</th>
              <th class="text-right">合计</th>
            </tr>
          </thead>
          <tbody v-if="viewMode === 'device'">
            <template
              v-for="dev in groupedRows"
              :key="dev.id"
            >
              <tr>
                <td>
                  <div class="flex items-center gap-1">
                    <button
                      v-if="dev.ips.length > 1"
                      type="button"
                      class="btn btn-ghost btn-xs px-1"
                      :aria-label="expanded.has(dev.id) ? '收起 IP 明细' : '展开 IP 明细'"
                      @click="toggleExpand(dev.id)"
                    >
                      {{ expanded.has(dev.id) ? '▾' : '▸' }}
                    </button>
                    <button
                      class="min-w-0 flex-1 truncate text-left hover:underline"
                      :title="dev.ips.map((i) => i.source_ip).join(', ')"
                      :disabled="!ipaddr.isValid(dev.ips[0]?.source_ip ?? '')"
                      @click="openDeviceEditor(dev.ips[0]!.source_ip)"
                    >
                      <span class="block truncate">{{ dev.name || dev.ips[0]?.source_ip }}</span>
                      <span
                        v-if="dev.name || dev.ips.length > 1"
                        class="block truncate text-[11px] opacity-50 md:text-xs"
                      >
                        {{ dev.ips[0]?.source_ip
                        }}<template v-if="dev.ips.length > 1">
                          等 {{ dev.ips.length }} 个 IP</template
                        >
                      </span>
                    </button>
                  </div>
                </td>
                <td class="text-right tabular-nums">{{ bytes(dev.download) }}</td>
                <td class="text-right tabular-nums">{{ bytes(dev.upload) }}</td>
                <td class="text-right tabular-nums">{{ bytes(dev.upload + dev.download) }}</td>
              </tr>
              <template v-if="expanded.has(dev.id) && dev.ips.length > 1">
                <tr
                  v-for="item in dev.ips"
                  :key="`${dev.id}-${item.source_ip}`"
                  class="bg-base-200/40"
                >
                  <td class="pl-6">
                    <button
                      class="w-full truncate text-left text-[11px] opacity-70 hover:underline md:text-xs"
                      :title="item.source_ip"
                      :disabled="!ipaddr.isValid(item.source_ip)"
                      @click="openDeviceEditor(item.source_ip)"
                    >
                      {{ item.source_ip }}
                    </button>
                  </td>
                  <td class="text-right text-[11px] tabular-nums opacity-70 md:text-xs">
                    {{ bytes(item.download) }}
                  </td>
                  <td class="text-right text-[11px] tabular-nums opacity-70 md:text-xs">
                    {{ bytes(item.upload) }}
                  </td>
                  <td class="text-right text-[11px] tabular-nums opacity-70 md:text-xs">
                    {{ bytes(item.upload + item.download) }}
                  </td>
                </tr>
              </template>
            </template>
            <tr v-if="!groupedRows.length">
              <td
                colspan="4"
                class="py-8 text-center opacity-50"
              >
                {{ busy ? '加载中…' : '暂无记录' }}
              </td>
            </tr>
          </tbody>
          <tbody v-else>
            <tr
              v-for="row in rows"
              :key="row.source_ip"
            >
              <td>
                <button
                  class="w-full truncate text-left hover:underline"
                  :title="row.source_ip"
                  :disabled="!ipaddr.isValid(row.source_ip)"
                  @click="openDeviceEditor(row.source_ip)"
                >
                  <span class="block truncate">{{ row.name || row.source_ip }}</span
                  ><span
                    v-if="row.name"
                    class="block truncate text-[11px] opacity-50 md:text-xs"
                    >{{ row.source_ip }}</span
                  >
                </button>
              </td>
              <td class="text-right tabular-nums">{{ bytes(row.download) }}</td>
              <td class="text-right tabular-nums">{{ bytes(row.upload) }}</td>
              <td class="text-right tabular-nums">{{ bytes(row.upload + row.download) }}</td>
            </tr>
            <tr v-if="!rows.length">
              <td
                colspan="4"
                class="py-8 text-center opacity-50"
              >
                {{ busy ? '加载中…' : '暂无记录' }}
              </td>
            </tr>
          </tbody>
          <tfoot v-if="viewMode === 'device' ? groupedRows.length : rows.length">
            <tr>
              <td>{{ search ? '筛选合计' : '合计' }}</td>
              <td class="text-right tabular-nums">{{ bytes(totals.download) }}</td>
              <td class="text-right tabular-nums">{{ bytes(totals.upload) }}</td>
              <td class="text-right tabular-nums">{{ bytes(totals.upload + totals.download) }}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <p class="text-xs opacity-50">
        {{ viewMode === 'device' ? '按物理设备归并双栈/IPv6 临时地址' : '按来源 IP 平铺汇总' }} ·
        名称为当前绑定 · 北京时间自然月 · 历史按月保留
      </p>
    </div>
  </DialogWrapper>
</template>
<script setup lang="ts">
import * as ipaddr from 'ipaddr.js'
import { prettyBytesHelper } from '@/helper/utils'
import { activeBackend } from '@/store/setup'
import {
  deviceUsageOpen,
  openDeviceEditor,
  shanghaiMonth,
  statsRequest,
  statsDevices,
} from '@/store/traffic-stats'
import { computed, ref, watch } from 'vue'
import { useIntervalFn } from '@vueuse/core'
import DialogWrapper from './DialogWrapper.vue'
type DeviceIPUsage = { source_ip: string; upload: number; download: number }
type GroupedDeviceUsage = {
  id: string
  name: string
  upload: number
  download: number
  ips: DeviceIPUsage[]
}
type Usage = {
  month: string
  rows: { source_ip: string; name: string; upload: number; download: number }[]
  devices?: GroupedDeviceUsage[]
}
const month = ref(shanghaiMonth())
const viewMode = ref<'device' | 'ip'>('device')
const expanded = ref<Set<string>>(new Set())
const search = ref('')
const usage = ref<Usage | null>(null)
const busy = ref(false)
const error = ref('')
let generation = 0
function toggleExpand(id: string) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}
async function load() {
  const current = ++generation
  busy.value = true
  error.value = ''
  try {
    const result = await statsRequest<Usage>(
      `device-usage?month=${encodeURIComponent(month.value)}`,
    )
    if (current === generation) usage.value = result
  } catch (e) {
    if (current === generation) error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    if (current === generation) busy.value = false
  }
}
watch(deviceUsageOpen, (open) => {
  generation++
  if (open) {
    month.value = shanghaiMonth()
    search.value = ''
    expanded.value = new Set()
    usage.value = null
    void load()
  }
})
watch(month, () => {
  if (deviceUsageOpen.value) {
    usage.value = null
    void load()
  }
})
watch(statsDevices, () => {
  if (deviceUsageOpen.value) void load()
})
watch(
  () => activeBackend.value?.uuid,
  () => {
    generation++
    deviceUsageOpen.value = false
    usage.value = null
  },
)
useIntervalFn(() => {
  if (deviceUsageOpen.value && document.visibilityState === 'visible' && !busy.value) void load()
}, 10000)
const rows = computed(() =>
  (usage.value?.rows ?? []).filter((r) =>
    `${r.name} ${r.source_ip}`.toLowerCase().includes(search.value.trim().toLowerCase()),
  ),
)
const groupedRows = computed(() => {
  const list: GroupedDeviceUsage[] =
    usage.value?.devices ??
    (usage.value?.rows ?? []).map((r) => ({
      id: r.source_ip,
      name: r.name,
      upload: r.upload,
      download: r.download,
      ips: [{ source_ip: r.source_ip, upload: r.upload, download: r.download }],
    }))
  const q = search.value.trim().toLowerCase()
  if (!q) return list
  return list.filter((d) =>
    `${d.name} ${d.ips.map((i) => i.source_ip).join(' ')}`.toLowerCase().includes(q),
  )
})
const totals = computed(() => {
  const list = viewMode.value === 'device' ? groupedRows.value : rows.value
  return list.reduce(
    (sum, r) => ({ upload: sum.upload + r.upload, download: sum.download + r.download }),
    { upload: 0, download: 0 },
  )
})
const bytes = (value: number) => prettyBytesHelper(value, { binary: true })
</script>

<style scoped>
@media (width < 48rem) {
  th,
  td {
    padding-inline: 4px;
  }
}
</style>
