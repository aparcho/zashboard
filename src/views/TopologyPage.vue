<template>
  <div
    class="flex h-full overflow-hidden"
    :style="padding"
  >
    <!-- 左侧筛选栏（桌面固定，移动端抽屉） -->
    <aside
      class="border-base-content/10 bg-base-100/95 z-20 flex w-60 shrink-0 flex-col border-r transition-transform duration-200 max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:shadow-xl"
      :class="mobileFilterOpen ? 'max-md:translate-x-0' : 'max-md:-translate-x-full'"
    >
      <div class="border-base-content/10 flex items-center justify-between border-b px-3.5 py-3">
        <div class="flex items-center gap-2">
          <span class="text-sm font-semibold">网络拓扑</span>
          <span
            v-if="onlineCount > 0"
            class="badge badge-xs badge-soft badge-info font-mono"
          >
            {{ onlineCount }} 在线
          </span>
        </div>
        <button
          type="button"
          class="btn btn-ghost btn-xs md:hidden"
          @click="mobileFilterOpen = false"
        >
          ✕
        </button>
      </div>

      <div class="flex flex-1 flex-col gap-4 overflow-y-auto p-3.5 text-xs">
        <!-- 搜索框 -->
        <label class="input input-sm input-bordered flex w-full items-center gap-1.5">
          <MagnifyingGlassIcon class="size-3.5 opacity-50" />
          <input
            v-model.trim="searchText"
            type="search"
            class="w-full grow bg-transparent text-xs outline-none"
            placeholder="筛选终端名称 / IP"
          />
        </label>

        <!-- 聚合方式 -->
        <div>
          <div class="text-base-content/60 mb-1.5 font-medium">聚合方式</div>
          <div class="bg-base-200/80 grid grid-cols-2 rounded-lg p-0.5">
            <button
              type="button"
              class="rounded-md px-2 py-1.5 text-center font-medium transition-colors"
              :class="
                groupMode === 'category'
                  ? 'bg-base-100 text-base-content shadow-xs'
                  : 'text-base-content/65 hover:text-base-content'
              "
              @click="groupMode = 'category'"
            >
              按设备类型
            </button>
            <button
              type="button"
              class="rounded-md px-2 py-1.5 text-center font-medium transition-colors"
              :class="
                groupMode === 'band'
                  ? 'bg-base-100 text-base-content shadow-xs'
                  : 'text-base-content/65 hover:text-base-content'
              "
              @click="groupMode = 'band'"
            >
              按链路频段
            </button>
          </div>
        </div>

        <!-- 接入范围 -->
        <div>
          <div class="text-base-content/60 mb-1.5 font-medium">接入范围</div>
          <div class="flex flex-col gap-0.5">
            <button
              v-for="item in scopeItems"
              :key="item.id"
              type="button"
              class="flex items-center justify-between rounded-lg px-2.5 py-1.5 text-left transition-colors"
              :class="
                scopeFilter === item.id
                  ? 'bg-info/15 text-info font-medium'
                  : 'text-base-content/80 hover:bg-base-200/70'
              "
              @click="scopeFilter = item.id"
            >
              <span class="truncate pr-2">{{ item.label }}</span>
              <span class="font-mono text-[11px] opacity-75">{{ item.count }}</span>
            </button>
          </div>
        </div>

        <!-- 设备状态 -->
        <div>
          <div class="text-base-content/60 mb-1.5 font-medium">设备状态</div>
          <div class="flex flex-col gap-2">
            <label class="flex cursor-pointer items-center justify-between">
              <span class="flex items-center gap-2">
                <input
                  v-model="showOnline"
                  type="checkbox"
                  class="checkbox checkbox-xs checkbox-info"
                />
                <span>在线设备 ({{ onlineCount }})</span>
              </span>
              <span class="size-2 rounded-full bg-emerald-500" />
            </label>
            <label class="flex cursor-pointer items-center justify-between">
              <span class="flex items-center gap-2">
                <input
                  v-model="showOffline"
                  type="checkbox"
                  class="checkbox checkbox-xs"
                />
                <span>离线设备 ({{ offlineCount }})</span>
              </span>
              <span class="bg-base-content/35 size-2 rounded-full" />
            </label>
            <label class="flex cursor-pointer items-center gap-2">
              <input
                v-model="onlyActiveTraffic"
                type="checkbox"
                class="checkbox checkbox-xs checkbox-info"
              />
              <span>仅看实时活跃流量</span>
            </label>
          </div>
        </div>
      </div>

      <!-- 底部图例 -->
      <div
        class="border-base-content/10 text-base-content/60 flex items-center justify-between border-t px-3.5 py-2.5 text-[11px]"
      >
        <span class="flex items-center gap-1.5">
          <span class="inline-block size-2 rounded-full bg-sky-500" />
          <span>实时流速粒子</span>
        </span>
        <span
          v-if="lastSyncLabel"
          class="font-mono opacity-75"
        >
          {{ lastSyncLabel }}
        </span>
      </div>
    </aside>

    <!-- 移动端遮罩 -->
    <div
      v-if="mobileFilterOpen"
      class="fixed inset-0 z-10 bg-black/30 md:hidden"
      @click="mobileFilterOpen = false"
    />

    <!-- 右侧主画布区 -->
    <div class="bg-base-200/35 relative flex flex-1 flex-col overflow-hidden">
      <!-- 顶部轻量状态条 -->
      <div
        class="pointer-events-none absolute top-3 right-3 left-3 z-10 flex items-center justify-between gap-2"
      >
        <button
          type="button"
          class="btn btn-sm bg-base-100/90 border-base-content/10 pointer-events-auto shadow-xs md:hidden"
          @click="mobileFilterOpen = true"
        >
          筛选 ({{ visibleClientCount }})
        </button>

        <div
          class="bg-base-100/90 border-base-content/10 pointer-events-auto mx-auto flex items-center gap-2.5 rounded-full border px-3.5 py-1 text-xs shadow-xs backdrop-blur-xs"
        >
          <span class="flex items-center gap-1.5 font-medium">
            <span
              class="size-2 rounded-full"
              :class="error ? 'bg-error' : 'bg-emerald-500'"
            />
            <span>{{ error ? '连接异常' : '实时拓扑' }}</span>
          </span>
          <span class="text-base-content/30">|</span>
          <span class="text-base-content/75 font-mono">
            ↑ {{ formatRate(routerRates.up) }} · ↓ {{ formatRate(routerRates.down) }}
          </span>
          <template v-if="snapshot?.wan_ip">
            <span class="text-base-content/30 hidden sm:inline">|</span>
            <span class="text-base-content/60 hidden font-mono sm:inline">
              WAN {{ snapshot.wan_ip }}
            </span>
          </template>
        </div>

        <button
          type="button"
          class="btn btn-xs bg-base-100/90 border-base-content/10 pointer-events-auto shadow-xs"
          :disabled="busy"
          @click="reload(true)"
        >
          {{ busy ? '刷新中…' : '刷新' }}
        </button>
      </div>

      <!-- 错误提示 -->
      <div
        v-if="error && !snapshot"
        class="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center"
      >
        <p class="text-error text-sm font-medium">{{ error }}</p>
        <button
          type="button"
          class="btn btn-sm btn-primary"
          @click="reload(true)"
        >
          重试加载
        </button>
      </div>

      <!-- 交互画布 -->
      <div
        v-else
        ref="viewportRef"
        class="relative flex-1 cursor-grab overflow-hidden select-none active:cursor-grabbing"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
        @wheel.prevent="onWheel"
        @click="onViewportClick"
      >
        <!-- 粒子动画画布（跟随缩放和平移） -->
        <canvas
          ref="canvasRef"
          class="pointer-events-none absolute inset-0 h-full w-full"
        />

        <!-- 拓扑连线与节点层 -->
        <div
          class="absolute top-0 left-0 origin-top-left will-change-transform"
          :style="transformStyle"
        >
          <!-- SVG 贝塞尔连线 -->
          <svg
            class="pointer-events-none overflow-visible"
            :width="layout.width"
            :height="layout.height"
          >
            <g
              v-for="edge in layout.edges"
              :key="edge.id"
            >
              <!-- 柔和宽光带（宽度随实时速率平滑变化） -->
              <path
                :d="edge.path"
                fill="none"
                class="transition-[stroke-width,stroke-opacity] duration-500"
                :stroke="edge.offline ? 'currentColor' : '#38bdf8'"
                :stroke-opacity="edge.offline ? 0.14 : edge.rate >= 128 ? 0.22 : 0.12"
                :stroke-width="edge.ribbonWidth"
                stroke-linecap="round"
              />
              <!-- 中心细轨道 -->
              <path
                :d="edge.path"
                fill="none"
                class="transition-[stroke-opacity] duration-500"
                :stroke="edge.offline ? 'currentColor' : '#0ea5e9'"
                :stroke-opacity="edge.offline ? 0.22 : edge.rate >= 128 ? 0.38 : 0.2"
                :stroke-width="edge.offline ? 1.2 : 1.2"
                :stroke-dasharray="edge.offline ? '4 4' : undefined"
              />
            </g>
          </svg>

          <!-- 节点渲染层 -->
          <div
            v-for="node in layout.nodes"
            :key="node.id"
            class="absolute rounded-2xl px-2 py-1.5 transition-colors"
            :class="node.kind !== 'wan' && 'hover:bg-base-100/65 cursor-pointer'"
            :style="{
              left: `${node.x}px`,
              top: `${node.y}px`,
              transform: 'translate(-50%, -50%)',
            }"
            @click.stop="onNodeClick(node)"
          >
            <!-- 1. WAN / 互联网节点 -->
            <div
              v-if="node.kind === 'wan'"
              class="flex flex-col items-center gap-1.5 text-center"
            >
              <div
                class="bg-base-100 border-base-content/15 flex size-13 items-center justify-center rounded-full border shadow-xs"
              >
                <GlobeAltIcon class="size-7 text-sky-500" />
              </div>
              <div class="text-sm font-semibold whitespace-nowrap">{{ node.label }}</div>
              <div
                v-if="node.sublabel"
                class="text-base-content/60 font-mono text-xs whitespace-nowrap"
              >
                {{ node.sublabel }}
              </div>
            </div>

            <!-- 2. 主路由 / AP 节点 -->
            <div
              v-else-if="node.kind === 'router' || node.kind === 'ap'"
              class="group relative flex flex-col items-center gap-1 text-center"
            >
              <div class="relative flex items-center">
                <div
                  class="bg-base-100 flex items-center justify-center rounded-xl border shadow-xs transition-colors"
                  :class="[
                    node.kind === 'router'
                      ? 'h-12 w-16 border-sky-500/40'
                      : 'border-base-content/15 h-13 w-11',
                    selectedNode?.id === node.id
                      ? 'ring-info ring-2'
                      : 'group-hover:border-info/60',
                  ]"
                >
                  <!-- 主路由横向交换机造型 -->
                  <svg
                    v-if="node.kind === 'router'"
                    viewBox="0 0 40 24"
                    class="text-base-content/85 h-7 w-10"
                    fill="none"
                  >
                    <rect
                      x="2"
                      y="5"
                      width="36"
                      height="14"
                      rx="3"
                      fill="currentColor"
                      fill-opacity="0.14"
                      stroke="currentColor"
                      stroke-width="1.6"
                    />
                    <circle
                      cx="9"
                      cy="12"
                      r="1.8"
                      fill="#10b981"
                    />
                    <rect
                      x="15"
                      y="10"
                      width="4"
                      height="4"
                      rx="0.8"
                      fill="currentColor"
                      fill-opacity="0.7"
                    />
                    <rect
                      x="21"
                      y="10"
                      width="4"
                      height="4"
                      rx="0.8"
                      fill="currentColor"
                      fill-opacity="0.7"
                    />
                    <rect
                      x="27"
                      y="10"
                      width="4"
                      height="4"
                      rx="0.8"
                      fill="currentColor"
                      fill-opacity="0.7"
                    />
                  </svg>
                  <!-- 卫星 AP 立式造型 -->
                  <svg
                    v-else
                    viewBox="0 0 24 32"
                    class="text-base-content/80 h-8 w-6"
                    fill="none"
                  >
                    <rect
                      x="4"
                      y="3"
                      width="16"
                      height="26"
                      rx="3"
                      fill="currentColor"
                      fill-opacity="0.14"
                      stroke="currentColor"
                      stroke-width="1.6"
                    />
                    <circle
                      cx="12"
                      cy="23"
                      r="1.6"
                      fill="#10b981"
                    />
                    <path
                      d="M8.5 11.5a5 5 0 0 1 7 0M10.2 14a2.6 2.6 0 0 1 3.6 0"
                      stroke="currentColor"
                      stroke-width="1.4"
                      stroke-linecap="round"
                    />
                  </svg>
                </div>

                <!-- 折叠/展开圆钮 -->
                <button
                  v-if="node.collapsible"
                  type="button"
                  class="bg-info text-info-content hover:bg-info/90 absolute -right-3.5 flex size-6 items-center justify-center rounded-full text-sm leading-none font-bold shadow-xs"
                  :title="node.collapsed ? '展开子节点' : '折叠子节点'"
                  @pointerdown.stop
                  @click.stop="toggleCollapse(node.id)"
                >
                  {{ node.collapsed ? '+' : '−' }}
                </button>
              </div>

              <div class="max-w-44 truncate text-sm font-semibold">{{ node.label }}</div>
              <div
                v-if="node.sublabel"
                class="text-base-content/60 text-xs whitespace-nowrap"
              >
                {{ node.sublabel }}
              </div>
              <div class="font-mono text-xs whitespace-nowrap text-sky-600 dark:text-sky-400">
                ↑ {{ formatRate(node.upBps) }} · ↓ {{ formatRate(node.downBps) }}
              </div>
            </div>

            <!-- 3. 聚合分组胶囊节点 -->
            <div
              v-else-if="node.kind === 'group'"
              class="flex flex-col items-center gap-1"
            >
              <div
                class="bg-base-100 flex items-center gap-2 rounded-full border py-1.5 pr-1.5 pl-3 shadow-xs transition-colors"
                :class="
                  selectedNode?.id === node.id
                    ? 'border-info ring-info/40 ring-2'
                    : 'border-base-content/15 hover:border-info/50'
                "
              >
                <span
                  class="flex size-6 shrink-0 items-center justify-center rounded-full text-white"
                  :style="{ backgroundColor: node.accent || '#0ea5e9' }"
                >
                  <component
                    :is="groupIcon(node.groupKey)"
                    class="size-3.5"
                  />
                </span>
                <span class="text-[13px] font-medium whitespace-nowrap">{{ node.label }}</span>
                <span
                  class="bg-base-200 text-base-content/75 rounded-full px-2 py-0.5 font-mono text-xs"
                >
                  {{ node.count }}
                </span>
                <button
                  type="button"
                  class="bg-info text-info-content hover:bg-info/90 flex size-6 shrink-0 items-center justify-center rounded-full text-sm leading-none font-bold"
                  :title="node.collapsed ? '展开终端' : '折叠终端'"
                  @pointerdown.stop
                  @click.stop="toggleCollapse(node.id)"
                >
                  {{ node.collapsed ? '+' : '−' }}
                </button>
              </div>
              <div class="font-mono text-xs whitespace-nowrap text-sky-600/90 dark:text-sky-400/90">
                ↑ {{ formatRate(node.upBps) }} · ↓ {{ formatRate(node.downBps) }}
              </div>
            </div>

            <!-- 4. 终端设备节点 -->
            <div
              v-else
              class="group flex flex-col items-center gap-1 text-center"
              :class="!node.online && 'opacity-55'"
            >
              <div
                class="bg-base-100 relative flex size-11 items-center justify-center rounded-xl border shadow-xs transition-all"
                :class="
                  selectedNode?.id === node.id
                    ? 'border-info ring-info/40 ring-2'
                    : 'border-base-content/15 group-hover:border-info/60'
                "
              >
                <component
                  :is="deviceIcon(node.deviceKind)"
                  class="size-5.5"
                  :class="node.online ? 'text-base-content/85' : 'text-base-content/45'"
                />
                <span
                  class="border-base-100 absolute -top-0.5 -right-0.5 size-3 rounded-full border-2"
                  :class="node.online ? 'bg-emerald-500' : 'bg-base-content/35'"
                />
              </div>
              <div class="max-w-44 truncate text-[13px] font-semibold">
                {{ node.label }}
              </div>
              <div class="text-base-content/60 max-w-44 truncate text-xs">
                {{ node.sublabel }}
              </div>
              <div
                v-if="node.upBps > 0 || node.downBps > 0"
                class="font-mono text-xs whitespace-nowrap text-sky-600 dark:text-sky-400"
              >
                ↑ {{ formatRate(node.upBps) }} · ↓ {{ formatRate(node.downBps) }}
              </div>
              <div
                v-else
                class="text-base-content/45 font-mono text-xs whitespace-nowrap"
              >
                {{ node.online ? '空闲' : '离线' }}
              </div>
            </div>
          </div>
        </div>

        <!-- 右下角操作提示与当前缩放比 -->
        <div
          class="bg-base-100/85 border-base-content/10 text-base-content/60 pointer-events-none absolute right-4 bottom-4 z-10 hidden items-center gap-2 rounded-full border px-3 py-1 text-[11px] backdrop-blur-xs sm:flex"
        >
          <span>拖拽 / 双指平移 · 捏合或 Ctrl+滚轮缩放</span>
          <span class="text-base-content/30">|</span>
          <span class="font-mono">{{ Math.round(scale * 100) }}%</span>
        </div>

        <!-- 左下角画布控制条 -->
        <div
          class="bg-base-100/95 border-base-content/10 absolute bottom-4 left-4 z-10 flex flex-col gap-1 rounded-xl border p-1 shadow-sm backdrop-blur-xs"
          @pointerdown.stop
          @click.stop
        >
          <button
            type="button"
            class="btn btn-ghost btn-xs btn-square"
            title="全部展开"
            @click="expandAll"
          >
            <ArrowsPointingOutIcon class="size-3.5" />
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-xs btn-square"
            title="折叠终端分组"
            @click="collapseGroups"
          >
            <ArrowsPointingInIcon class="size-3.5" />
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-xs btn-square"
            title="居中适配"
            @click="fitView(false)"
          >
            <ViewfinderCircleIcon class="size-3.5" />
          </button>
          <div class="bg-base-content/10 my-0.5 h-px w-full" />
          <button
            type="button"
            class="btn btn-ghost btn-xs btn-square font-mono text-sm"
            title="放大"
            @click="zoomBy(1.18)"
          >
            +
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-xs btn-square font-mono text-sm"
            title="缩小"
            @click="zoomBy(1 / 1.18)"
          >
            −
          </button>
        </div>

        <!-- 右上角节点详情浮卡 -->
        <div
          v-if="selectedNode && selectedNode.kind !== 'wan'"
          class="bg-base-100/95 border-base-content/12 absolute top-14 right-4 z-20 w-72 rounded-xl border p-3.5 text-xs shadow-lg backdrop-blur-xs"
          @pointerdown.stop
          @click.stop
        >
          <div class="mb-2 flex items-start justify-between gap-2">
            <div class="min-w-0">
              <div class="truncate text-sm font-semibold">{{ selectedNode.label }}</div>
              <div class="text-base-content/55 mt-0.5 text-[11px]">
                {{
                  selectedNode.sublabel || (selectedNode.kind === 'router' ? '主路由网关' : '节点')
                }}
              </div>
            </div>
            <button
              type="button"
              class="btn btn-ghost btn-xs btn-square"
              @click="selectedNode = null"
            >
              ✕
            </button>
          </div>

          <dl class="divide-base-content/8 divide-y text-[11px]">
            <div
              v-if="selectedNode.ip"
              class="flex justify-between py-1.5"
            >
              <dt class="text-base-content/60">IP 地址</dt>
              <dd class="font-mono">{{ selectedNode.ip }}</dd>
            </div>
            <div
              v-if="selectedNode.mac"
              class="flex justify-between py-1.5"
            >
              <dt class="text-base-content/60">MAC 地址</dt>
              <dd class="font-mono uppercase">{{ selectedNode.mac }}</dd>
            </div>
            <div
              v-if="selectedNode.vendor"
              class="flex justify-between py-1.5"
            >
              <dt class="text-base-content/60">硬件厂商</dt>
              <dd class="font-medium">{{ selectedNode.vendor }}</dd>
            </div>
            <div
              v-if="selectedNode.band"
              class="flex justify-between py-1.5"
            >
              <dt class="text-base-content/60">接入方式</dt>
              <dd>
                {{ selectedNode.band }}
                <span
                  v-if="selectedNode.rssi !== null && selectedNode.rssi !== undefined"
                  class="text-base-content/60 ml-1 font-mono"
                >
                  ({{ selectedNode.rssi }} dBm)
                </span>
              </dd>
            </div>
            <div class="flex justify-between py-1.5">
              <dt class="text-base-content/60">实时速率</dt>
              <dd class="font-mono text-sky-600 dark:text-sky-400">
                ↑ {{ formatRate(selectedNode.upBps) }} · ↓ {{ formatRate(selectedNode.downBps) }}
              </dd>
            </div>
            <div
              v-if="selectedNode.recentHosts?.length"
              class="py-1.5"
            >
              <dt class="text-base-content/60 mb-1">近 24h 访问域名线索</dt>
              <dd class="flex flex-wrap gap-1">
                <span
                  v-for="h in selectedNode.recentHosts"
                  :key="h"
                  class="bg-base-200 text-base-content/80 max-w-full truncate rounded px-1.5 py-0.5 font-mono text-[10px]"
                  :title="h"
                >
                  {{ h }}
                </span>
              </dd>
            </div>
          </dl>

          <!-- 终端 / 路由器 / AP 就地编辑名称与分类 -->
          <form
            v-if="
              selectedNode.kind === 'client' ||
              selectedNode.kind === 'router' ||
              selectedNode.kind === 'ap'
            "
            class="border-base-content/10 mt-2.5 flex flex-col gap-2 border-t pt-2.5"
            @submit.prevent="saveDeviceEdit"
          >
            <div class="text-base-content/60 text-[11px] font-medium">
              {{ selectedNode.kind === 'client' ? '补充 / 修改终端信息' : '修改路由 / AP 名称' }}
            </div>
            <div class="flex items-center gap-1.5">
              <input
                v-model.trim="editName"
                type="text"
                class="input input-xs input-bordered flex-1"
                :placeholder="
                  selectedNode.kind === 'client' ? '输入自定义设备名称' : '例如：BE88U-主 / 客厅 AP'
                "
                maxlength="100"
              />
              <button
                v-if="selectedNode.kind !== 'client'"
                type="submit"
                class="btn btn-xs btn-primary"
                :disabled="savingEdit || !editName"
              >
                {{ savingEdit ? '保存中…' : '保存' }}
              </button>
            </div>
            <div
              v-if="selectedNode.kind === 'client'"
              class="flex items-center gap-1.5"
            >
              <select
                v-model="editCategory"
                class="select select-xs select-bordered flex-1"
                aria-label="设备分类"
              >
                <option value="personal">个人终端</option>
                <option value="media">影音与音频</option>
                <option value="server">服务器与网络</option>
                <option value="iot">智能家居 IoT</option>
                <option value="other">其他终端</option>
              </select>
              <button
                type="submit"
                class="btn btn-xs btn-primary"
                :disabled="savingEdit || !editName"
              >
                {{ savingEdit ? '保存中…' : '保存' }}
              </button>
            </div>
            <p
              v-if="editFeedback"
              class="text-[11px]"
              :class="editFeedbackError ? 'text-error' : 'text-success'"
            >
              {{ editFeedback }}
            </p>
          </form>

          <div
            v-if="selectedNode.kind === 'client' && selectedNode.ip"
            class="mt-2.5 flex justify-end"
          >
            <button
              type="button"
              class="btn btn-xs btn-soft btn-info"
              @click="jumpToConnections(selectedNode.ip)"
            >
              查看实时连接 →
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { usePaddingForViews } from '@/composables/use-padding-for-views'
import { ROUTE_NAME } from '@/constant'
import { ensureAutoStats, statsRequest } from '@/store/traffic-stats'
import {
  ArrowsPointingInIcon,
  ArrowsPointingOutIcon,
  ClockIcon,
  ComputerDesktopIcon,
  CpuChipIcon,
  DevicePhoneMobileIcon,
  DeviceTabletIcon,
  GlobeAltIcon,
  HomeModernIcon,
  LinkIcon,
  MagnifyingGlassIcon,
  ServerStackIcon,
  TvIcon,
  ViewfinderCircleIcon,
  WifiIcon,
} from '@heroicons/vue/24/outline'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

