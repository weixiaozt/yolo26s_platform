<template>
  <div class="cls-annotator" tabindex="0" ref="rootRef" @keydown="onKD">
    <!-- 顶部 toolbar -->
    <div class="toolbar">
      <div class="toolbar-left">
        <el-button text @click="goBack"><el-icon><ArrowLeft /></el-icon> 返回项目</el-button>
        <el-divider direction="vertical" />
        <span class="title">分类标注 — {{ project?.name }}</span>
      </div>
      <div class="toolbar-center">
        <el-radio-group v-model="filter" size="small" aria-label="图像标注状态筛选" @change="reload">
          <el-radio-button label="all">全部</el-radio-button>
          <el-radio-button label="ok">OK</el-radio-button>
          <el-radio-button label="labeled">有标注</el-radio-button>
          <el-radio-button label="unlabeled">未标注</el-radio-button>
        </el-radio-group>
        <el-tag
          v-if="classFilters.length > 0"
          closable
          type="warning"
          effect="dark"
          size="default"
          @close="clearClassFilter"
          style="margin-left:8px"
        >
          仅看 {{ classFilterText }} ({{ totalItems }})
        </el-tag>
        <el-divider direction="vertical" />
        <span class="hint">
          点击选中（{{ selected.size }} / {{ items.length }}）·
          Ctrl/Shift 多选 ·
          <b>1-9</b> 数字键打标 ·
          <b>0</b> 清空标签 ·
          <b>Ctrl+A</b> 全选
        </span>
      </div>
      <div class="toolbar-right">
        <span class="save-indicator" :class="saveState">{{ saveStateText }}</span>
        <el-button size="small" @click="selectAll" :disabled="loading || items.length === 0">全选</el-button>
        <el-button size="small" @click="clearSelection" :disabled="selected.size === 0">取消选中</el-button>
      </div>
    </div>

    <div class="main">
      <!-- 缩略图网格 6×6 + 底部分页栏 -->
      <div class="grid-wrap">
        <div class="grid-container" ref="gridRef" v-loading="loading">
          <div v-if="items.length === 0 && !loading" class="empty">
            <el-empty :description="filter === 'all' && !classFilters.length ? '该项目暂无图片' : '此筛选下无图片'" />
          </div>
          <div class="grid">
            <div
              v-for="img in items"
              :key="img.id"
              :class="['cell', { selected: selected.has(img.id) }]"
              :style="{ borderColor: cellBorderColor(img) }"
              @click="onCellClick(img, $event)"
            >
              <img :src="thumbUrl(img.id)" loading="lazy" />
              <div class="cell-tag" v-if="img.class_id" :style="{ background: classColor(img.class_id) }">
                {{ classShortName(img.class_id) }}
              </div>
              <div class="cell-id">#{{ img.id }}</div>
            </div>
          </div>
        </div>
        <!-- 底部分页栏 -->
        <div class="pagination-bar" v-if="totalItems > 0">
          <el-pagination
            v-model:current-page="page"
            :page-size="pageSize"
            :total="totalItems"
            layout="total, prev, pager, next, jumper"
            :pager-count="9"
            background
            @current-change="onPageChange"
          />
          <span class="page-hint">每页 {{ pageSize }} 张 · 共 {{ Math.ceil(totalItems / pageSize) }} 页</span>
        </div>
      </div>

      <!-- 右侧类别面板 -->
      <div class="side">
        <div class="side-title">类别（按数字键快速打标）</div>
        <div class="folder-label-box">
          <el-button
            size="small"
            class="folder-label-btn"
            :loading="folderLabeling"
            @click="runFolderLabel"
          >
            按文件夹名标注
          </el-button>
          <div>仅处理未标注图片，不覆盖已有标签。</div>
        </div>
        <div class="infer-label-box">
          <div class="infer-label-title">推理标注</div>
          <el-select
            v-model="inferModelIdx"
            size="small"
            style="width:100%;margin-bottom:8px"
            :disabled="inferModels.length===0"
            placeholder="选择推理模型"
          >
            <el-option v-for="(m,i) in inferModels" :key="i" :label="m.label" :value="i" />
          </el-select>
          <label style="display:flex;align-items:center;gap:8px;margin-bottom:8px;font-size:12px">
            置信度
            <el-input-number v-model="inferConfidence" :min="0" :max="1" :step="0.05"
              :precision="2" :controls="false" size="small" aria-label="推理置信度" :disabled="inferLoading" />
          </label>
          <el-button
            type="primary"
            size="small"
            style="width:100%"
            :loading="inferLoading"
            :disabled="inferModels.length===0 || selected.size===0"
            @click="runInferClassSelected"
          >
            推理标注选中图
          </el-button>
          <div class="infer-label-tip">仅处理选中图片，跳过已有标签和低于置信度阈值的结果。</div>
        </div>
        <div class="filter-strip">
          <span>类别筛选</span>
          <b v-if="classFilters.length > 0">已选 {{ classFilters.length }} 类</b>
          <b v-else>全部类别</b>
          <el-button
            text
            size="small"
            type="warning"
            :disabled="classFilters.length === 0"
            @click="clearClassFilter"
          >
            清除
          </el-button>
        </div>
        <div class="class-list">
          <div
            v-for="(dc, idx) in defectClasses"
            :key="dc.id"
            :class="['class-row', { active: hoveredClass === dc.id, filtering: isClassFiltered(dc.id!) }]"
            @click="applyClass(dc.id!)"
            @mouseenter="hoveredClass = dc.id || null"
          >
            <el-checkbox
              class="class-filter-check"
              :model-value="isClassFiltered(dc.id!)"
              :title="isClassFiltered(dc.id!) ? `取消筛选 ${dc.name}` : `筛选 ${dc.name}`"
              @click.stop
              @change="toggleClassFilter(dc.id!)"
            />
            <span class="key-badge">{{ idx + 1 }}</span>
            <span class="cls-dot" :style="{ background: dc.color }"></span>
            <span class="cls-name">{{ dc.name }}</span>
            <span
              :class="['cls-count', { 'cls-count-active': isClassFiltered(dc.id!) }]"
              :title="isClassFiltered(dc.id!) ? '点击取消筛选' : `点击筛选 ${dc.name} 的图片`"
              @click.stop="toggleClassFilter(dc.id!)"
            >
              {{ classCounts.get(dc.id!) || 0 }}
            </span>
          </div>
          <div class="class-row clear-row" @click="applyClass(null)">
            <span class="key-badge">0</span>
            <span class="cls-dot" style="background:#666"></span>
            <span class="cls-name">清空标签</span>
          </div>
        </div>

        <div class="stats">
          <div class="stat-row"><span>总计</span><b>{{ stats.total }}</b></div>
          <div class="stat-row"><span>已标注</span><b style="color:#67C23A">{{ stats.labeled }}</b></div>
          <div class="stat-row"><span>未标注</span><b style="color:#909399">{{ stats.unlabeled }}</b></div>
          <div class="stat-row"><span>进度</span><b>{{ progressPct }}%</b></div>
          <el-progress :percentage="progressPct" :stroke-width="6" :show-text="false" />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { projectApi, type DefectClass, type ProjectStats } from '../api/project'
import { imageApi, type ImageInfo, type ImageListFilter } from '../api/image'
import { annotationApi, type InferenceModelInfo } from '../api/annotation'
import { useAnnotationPreferences } from '../composables/useAnnotationPreferences'

const props = defineProps<{ projectId: string }>()
const router = useRouter()
const rootRef = ref<HTMLElement>()
const gridRef = ref<HTMLElement>()

const project = ref<ProjectStats | null>(null)
const defectClasses = ref<DefectClass[]>([])
const items = ref<ImageInfo[]>([])
const selected = ref<Set<number>>(new Set())
const lastClickedId = ref<number | null>(null)
const filter = ref<ImageListFilter>('all')
const classFilters = ref<number[]>([])   // 按类别 id 多选筛选；空数组 = 不筛选
const loading = ref(false)
let pageRequestId = 0
const page = ref(1)
const pageSize = 36   // 6 × 6
const totalItems = ref(0)
const hoveredClass = ref<number | null>(null)

const classFilterText = computed(() => {
  if (classFilters.value.length === 0) return ''
  const names = classFilters.value
    .map(id => defectClasses.value.find(c => c.id === id)?.name || '')
    .filter(Boolean)
  if (names.length <= 2) return names.join('、')
  return `${names.slice(0, 2).join('、')} 等 ${names.length} 类`
})