interface TopologyAP {
  id: string
  mac: string
  name: string
  ip: string
  is_primary: boolean
  uplink: string
}

interface TopologyClient {
  id: string
  mac: string
  ip: string
  ips?: string[]
  name: string
  ap_id: string
  band: string
  rssi: number | null
  online: boolean
  category: 'personal' | 'media' | 'iot' | 'server' | 'other'
  device_kind: string
  vendor?: string
  recent_hosts?: string[]
  up_bps: number
  down_bps: number
  last_seen: number
}

interface TopologyResponse {
  generated_at: number
  topology_updated_at: number
  wan_ip: string
  router: TopologyAP & { up_bps: number; down_bps: number }
  aps: TopologyAP[]
  clients: TopologyClient[]
}

interface LayoutNode {
  id: string
  kind: 'wan' | 'router' | 'ap' | 'group' | 'client'
  label: string
  sublabel?: string
  x: number
  y: number
  upBps: number
  downBps: number
  online: boolean
  collapsible?: boolean
  collapsed?: boolean
  count?: number
  accent?: string
  groupKey?: string
  deviceKind?: string
  deviceId?: string
  category?: TopologyClient['category']
  ip?: string
  ips?: string[]
  mac?: string
  vendor?: string
  recentHosts?: string[]
  band?: string
  rssi?: number | null
}