const saveState = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')
const saveStateText = computed(() => ({ idle: '', saving: '保存中…', saved: '已保存', error: '保存失败' }[saveState.value]))
const folderLabeling = ref(false)
const { inferConfidence } = useAnnotationPreferences()
const inferModels = ref<InferenceModelInfo[]>([])
const inferModelIdx = ref(0)
const inferLoading = ref(false)
const selectedInferModel = computed(() => inferModels.value[inferModelIdx.value] || null)

const stats = computed(() => {
  const total = project.value?.total_images || 0
  const labeled = project.value?.labeled_count || 0
  return { total, labeled, unlabeled: total - labeled }
})
const progressPct = computed(() => stats.value.total ? Math.round(stats.value.labeled * 100 / stats.value.total) : 0)

// 全量类别统计（项目级，不是当前页）
const classCounts = ref<Map<number, number>>(new Map())
async function loadClassStats() {
  try {
    const { data } = await imageApi.getClassStats(parseInt(props.projectId))
    const m = new Map<number, number>()
    for (const [cid, cnt] of Object.entries(data.by_class || {})) {
      m.set(parseInt(cid), cnt as number)
    }
    classCounts.value = m
  } catch {}
}

async function loadInferModels() {
  try {
    const { data } = await annotationApi.listInferenceModels(parseInt(props.projectId))
    inferModels.value = data.filter(m => m.model_format === 'pytorch' && m.model_path?.endsWith('.pt'))
    inferModelIdx.value = 0
  } catch {
    inferModels.value = []
  }
}

function classColor(cid: number) {
  return defectClasses.value.find(c => c.id === cid)?.color || '#999'
}
function classShortName(cid: number) {
  const n = defectClasses.value.find(c => c.id === cid)?.name || ''
  return n.length > 6 ? n.slice(0, 6) : n
}
function cellBorderColor(img: ImageInfo) {
  if (selected.value.has(img.id)) return '#409EFF'
  if (img.class_id) return classColor(img.class_id)
  return 'transparent'
}
function thumbUrl(id: number) { return imageApi.getFileUrl(id, true) }

async function loadProject() {
  const { data } = await projectApi.get(parseInt(props.projectId))
  project.value = data
  defectClasses.value = data.defect_classes
  if (data.task_type !== 'cls') {
    ElMessage.warning('此页面仅适用分类项目')
    router.push(`/project/${props.projectId}`)
  }
}

async function loadPage() {
  const requestId = ++pageRequestId
  loading.value = true
  try {
    const params = {
      page: page.value,
      page_size: pageSize,
      classification_filter: filter.value === 'all' ? undefined : filter.value,
      class_ids: classFilters.value.length > 0 ? classFilters.value.join(',') : undefined,
    }
    const { data } = await imageApi.list(parseInt(props.projectId), params)
    if (requestId !== pageRequestId) return
    items.value = data.items
    totalItems.value = data.total
    if (gridRef.value) gridRef.value.scrollTop = 0
  } catch {
    if (requestId !== pageRequestId) return
    items.value = []
    totalItems.value = 0
    ElMessage.error('加载图像列表失败')
  } finally {
    if (requestId === pageRequestId) loading.value = false
  }
}

function isClassFiltered(cid: number) {
  return classFilters.value.includes(cid)
}

function toggleClassFilter(cid: number) {
  const set = new Set(classFilters.value)
  if (set.has(cid)) set.delete(cid)
  else set.add(cid)
  classFilters.value = Array.from(set)
  if (classFilters.value.length > 0) filter.value = 'all'
  page.value = 1
  clearSelection()
  loadPage()
}
function clearClassFilter() {
  classFilters.value = []
  page.value = 1
  clearSelection()
  loadPage()
}