interface LayoutEdge {
  id: string
  x1: number
  y1: number
  x2: number
  y2: number
  cx1: number
  cy1: number
  cx2: number
  cy2: number
  path: string
  rate: number
  ribbonWidth: number
  offline: boolean
}

interface TreeItem {
  id: string
  kind: LayoutNode['kind']
  label: string
  sublabel?: string
  upBps: number
  downBps: number
  online: boolean
  collapsible?: boolean
  count?: number
  accent?: string
  groupKey?: string
  deviceKind?: string
  deviceId?: string
  category?: TopologyClient['category']
  ip?: string
  ips?: string[]
  mac?: string
  vendor?: string
  recentHosts?: string[]
  band?: string
  rssi?: number | null
  children: TreeItem[]
}

const CATEGORY_META: Record<string, { label: string; color: string; order: number }> = {
  personal: { label: '个人终端', color: '#0ea5e9', order: 1 },
  media: { label: '影音与音频', color: '#8b5cf6', order: 2 },
  server: { label: '服务器与网络', color: '#10b981', order: 3 },
  iot: { label: '智能家居 IoT', color: '#f59e0b', order: 4 },
  other: { label: '其他终端', color: '#64748b', order: 5 },
}

const BAND_META: Record<string, { label: string; color: string; order: number }> = {
  '6G': { label: '6 GHz', color: '#6366f1', order: 1 },
  '5G': { label: '5 GHz', color: '#0ea5e9', order: 2 },
  '2.4G': { label: '2.4 GHz', color: '#f59e0b', order: 3 },
  有线: { label: '有线直连 (ETH)', color: '#10b981', order: 4 },
  未知: { label: '离线 / 未知', color: '#94a3b8', order: 5 },
}

const { padding } = usePaddingForViews()
const router = useRouter()

const snapshot = ref<TopologyResponse | null>(null)
const busy = ref(false)
const error = ref('')
const searchText = ref('')
const groupMode = ref<'category' | 'band'>('category')
const scopeFilter = ref('all')
const showOnline = ref(true)
const showOffline = ref(false)
const onlyActiveTraffic = ref(false)
const mobileFilterOpen = ref(false)
const selectedNode = ref<LayoutNode | null>(null)
const editName = ref('')
const editCategory = ref<TopologyClient['category']>('other')
const savingEdit = ref(false)
const editFeedback = ref('')
const editFeedbackError = ref(false)
const collapsedIds = ref<Set<string>>(new Set())
const hasInitializedFit = ref(false)

// 画布平移与缩放
const viewportRef = ref<HTMLDivElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const panX = ref(40)
const panY = ref(40)
const scale = ref(1)
let dragging = false
let draggedMoved = false
let activePointerId: number | null = null
let dragStartX = 0
let dragStartY = 0
let dragOriginX = 0
let dragOriginY = 0

const formatRate = (bps: number) => {
  if (!bps || bps < 1) return '0 B/s'
  const bits = bps * 8
  if (bits >= 1_000_000_000) return `${(bits / 1_000_000_000).toFixed(2)} Gbps`
  if (bits >= 1_000_000) return `${(bits / 1_000_000).toFixed(bits >= 100_000_000 ? 0 : 2)} Mbps`
  if (bits >= 1_000) return `${(bits / 1_000).toFixed(bits >= 100_000 ? 0 : 1)} Kbps`
  return `${Math.round(bits)} bps`
}