async function reload() {
  classFilters.value = []
  page.value = 1
  clearSelection()
  await loadPage()
}

async function onPageChange(p: number) {
  page.value = p
  clearSelection()
  await loadPage()
}

function onCellClick(img: ImageInfo, e: MouseEvent) {
  if (e.shiftKey && lastClickedId.value !== null) {
    // 范围选
    const startIdx = items.value.findIndex(i => i.id === lastClickedId.value)
    const endIdx = items.value.findIndex(i => i.id === img.id)
    if (startIdx >= 0 && endIdx >= 0) {
      const [from, to] = startIdx < endIdx ? [startIdx, endIdx] : [endIdx, startIdx]
      for (let i = from; i <= to; i++) selected.value.add(items.value[i].id)
    }
  } else if (e.ctrlKey || e.metaKey) {
    // 多选切换
    if (selected.value.has(img.id)) selected.value.delete(img.id)
    else selected.value.add(img.id)
  } else {
    // 单选切换
    if (selected.value.has(img.id) && selected.value.size === 1) {
      selected.value.clear()
    } else {
      selected.value.clear()
      selected.value.add(img.id)
    }
  }
  lastClickedId.value = img.id
  // 触发 reactivity
  selected.value = new Set(selected.value)
}

function selectAll() {
  for (const img of items.value) selected.value.add(img.id)
  selected.value = new Set(selected.value)
}
function clearSelection() {
  selected.value = new Set()
  lastClickedId.value = null
}

async function applyClass(classId: number | null) {
  if (selected.value.size === 0) {
    ElMessage.info('请先选择图片')
    return
  }
  saveState.value = 'saving'
  const ids = Array.from(selected.value)
  try {
    await imageApi.batchSetClass(parseInt(props.projectId), ids, classId)
    // 更新本地状态
    for (const img of items.value) {
      if (selected.value.has(img.id)) {
        img.class_id = classId
        if (img.status !== 'reviewed') {
          img.status = classId ? 'labeled' : 'unlabeled'
        }
      }
    }
    saveState.value = 'saved'
    setTimeout(() => { if (saveState.value === 'saved') saveState.value = 'idle' }, 1500)
    // 刷项目统计（标注计数变化）+ 全量类别计数
    await loadProject()
    await loadClassStats()
    if (classFilters.value.length > 0 || filter.value !== 'all') {
      selected.value.clear()
      selected.value = new Set()
      await loadPage()
    }
  } catch (e: any) {
    saveState.value = 'error'
    ElMessage.error('打标失败：' + (e?.response?.data?.detail || e?.message || ''))
  }
}