const deviceIcon = (kind?: string) => {
  switch (kind) {
    case 'laptop':
      return ComputerDesktopIcon
    case 'phone':
      return DevicePhoneMobileIcon
    case 'tablet':
      return DeviceTabletIcon
    case 'watch':
      return ClockIcon
    case 'tv':
      return TvIcon
    case 'server':
      return ServerStackIcon
    case 'iot':
      return HomeModernIcon
    default:
      return CpuChipIcon
  }
}

const groupIcon = (key?: string) => {
  switch (key) {
    case 'personal':
      return DevicePhoneMobileIcon
    case 'media':
      return TvIcon
    case 'server':
      return ServerStackIcon
    case 'iot':
      return HomeModernIcon
    case '有线':
    case 'primary-wired':
      return LinkIcon
    case '5G':
    case '2.4G':
    case '6G':
      return WifiIcon
    default:
      return CpuChipIcon
  }
}

const allClients = computed(() => snapshot.value?.clients ?? [])
const onlineCount = computed(() => allClients.value.filter((c) => c.online).length)
const offlineCount = computed(() => allClients.value.filter((c) => !c.online).length)

const routerRates = computed(() => ({
  up: snapshot.value?.router.up_bps ?? 0,
  down: snapshot.value?.router.down_bps ?? 0,
}))

const lastSyncLabel = computed(() => {
  const ts = snapshot.value?.generated_at
  if (!ts) return ''
  const d = new Date(ts * 1000)
  return d.toTimeString().slice(0, 8)
})

const scopeItems = computed(() => {
  const base = allClients.value.filter((c) => {
    if (!showOnline.value && c.online) return false
    if (!showOffline.value && !c.online) return false
    return true
  })
  const items = [
    { id: 'all', label: '全部终端', count: base.length },
    { id: 'band:5G', label: '5 GHz', count: base.filter((c) => c.band === '5G').length },
    { id: 'band:2.4G', label: '2.4 GHz', count: base.filter((c) => c.band === '2.4G').length },
    { id: 'band:有线', label: '有线直连', count: base.filter((c) => c.band === '有线').length },
  ]
  for (const ap of snapshot.value?.aps ?? []) {
    items.push({
      id: `ap:${ap.id}`,
      label: ap.name,
      count: base.filter((c) => c.ap_id === ap.id).length,
    })
  }
  return items
})

const filteredClients = computed(() => {
  const kw = searchText.value.toLowerCase()
  return allClients.value.filter((c) => {
    if (!showOnline.value && c.online) return false
    if (!showOffline.value && !c.online) return false
    if (onlyActiveTraffic.value && c.up_bps + c.down_bps < 128) return false
    if (scopeFilter.value.startsWith('band:')) {
      if (c.band !== scopeFilter.value.slice(5)) return false
    } else if (scopeFilter.value.startsWith('ap:')) {
      if (c.ap_id !== scopeFilter.value.slice(3)) return false
    }
    if (kw) {
      const hay = `${c.name} ${c.ip} ${c.mac} ${c.band}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

const visibleClientCount = computed(() => filteredClients.value.length)

const makeClientNode = (c: TopologyClient): TreeItem => ({
  id: `client:${c.id}`,
  kind: 'client',
  label: c.name,
  sublabel:
    c.band === '有线'
      ? `有线${c.ip ? ` · ${c.ip}` : ''}`
      : c.rssi !== null
        ? `${c.band} · ${c.rssi} dBm`
        : c.band,
  upBps: c.up_bps,
  downBps: c.down_bps,
  online: c.online,
  deviceKind: c.device_kind,
  deviceId: c.id,
  category: c.category,
  ip: c.ip,
  ips: c.ips,
  mac: c.mac,
  vendor: c.vendor,
  recentHosts: c.recent_hosts,
  band: c.band,
  rssi: c.rssi,
  children: [],
})

const buildGroupChildren = (prefix: string, clients: TopologyClient[]): TreeItem[] => {
  const buckets = new Map<string, TopologyClient[]>()
  for (const c of clients) {
    const key = groupMode.value === 'category' ? c.category : c.band
    const list = buckets.get(key)
    if (list) list.push(c)
    else buckets.set(key, [c])
  }
  const metaTable = groupMode.value === 'category' ? CATEGORY_META : BAND_META
  return [...buckets.entries()]
    .sort((a, b) => (metaTable[a[0]]?.order ?? 99) - (metaTable[b[0]]?.order ?? 99))
    .map(([key, list]) => {
      const meta = metaTable[key] ?? { label: key, color: '#64748b', order: 99 }
      const upBps = list.reduce((s, c) => s + c.up_bps, 0)
      const downBps = list.reduce((s, c) => s + c.down_bps, 0)
      return {
        id: `group:${prefix}:${key}`,
        kind: 'group' as const,
        label: meta.label,
        accent: meta.color,
        groupKey: key,
        count: list.length,
        upBps,
        downBps,
        online: list.some((c) => c.online),
        collapsible: true,
        children: list.map(makeClientNode),
      }
    })
}

const treeRoot = computed<TreeItem | null>(() => {
  const snap = snapshot.value
  if (!snap) return null
  const primary = snap.aps.find((a) => a.is_primary) ?? snap.aps[0]
  if (!primary) return null
  const clients = filteredClients.value

  const routerChildren: TreeItem[] = []

  // 主路由上的有线直连作为独立顶层分组，视觉上与参考图一致
  const primaryWired = clients.filter((c) => c.ap_id === primary.id && c.band === '有线')
  if (primaryWired.length > 0) {
    routerChildren.push({
      id: 'group:primary-wired',
      kind: 'group',
      label: '有线直连 (ETH)',
      accent: '#0ea5e9',
      groupKey: 'primary-wired',
      count: primaryWired.length,
      upBps: primaryWired.reduce((s, c) => s + c.up_bps, 0),
      downBps: primaryWired.reduce((s, c) => s + c.down_bps, 0),
      online: primaryWired.some((c) => c.online),
      collapsible: true,
      children: primaryWired.map(makeClientNode),
    })
  }

  // 主路由 Wi-Fi 与各卫星 AP 分支
  for (const ap of snap.aps) {
    const apClients = ap.is_primary
      ? clients.filter((c) => c.ap_id === ap.id && c.band !== '有线')
      : clients.filter((c) => c.ap_id === ap.id)
    if (
      apClients.length === 0 &&
      scopeFilter.value !== 'all' &&
      scopeFilter.value !== `ap:${ap.id}`
    ) {
      continue
    }
    if (ap.is_primary && apClients.length === 0) continue
    const groups = buildGroupChildren(ap.id, apClients)
    routerChildren.push({
      id: `branch:${ap.id}`,
      kind: 'ap',
      label: ap.is_primary ? `${ap.name} Wi-Fi` : ap.name,
      sublabel: ap.is_primary ? ap.ip : `${ap.uplink}${ap.ip ? ` · ${ap.ip}` : ''}`,
      upBps: apClients.reduce((s, c) => s + c.up_bps, 0),
      downBps: apClients.reduce((s, c) => s + c.down_bps, 0),
      online: true,
      collapsible: groups.length > 0,
      ip: ap.ip,
      mac: ap.mac,
      band: ap.uplink,
      children: groups,
    })
  }

  const routerNode: TreeItem = {
    id: `router:${primary.id}`,
    kind: 'router',
    label: primary.name,
    sublabel: primary.ip || '核心网关',
    upBps: snap.router.up_bps,
    downBps: snap.router.down_bps,
    online: true,
    collapsible: routerChildren.length > 0,
    ip: primary.ip,
    mac: primary.mac,
    band: 'WAN',
    children: routerChildren,
  }

  return {
    id: 'wan:root',
    kind: 'wan',
    label: 'Internet (WAN)',
    sublabel: snap.wan_ip || undefined,
    upBps: snap.router.up_bps,
    downBps: snap.router.down_bps,
    online: true,
    children: [routerNode],
  }
})

// 横向树自动布局（Reingold-Tilford 简化版：按叶子槽位自底向上居中）
const COL_X: Record<number, number> = {
  0: 100,
  1: 330,
  2: 610,
  3: 920,
  4: 1250,
}

const layout = computed<{
  nodes: LayoutNode[]
  edges: LayoutEdge[]
  width: number
  height: number
}>(() => {
  const root = treeRoot.value
  if (!root) return { nodes: [], edges: [], width: 1360, height: 680 }

  const nodes: LayoutNode[] = []
  const edges: LayoutEdge[] = []
  const leafGap = 128
  const padY = 88
  let cursorY = padY

  const visit = (item: TreeItem, depth: number): { x: number; y: number } => {
    const isCollapsed = collapsedIds.value.has(item.id)
    const visibleChildren = isCollapsed ? [] : item.children
    const x = COL_X[depth] ?? 100 + depth * 300
    let y: number

    if (visibleChildren.length === 0) {
      y = cursorY
      cursorY += leafGap
    } else {
      const childCoords = visibleChildren.map((child) => visit(child, depth + 1))
      y = (childCoords[0].y + childCoords[childCoords.length - 1].y) / 2
      for (let i = 0; i < visibleChildren.length; i++) {
        const child = visibleChildren[i]
        const pt = childCoords[i]
        const startX = x + (item.kind === 'group' ? 92 : item.kind === 'router' ? 44 : 34)
        const endX = pt.x - (child.kind === 'group' ? 92 : child.kind === 'client' ? 32 : 34)
        const dx = Math.max(40, (endX - startX) * 0.5)
        const cx1 = startX + dx
        const cy1 = y
        const cx2 = endX - dx
        const cy2 = pt.y
        const rate = child.upBps + child.downBps
        // 对数连续映射流带宽：空闲 2.5px -> Kbps 5~9px -> Mbps 11~18px -> 100Mbps+ 24px
        const ribbonWidth = !child.online
          ? 2
          : rate < 128
            ? 2.5
            : Math.min(24, Math.max(4, +(3.5 + Math.log10(rate / 128) * 4.6).toFixed(1)))
        edges.push({
          id: `${item.id}->${child.id}`,
          x1: startX,
          y1: y,
          x2: endX,
          y2: pt.y,
          cx1,
          cy1,
          cx2,
          cy2,
          path: `M ${startX} ${y} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${endX} ${pt.y}`,
          rate,
          ribbonWidth,
          offline: !child.online,
        })
      }
    }

    nodes.push({
      id: item.id,
      kind: item.kind,
      label: item.label,
      sublabel: item.sublabel,
      x,
      y,
      upBps: item.upBps,
      downBps: item.downBps,
      online: item.online,
      collapsible: item.collapsible,
      collapsed: isCollapsed,
      count: item.count,
      accent: item.accent,
      groupKey: item.groupKey,
      deviceKind: item.deviceKind,
      deviceId: item.deviceId,
      category: item.category,
      ip: item.ip,
      ips: item.ips,
      mac: item.mac,
      vendor: item.vendor,
      recentHosts: item.recentHosts,
      band: item.band,
      rssi: item.rssi,
    })

    return { x, y }
  }

  visit(root, 0)
  const maxX = nodes.reduce((m, n) => Math.max(m, n.x), 800) + 180
  const maxY = Math.max(520, cursorY + 40)
  return { nodes, edges, width: maxX, height: maxY }
})

const transformStyle = computed(() => ({
  transform: `translate(${panX.value}px, ${panY.value}px) scale(${scale.value})`,
}))

const toggleCollapse = (id: string) => {
  const next = new Set(collapsedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  collapsedIds.value = next
}

const expandAll = () => {
  collapsedIds.value = new Set()
  nextTick(() => fitView(false))
}

const collapseGroups = () => {
  const next = new Set<string>()
  const walk = (item: TreeItem | null) => {
    if (!item) return
    if (item.kind === 'group') next.add(item.id)
    for (const c of item.children) walk(c)
  }
  walk(treeRoot.value)
  collapsedIds.value = next
  nextTick(() => fitView(true))
}

const fitView = (keepReadable = false) => {
  const el = viewportRef.value
  if (!el) return
  const vw = el.clientWidth
  const vh = el.clientHeight
  if (!vw || !vh) return
  const { width, height } = layout.value
  const pad = 48
  const rawScale = Math.min((vw - pad * 2) / width, (vh - pad * 2) / height)
  const minScale = keepReadable ? (vw < 768 ? 0.72 : 0.85) : 0.45
  const nextScale = Math.min(1.1, Math.max(minScale, rawScale))
  scale.value = nextScale
  panX.value = Math.round(width * nextScale <= vw ? (vw - width * nextScale) / 2 : pad)
  panY.value = Math.round(
    height * nextScale <= vh
      ? (vh - height * nextScale) / 2
      : Math.max(56, (vh - height * nextScale) / 2),
  )
}

const zoomBy = (factor: number) => {
  const el = viewportRef.value
  if (!el) return
  const cx = el.clientWidth / 2
  const cy = el.clientHeight / 2
  const next = Math.min(2.2, Math.max(0.4, scale.value * factor))
  const ratio = next / scale.value
  panX.value = cx - (cx - panX.value) * ratio
  panY.value = cy - (cy - panY.value) * ratio
  scale.value = next
}

const onPointerDown = (e: PointerEvent) => {
  if (e.button !== 0) return
  dragging = true
  draggedMoved = false
  activePointerId = e.pointerId
  dragStartX = e.clientX
  dragStartY = e.clientY
  dragOriginX = panX.value
  dragOriginY = panY.value
}

const onPointerMove = (e: PointerEvent) => {
  if (!dragging) return
  const dx = e.clientX - dragStartX
  const dy = e.clientY - dragStartY
  if (!draggedMoved && Math.hypot(dx, dy) > 5) {
    draggedMoved = true
    if (activePointerId !== null && viewportRef.value) {
      try {
        viewportRef.value.setPointerCapture(activePointerId)
      } catch {
        // ignore if pointer already released
      }
    }
  }
  if (draggedMoved) {
    panX.value = dragOriginX + dx
    panY.value = dragOriginY + dy
  }
}

const onPointerUp = (e: PointerEvent) => {
  if (activePointerId !== null && viewportRef.value?.hasPointerCapture?.(e.pointerId)) {
    try {
      viewportRef.value.releasePointerCapture(e.pointerId)
    } catch {
      // ignore
    }
  }
  dragging = false
  activePointerId = null
}

const onViewportClick = () => {
  if (draggedMoved) {
    draggedMoved = false
    return
  }
  selectedNode.value = null
}

const onWheel = (e: WheelEvent) => {
  const el = viewportRef.value
  if (!el) return
  // 双指捏合（ctrlKey）或 Cmd/Ctrl + 滚轮：以指针为中心平滑缩放
  if (e.ctrlKey || e.metaKey) {
    const rect = el.getBoundingClientRect()
    const mx = e.clientX - rect.left
    const my = e.clientY - rect.top
    const factor = Math.min(1.16, Math.max(0.86, Math.exp(-e.deltaY * 0.008)))
    const next = Math.min(2.2, Math.max(0.4, scale.value * factor))
    const ratio = next / scale.value
    panX.value = mx - (mx - panX.value) * ratio
    panY.value = my - (my - panY.value) * ratio
    scale.value = next
    return
  }
  // 普通双指滑动 / 滚轮：原生平滑平移画布
  panX.value -= e.deltaX
  panY.value -= e.deltaY
}

const onNodeClick = (node: LayoutNode) => {
  if (draggedMoved) {
    draggedMoved = false
    return
  }
  selectedNode.value = node
  editName.value = node.label.replace(/\s+Wi-Fi$/, '')
  editCategory.value = node.category || 'other'
  editFeedback.value = ''
  editFeedbackError.value = false
}

const saveDeviceEdit = async () => {
  const node = selectedNode.value
  if (
    !node ||
    (node.kind !== 'client' && node.kind !== 'router' && node.kind !== 'ap') ||
    !editName.value
  ) {
    return
  }
  savingEdit.value = true
  editFeedback.value = ''
  editFeedbackError.value = false
  try {
    const isClient = node.kind === 'client'
    const rawId = node.deviceId || ''
    const devId = isClient
      ? rawId.startsWith('mac:')
        ? node.mac
          ? `auto:${node.mac}`
          : ''
        : rawId
      : node.mac
        ? `auto:${node.mac}`
        : ''
    const ips = isClient
      ? node.ips && node.ips.length > 0
        ? node.ips
        : node.ip
          ? [node.ip]
          : []
      : node.ip
        ? [node.ip]
        : []
    await statsRequest('devices', {
      id: devId,
      name: editName.value,
      ips,
      keep_ips: true,
      ...(isClient ? { category: editCategory.value } : {}),
    })
    editFeedback.value = '已保存并同步到全站'
    await reload(true)
    const updated = layout.value.nodes.find(
      (n) =>
        n.kind === node.kind && ((node.mac && n.mac === node.mac) || (node.ip && n.ip === node.ip)),
    )
    if (updated) selectedNode.value = updated
  } catch (e) {
    editFeedbackError.value = true
    editFeedback.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    savingEdit.value = false
  }
}

const jumpToConnections = (ip: string) => {
  router.push({ name: ROUTE_NAME.connections, query: { search: ip } })
}

// Canvas 流速粒子引擎（按实时速率动态控制密度和速度）
let rafId = 0
const evalCubic = (p0: number, p1: number, p2: number, p3: number, t: number) => {
  const u = 1 - t
  return u * u * u * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t * t * t * p3
}

const renderParticles = (ts: number) => {
  const canvas = canvasRef.value
  const vp = viewportRef.value
  if (canvas && vp) {
    const dpr = window.devicePixelRatio || 1
    const w = vp.clientWidth
    const h = vp.clientHeight
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
    }
    const ctx = canvas.getContext('2d')
    if (ctx) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      ctx.clearRect(0, 0, w, h)
      ctx.save()
      ctx.translate(panX.value, panY.value)
      ctx.scale(scale.value, scale.value)

      const sec = ts * 0.001
      for (const edge of layout.value.edges) {
        if (edge.offline) continue
        const rate = edge.rate
        const active = rate >= 128
        const count = !active
          ? 1
          : Math.min(36, Math.max(4, Math.round(3 + Math.log10(rate / 128 + 1) * 7.2)))
        const speed = !active ? 0.09 : Math.min(0.92, 0.2 + Math.log10(rate / 128 + 1) * 0.15)
        const spread = active ? Math.max(1.5, edge.ribbonWidth * 0.42) : 0.8

        for (let i = 0; i < count; i++) {
          const seed = (i * 0.6180339 + edge.id.length * 0.13) % 1
          const t = (sec * speed + seed) % 1
          const px = evalCubic(edge.x1, edge.cx1, edge.cx2, edge.x2, t)
          const py = evalCubic(edge.y1, edge.cy1, edge.cy2, edge.y2, t)
          const lane = ((i * 0.7548776) % 1) * 2 - 1
          const jitter = lane * spread + Math.sin(i * 12.7 + t * 6.28) * Math.min(2, spread * 0.25)
          const radius = active ? 1.45 + (i % 3) * 0.35 : 1.1
          ctx.beginPath()
          ctx.arc(px, py + jitter, radius, 0, Math.PI * 2)
          ctx.fillStyle = active
            ? i % 3 === 0
              ? 'rgba(37, 99, 235, 0.75)'
              : 'rgba(14, 165, 233, 0.65)'
            : 'rgba(56, 189, 248, 0.3)'
          ctx.fill()
        }
      }
      ctx.restore()
    }
  }
  rafId = requestAnimationFrame(renderParticles)
}

const initSmartCollapse = () => {
  const next = new Set<string>()
  const walk = (item: TreeItem | null) => {
    if (!item) return
    // 首屏默认折叠全部终端分组，呈现清晰清爽的宏观拓扑，点 + 按需展开对应分组
    if (item.kind === 'group') {
      next.add(item.id)
    }
    for (const c of item.children) walk(c)
  }
  walk(treeRoot.value)
  collapsedIds.value = next
}

const reload = async (manual = false) => {
  if (manual) busy.value = true
  try {
    await ensureAutoStats()
    const res = await statsRequest<TopologyResponse>('topology')
    snapshot.value = res
    error.value = ''
    if (!hasInitializedFit.value) {
      hasInitializedFit.value = true
      await nextTick()
      initSmartCollapse()
      await nextTick()
      fitView(true)
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载拓扑数据失败'
  } finally {
    if (manual) busy.value = false
  }
}

watch([groupMode, scopeFilter], () => {
  nextTick(() => fitView(true))
})

let timer: number | undefined
const onVisibilityChange = () => {
  if (document.hidden) {
    if (rafId) {
      cancelAnimationFrame(rafId)
      rafId = 0
    }
  } else {
    reload(false)
    if (!rafId) rafId = requestAnimationFrame(renderParticles)
  }
}

onMounted(() => {
  reload(true)
  timer = window.setInterval(() => {
    if (!document.hidden) reload(false)
  }, 2000)
  rafId = requestAnimationFrame(renderParticles)
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
  if (rafId) cancelAnimationFrame(rafId)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>