async function runInferClassSelected() {
  if (inferLoading.value) return
  if (!Number.isFinite(inferConfidence.value) || inferConfidence.value < 0 || inferConfidence.value > 1) {
    ElMessage.warning('请输入 0～1 之间的推理置信度')
    return
  }
  if (selected.value.size === 0) {
    ElMessage.info('请先选择要推理标注的图片')
    return
  }
  if (!selectedInferModel.value) {
    ElMessage.warning('当前项目没有可用的 best.pt 模型')
    return
  }

  try {
    await ElMessageBox.confirm(
      `将对选中的 ${selected.value.size} 张图片执行分类推理标注，默认跳过已有标签的图片。`,
      '推理标注',
      { confirmButtonText: '开始标注', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }

  inferLoading.value = true
  try {
    const m = selectedInferModel.value
    const { data } = await annotationApi.inferClassBatch({
      project_id: parseInt(props.projectId),
      image_ids: Array.from(selected.value),
      task_id: m.task_id,
      model_path: m.model_path,
      only_unlabeled: true,
      conf: inferConfidence.value,
    })

    selected.value.clear()
    selected.value = new Set()
    await loadProject()
    await loadClassStats()
    await loadPage()

    ElMessage.success(
      `推理标注完成：更新 ${data.updated} 张，低置信度 ${data.skipped_low_confidence} 张，跳过已有 ${data.skipped_existing} 张，未匹配 ${data.skipped_unmatched} 张，失败 ${data.failed} 张`,
    )
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '推理标注失败')
  } finally {
    inferLoading.value = false
  }
}

async function runFolderLabel() {
  folderLabeling.value = true
  try {
    const { data } = await imageApi.labelByFolder(parseInt(props.projectId), true)
    const lines = [
      `已按文件夹名标注 ${data.updated} 张`,
      data.skipped ? `跳过 ${data.skipped} 张` : '',
      data.unknown_folders?.length ? `未匹配文件夹：${data.unknown_folders.slice(0, 8).join('、')}` : '',
    ].filter(Boolean)
    await loadProject()
    await loadClassStats()
    await loadPage()
    if (data.unknown_folders?.length) {
      ElMessage.warning(lines.join('；'))
    } else {
      ElMessage.success(lines.join('；') || '没有需要标注的图片')
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '按文件夹名标注失败')
  } finally {
    folderLabeling.value = false
  }
}

function onKD(e: KeyboardEvent) {
  if (loading.value) return
  if (e.ctrlKey && (e.key === 'a' || e.key === 'A')) {
    e.preventDefault()
    selectAll()
    return
  }
  if (e.key === 'Escape') {
    clearSelection()
    return
  }
  if (e.key >= '0' && e.key <= '9') {
    e.preventDefault()
    const idx = parseInt(e.key)
    if (idx === 0) {
      applyClass(null)
    } else if (idx >= 1 && idx <= defectClasses.value.length) {
      applyClass(defectClasses.value[idx - 1].id!)
    }
  }
}

function goBack() { router.push(`/project/${props.projectId}`) }

onMounted(async () => {
  await loadProject()
  await loadInferModels()
  if (project.value?.task_type === 'cls') {
    await loadPage()
    await loadClassStats()
  }
  rootRef.value?.focus()
})
onBeforeUnmount(() => {})
</script>

<style scoped>
.cls-annotator { display: flex; flex-direction: column; height: 100vh; background: #1a1a1a; color: #ddd; outline: none; }
.toolbar { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; background: #2d2d2d; border-bottom: 1px solid #444; flex-wrap: wrap; gap: 8px; }
.toolbar-left, .toolbar-center, .toolbar-right { display: flex; align-items: center; gap: 8px; }
.title { font-weight: 600; font-size: 14px; }
.hint { font-size: 12px; color: #aaa; }
.save-indicator { font-size: 12px; min-width: 60px; text-align: right; }
.save-indicator.saving { color: #909399; }
.save-indicator.saved { color: #67C23A; }
.save-indicator.error { color: #F56C6C; }

.main { display: flex; flex: 1; overflow: hidden; }

.grid-wrap { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.grid-container { flex: 1; overflow-y: auto; padding: 12px; }
.empty { padding: 60px 0; }
.grid {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  grid-auto-rows: 1fr;
  gap: 8px;
}

.pagination-bar {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 16px;
  padding: 10px 12px;
  background: #2d2d2d;
  border-top: 1px solid #444;
  flex-shrink: 0;
}
.page-hint { font-size: 12px; color: #888; }
/* element-plus 分页器深色适配 */
.pagination-bar :deep(.el-pagination) { color: #ccc; }
.pagination-bar :deep(.el-pagination button),
.pagination-bar :deep(.el-pager li) {
  background-color: #3a3a3a !important;
  color: #ccc !important;
}
.pagination-bar :deep(.el-pager li.is-active) {
  background-color: #409EFF !important;
  color: #fff !important;
}
.pagination-bar :deep(.el-pagination__total),
.pagination-bar :deep(.el-pagination__jump) { color: #aaa; }
.pagination-bar :deep(.el-pagination__editor.el-input .el-input__wrapper) {
  background-color: #3a3a3a;
  box-shadow: 0 0 0 1px #555 inset;
}
.pagination-bar :deep(.el-pagination__editor.el-input .el-input__inner) { color: #ddd; }
.cell {
  position: relative;
  aspect-ratio: 1 / 1;
  background: #2a2a2a;
  border: 3px solid transparent;
  border-radius: 6px;
  overflow: hidden;
  cursor: pointer;
  transition: transform .1s, border-color .15s;
}
.cell:hover { transform: scale(1.02); }
.cell.selected {
  box-shadow: 0 0 0 2px #409EFF;
}
.cell img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cell-tag {
  position: absolute;
  top: 4px; left: 4px;
  padding: 2px 6px;
  border-radius: 3px;
  font-size: 10px;
  color: #fff;
  font-weight: 600;
  text-shadow: 0 1px 2px rgba(0,0,0,.6);
  max-width: calc(100% - 8px);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.cell-id { position: absolute; bottom: 2px; right: 4px; font-size: 9px; color: rgba(255,255,255,.7); text-shadow: 0 1px 1px rgba(0,0,0,.5); }
.loading-row { text-align: center; color: #888; font-size: 12px; padding: 20px; }

.side { width: 260px; background: #252525; border-left: 1px solid #444; display: flex; flex-direction: column; padding: 12px; }
.side-title { font-weight: 600; font-size: 13px; color: #aaa; margin-bottom: 8px; }
.folder-label-box {
  padding: 8px 6px;
  margin-bottom: 10px;
  border: 1px solid #34465f;
  border-radius: 6px;
  background: #1f2d3d;
}
.folder-label-btn {
  width: 100%;
  margin-bottom: 6px;
}
.folder-label-box div {
  color: #8fa6bf;
  font-size: 11px;
  line-height: 1.4;
}
.infer-label-box {
  padding: 8px 6px;
  margin-bottom: 10px;
  border: 1px solid #34504a;
  border-radius: 6px;
  background: #1f332d;
}
.infer-label-title {
  color: #d8f3e6;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}
.infer-label-tip {
  margin-top: 6px;
  color: #8fbfaf;
  font-size: 11px;
  line-height: 1.4;
}
.filter-strip {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 8px;
  padding: 8px 6px;
  margin-bottom: 10px;
  border: 1px solid #3a3a3a;
  border-radius: 6px;
  background: #202020;
  color: #aaa;
  font-size: 12px;
}
.filter-strip b {
  min-width: 0;
  color: #E6A23C;
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.class-list { display: flex; flex-direction: column; gap: 4px; flex: 1; overflow-y: auto; }
.class-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 8px;
  border-radius: 6px;
  cursor: pointer;
  transition: background .12s;
  user-select: none;
}
.class-row:hover { background: #333; }
.class-row.active { background: #1a3a5c; }
.class-row.filtering { background: #4a3819; box-shadow: inset 3px 0 0 #E6A23C; }
.class-row.clear-row { margin-top: 6px; border-top: 1px dashed #555; padding-top: 12px; color: #888; }
.class-filter-check {
  flex: 0 0 auto;
  height: 18px;
}
.class-filter-check :deep(.el-checkbox__label) {
  display: none;
}
.class-filter-check :deep(.el-checkbox__inner) {
  width: 15px;
  height: 15px;
  border-color: #666;
  background: #303030;
}
.class-filter-check :deep(.el-checkbox__input.is-checked .el-checkbox__inner) {
  border-color: #E6A23C;
  background: #E6A23C;
}
.key-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px; height: 22px;
  border-radius: 4px;
  background: #555;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  border: 1px solid #777;
}
.cls-dot { width: 14px; height: 14px; border-radius: 3px; flex-shrink: 0; }
.cls-name { flex: 1; font-size: 13px; }
.cls-count {
  font-size: 12px; color: #888; min-width: 32px; text-align: right;
  padding: 2px 6px; border-radius: 10px;
  cursor: pointer; transition: all 0.15s;
}
.cls-count:hover {
  background: #409EFF; color: #fff; font-weight: 600;
}
.cls-count-active {
  background: #E6A23C !important; color: #fff !important; font-weight: 700;
}

.stats { margin-top: 16px; padding-top: 12px; border-top: 1px solid #333; }
.stat-row { display: flex; justify-content: space-between; font-size: 12px; padding: 3px 0; color: #aaa; }
.stat-row b { color: #ddd; }
</style>
