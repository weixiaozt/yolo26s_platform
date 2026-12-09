<template>
  <div class="annotator" tabindex="0" ref="rootRef">
    <div class="toolbar" role="region" aria-label="编辑操作区">
      <div class="toolbar-left">
        <el-button text @click="goBack"><el-icon><ArrowLeft /></el-icon> 返回</el-button>
        <el-divider direction="vertical" />
        <span class="filename" :title="currentImage?.filename">{{ currentImage?.filename }}</span>
        <el-tag :type="statusTagType" size="small" style="margin-left:8px">{{ statusLabel }}</el-tag>
      </div>
      <div class="toolbar-center">
        <el-radio-group v-model="currentTool" size="small" @change="onToolChange">
          <el-radio-button label="select" title="选择（快捷键 V）">选择</el-radio-button>
          <el-radio-button label="polygon">多边形</el-radio-button>
          <el-radio-button label="rect">矩形</el-radio-button>
          <el-radio-button label="brush">涂抹</el-radio-button>
          <el-radio-button label="circle">圆形</el-radio-button>
          <el-radio-button label="polyline">折线</el-radio-button>
          <el-radio-button label="eraser">擦除</el-radio-button>
          <el-radio-button label="boxEraser">框选擦除</el-radio-button>
        </el-radio-group>
        <el-divider direction="vertical" />
        <div v-if="showBrushSize" class="brush-size-ctrl">
          <span class="ctrl-label">{{ currentTool==='eraser'?'橡皮':'画笔' }}</span>
          <el-slider v-model="brushSize" :min="1" :max="500" :step="1" style="width:100px" />
          <el-input-number v-model="brushSize" :min="1" :max="500" :step="1" :controls="false" size="small" style="width:64px" />
          <span class="ctrl-value">px</span>
        </div>
        <el-divider direction="vertical" />
        <el-button size="small" :disabled="!canUndo || annotationEditsLocked" @click="undo">撤销</el-button>
        <el-button size="small" :disabled="!canRedo || annotationEditsLocked" @click="redo">重做</el-button>
        <el-button size="small" @click="zoomFit">适应窗口</el-button>
        <el-button size="small" title="向左旋转90°（仅旋转视图，保存坐标自动换算回原图）" @click="rotateView(-90)"><el-icon><RefreshLeft /></el-icon></el-button>
        <el-button size="small" title="向右旋转90°（快捷键 R）" @click="rotateView(90)"><el-icon><RefreshRight /></el-icon></el-button>
        <el-button size="small" type="danger" :disabled="annotations.length===0 || annotationEditsLocked" @click="clearAll">清空</el-button>
      </div>
      <div class="toolbar-status">
        <span class="save-indicator" :class="saveState">{{ saveStateText }}</span>
        <el-button v-if="currentImage && currentImage.status!=='labeled' && currentImage.status!=='reviewed'"
          class="status-action" type="primary" :loading="completingImage" :disabled="!canCompleteImage || annotationEditsLocked"
          title="保留已有标注，把图片状态改为已标注" @click="completeCurrentImage">完成标注</el-button>
        <el-button v-if="currentImage?.status!=='reviewed'" :disabled="!currentImage || annotationEditsLocked" @click="markAsOk"
          class="status-action" type="success">标注为OK</el-button>
        <el-button v-else :disabled="annotationEditsLocked" @click="unmarkOk" class="status-action" type="warning">取消OK</el-button>
      </div>
    </div>
    <div class="inference-toolbar" role="region" aria-label="推理功能区">
      <template v-if="inferenceRunning">
        <span class="preview-progress">{{ activeInferenceMode==='annotate'?'推理标注':'推理预览' }} {{ previewDone }}/{{ previewTotal }}</span>
        <el-button size="small" :disabled="previewStopRequested" @click="previewStopRequested=true">
          {{ previewStopRequested ? '正在停止' : '停止' }}
        </el-button>
      </template>
      <el-button size="small" :disabled="!inferModels.length || inferenceBusy" @click="previewDialogOpen=true">推理设置</el-button>
      <el-button size="small" type="primary" :loading="quickRun"
        :disabled="!currentImage || currentImage.status==='reviewed' || inferenceBusy"
        title="当前图 · 最新 best.pt · 置信度 0.35 · IoU 0.5"
        @click="runQuickInference">快速推理标注</el-button>
    </div>
    <div class="main-area">
      <div class="nav-panel">
        <div class="nav-header">
          <span>图像列表</span>
          <el-popover v-model:visible="filterOpen" trigger="click" placement="bottom-start" :width="300">
            <div class="image-filter-content">
              <span class="image-filter-label">标注状态</span>
              <el-radio-group v-model="imageFilter" size="small" aria-label="图像标注状态筛选">
                <el-radio-button label="all">全部</el-radio-button>
                <el-radio-button label="unlabeled">未标注</el-radio-button>
                <el-radio-button label="labeled">已标注</el-radio-button>
                <el-radio-button label="ok">OK</el-radio-button>
              </el-radio-group>
              <span class="image-filter-label">标注类别</span>
              <el-select v-model="imageClassFilter" size="small" :teleported="false" aria-label="图像标注类别筛选" class="image-filter-select">
                <el-option :value="0" label="全部标注类别" />
                <el-option v-for="cls in defectClasses" :key="cls.id" :value="cls.id" :label="cls.name" />
              </el-select>
              <span class="image-filter-label">推理类别</span>
              <el-select v-model="predictionClassFilter" size="small" :teleported="false" aria-label="图像推理类别筛选" class="image-filter-select">
                <el-option :value="0" label="全部推理类别" />
                <el-option v-for="cls in defectClasses" :key="cls.id" :value="cls.id" :label="cls.name" />
              </el-select>
              <small>推理类别按本页已有的预览结果筛选。</small>
              <el-button v-if="activeFilterCount" text size="small" @click="clearImageFilters">清除筛选</el-button>
            </div>
            <template #reference>
              <el-button size="small">筛选<span v-if="activeFilterCount"> · {{ activeFilterCount }}</span></el-button>
            </template>
          </el-popover>
        </div>
        <div class="nav-list">
          <div v-if="!filteredImageList.length" class="nav-empty">
            {{ !activeFilterCount ? '暂无图片' : '此筛选下无图片' }}
          </div>
          <div v-for="img in filteredImageList" :key="img.id" :class="['nav-item',{active:img.id===currentImageId},imgSC(img)]" @click="switchImage(img.id)">
            <img :src="getThumbUrl(img.id)" class="nav-thumb" loading="lazy" />
            <div class="nav-info">
              <div class="nav-filename">{{ img.filename }}</div>
              <div class="nav-status-row">
                <span :class="['status-dot','dot-'+img.status]"></span>
                <span class="nav-status-text">{{ stText(img.status) }}</span>
                <span v-if="img.annotation_count>0" class="nav-ann-count">{{ img.annotation_count }}</span>
              </div>
            </div>
          </div>
        </div>
        <div class="nav-footer">
          <el-button size="small" :disabled="!hasPrev" @click="prevImage">◀</el-button>
          <el-button size="small" :disabled="!hasNext" @click="nextImage">▶</el-button>
        </div>
      </div>
      <div class="canvas-area" ref="canvasAreaRef">
        <canvas ref="canvasEl" id="annotationCanvas"></canvas>
        <div v-if="toolHint" class="draw-hint">{{ toolHint }}</div>
      </div>
      <div class="side-panel">
        <div class="panel-section class-section">
          <div class="panel-title">当前类别</div>
          <div class="class-list">
            <div v-for="dc in defectClasses" :key="dc.id" :class="['class-item',{active:selectedClassId===dc.id}]" @click="selectedClassId=dc.id!">
              <span class="class-dot" :style="{background:dc.color}"></span>
              <span class="class-name">{{ dc.name }}</span>
              <span class="class-count">{{ cntCls(dc.id!) }}</span>
            </div>
          </div>
        </div>
        <div class="panel-section annotations-section">
          <div class="panel-title ann-header">
            <span>标注列表 ({{ annotations.length }})</span>
            <div class="reclassify-actions" @keydown.space.stop>
              <el-button size="small" text :bg="reclassifyMode" :type="reclassifyMode ? 'primary' : 'info'"
                aria-label="修改类别" :aria-pressed="reclassifyMode" :title="reclassifyMode ? '退出修改类别' : '修改类别'"
                :disabled="!reclassifyMode && (!canReclassify || annotationEditsLocked || isDrawing)" @click="toggleReclassifyMode">
                <el-icon><EditPen /></el-icon>
              </el-button>
              <template v-if="reclassifyMode && reclassifySelection.length">
                <el-select v-model="reclassifyClassId" class="reclassify-select" size="small"
                  aria-label="更改类别" placeholder="选择类别" :disabled="annotationEditsLocked || isDrawing">
                  <el-option v-for="cls in defectClasses" :key="cls.id" :value="cls.id" :label="cls.name">
                    <span class="reclassify-option">
                      <span class="class-dot" :style="{background:cls.color}"></span>{{ cls.name }}
                    </span>
                  </el-option>
                </el-select>
                <el-button type="primary" size="small" text bg aria-label="应用并自动保存" title="应用并自动保存"
                  :disabled="!canApplyReclassify || annotationEditsLocked || isDrawing" @click="applyReclassify">
                  <el-icon><Check /></el-icon>
                </el-button>
              </template>
            </div>
          </div>
          <div v-if="selectedAnnotation && !reclassifyMode" class="selected-summary" aria-live="polite">
            <span>{{ selectedAnnIndices.size>1 ? `已选 ${selectedAnnIndices.size} 个 · 当前` : '已选' }}</span>
            #{{ selectedAnnIdx+1 }} {{ clsName(selectedAnnotation.class_id) }}
            <span v-if="showConfidence && selectedAnnotation.confidence != null">
              · 推理 {{ formatConfidence(selectedAnnotation.confidence) }}
            </span>
          </div>
          <div class="ann-list" ref="annListRef" :role="reclassifyMode ? 'group' : 'listbox'" aria-label="标注对象"
            :aria-multiselectable="reclassifyMode ? undefined : true">
          <div v-if="annotations.length===0" class="empty-hint">暂无标注</div>
          <div v-for="(ann,idx) in annotations" :key="idx" :data-ann-index="idx"
            :role="reclassifyMode ? undefined : 'option'" :aria-selected="reclassifyMode ? undefined : selectedAnnIndices.has(idx)"
            :class="['ann-item',{selected:reclassifyMode ? reclassifyTargets.has(ann) : selectedAnnIndices.has(idx)}]"
            @click="reclassifyMode ? toggleReclassifyTarget(ann) : selectAnn(idx,$event.shiftKey)">
            <input v-if="reclassifyMode" type="checkbox" class="reclassify-checkbox"
              :aria-label="`选择标注 #${idx+1} ${clsName(ann.class_id)}`" :checked="reclassifyTargets.has(ann)"
              :disabled="annotationEditsLocked || isDrawing" @click.stop @keydown.space.stop @change="toggleReclassifyTarget(ann)" />
            <span class="class-dot" :style="{background:clsColor(ann.class_id)}"></span>
            <span class="ann-label">
              <span class="ann-name" :title="`#${idx+1} ${clsName(ann.class_id)}`">#{{ idx+1 }} {{ clsName(ann.class_id) }}</span>
              <small v-if="showConfidence && ann.confidence != null" class="ann-confidence">
                推理 {{ formatConfidence(ann.confidence) }}
              </small>
            </span>
            <span class="ann-points">{{ ann.polygon.length }}点</span>
            <el-button type="danger" text size="small" :disabled="annotationEditsLocked" :aria-label="`删除标注 #${idx+1}`" @click.stop="delAnn(idx)"><el-icon><Delete /></el-icon></el-button>
          </div>
          </div>
        </div>
        <div class="panel-section display-options">
          <el-checkbox v-model="showClassNames" title="在图片上显示标注编号和类别名">显示信息</el-checkbox>
          <el-checkbox v-model="showConfidence">显示置信度</el-checkbox>
          <el-checkbox v-model="showAnnotationLayer">显示标注</el-checkbox>
          <el-checkbox v-model="showPredictionPreview">显示推理</el-checkbox>
        </div>
      </div>
    </div>
    <div class="statusbar">
      <span v-if="currentImage">{{ currentImage.width }}×{{ currentImage.height }}</span>
      <span>标注:{{ annotations.length }}</span>
      <span v-if="currentPreview">推理:{{ currentPreview.length }}</span>
      <span>缩放:{{ Math.round(zoomLevel*100) }}%</span>
      <span v-if="viewRot!==0" style="color:#E6A23C">视图旋转:{{ viewRot }}°</span>
      <span v-if="currentImageIdx>=0">{{ currentImageIdx+1 }}/{{ filteredImageList.length }}</span>
      <span class="status-shortcuts">V 选择 · Ctrl+拖拽平移 · 滚轮缩放 · Ctrl+Z 撤销</span>
      <div v-if="isSegTask" class="seg-view-controls">
        <el-radio-group v-model="imageChannel" size="small" class="channel-radio">
          <el-radio-button label="O">O</el-radio-button>
          <el-radio-button label="R">R</el-radio-button>
          <el-radio-button label="G">G</el-radio-button>
          <el-radio-button label="B">B</el-radio-button>
        </el-radio-group>
      </div>
    </div>
    <el-dialog v-model="previewDialogOpen" title="推理设置" width="520px" append-to-body>
      <el-form label-width="88px">
        <el-form-item label="用途">
          <el-radio-group v-model="inferenceMode" aria-label="推理用途">
            <el-radio-button label="preview">仅预览</el-radio-button>
            <el-radio-button label="annotate">写入标注</el-radio-button>
          </el-radio-group>
          <small class="inference-mode-help">
            {{ inferenceMode==='preview'
              ? '只在画布显示推理结果，不写入标注。可用右下角开关隐藏。'
              : '检出的结果会追加到已有标注，跳过已标注为 OK 的图片。' }}
          </small>
        </el-form-item>
        <el-form-item label="模型">
          <el-select v-model="inferModelIdx" :teleported="false" aria-label="推理模型" class="inference-model-field">
            <el-option v-for="(model,index) in inferModels" :key="model.model_path" :value="index" :label="model.label" />
          </el-select>
        </el-form-item>
        <el-form-item label="置信度">
          <el-input-number v-model="previewConfig.conf" :min="0" :max="1" :step="0.05" :precision="2" aria-label="预览置信度" />
        </el-form-item>
        <el-form-item label="IoU">
          <el-input-number v-model="previewConfig.iou" :min="0" :max="1" :step="0.05" :precision="2" aria-label="预览 IoU" />
        </el-form-item>
        <el-form-item label="Resize">
          <el-input-number v-model="previewConfig.resize_size" :min="0" :max="8192" :precision="0" :step="256" aria-label="预览 Resize" />
          <small class="preview-form-help">0 按原图尺寸，其他值为目标长边</small>
        </el-form-item>
        <el-form-item label="范围">
          <el-radio-group v-model="previewScope" aria-label="推理范围">
            <el-radio label="current">当前一张图</el-radio>
            <el-radio label="all">全部</el-radio>
            <el-radio label="labeled">已标注</el-radio>
            <el-radio label="unlabeled">未标注</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="previewDialogOpen=false">取消</el-button>
        <el-button type="primary" :disabled="!selectedInferModel || inferenceBusy" @click="runConfiguredInference">
          {{ inferenceMode==='preview' ? '开始预览' : '开始标注' }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
// @ts-nocheck — fabric 画布文件动态类型多（fabric 无 .d.ts），跳过严格类型检查，不影响运行
import { ref, reactive, shallowReactive, onMounted, onBeforeUnmount, computed, nextTick, watch } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { fabric } from 'fabric'
import { projectApi, type DefectClass } from '../api/project'
import { imageApi, type ImageInfo, type ImageListFilter } from '../api/image'
import { annotationApi, type AnnotationData, type Point, type InferenceModelInfo } from '../api/annotation'
import { useAnnotationPreferences } from '../composables/useAnnotationPreferences'
import { pointInPolygon, polygonIntersectsRect, clampGroupDelta, mergeOverlappingPolygons } from '../utils/annotationGeometry'

const props = defineProps<{ projectId: string; imageId: string }>()
const router = useRouter()
const rootRef = ref<HTMLElement>()
const currentImageId = ref(parseInt(props.imageId))
const currentImage = ref<ImageInfo|null>(null)
const imageList = ref<ImageInfo[]>([])
const filterOpen = ref(false)
const imageFilter = ref<ImageListFilter>('all')
const imageClassFilter = ref(0)
const predictionClassFilter = ref(0)
const activeFilterCount = computed(()=>Number(imageFilter.value!=='all')+Number(Boolean(imageClassFilter.value))+Number(Boolean(predictionClassFilter.value)))
const loadedAnnotationsId = ref<number|null>(null)
let annotationLoadSeq = 0
const filteredImageList = computed(()=>activeFilterCount.value?imageList.value.filter(matchesImageFilter):imageList.value)
const defectClasses = ref<DefectClass[]>([])
const annotations = ref<AnnotationData[]>([])
const projectTaskType = ref<'seg'|'det'|'cls'|'obb'>('seg')
const selectedClassId = ref<number>(0)
const selectedAnnIdx = ref(-1)
const selectedAnnIndices = ref(new Set<number>())
const selectedAnnotation = computed(() => annotations.value[selectedAnnIdx.value])
const reclassifyMode = ref(false)
const reclassifyClassId = ref<number>()
const reclassifyTargets = reactive(new Set<AnnotationData>())
const reclassifySelection = computed(()=>reclassifyTargets.size
  ? annotations.value.flatMap((annotation,index)=>reclassifyTargets.has(annotation)?[{index,annotation}]:[])
  : [])
const canReclassify = computed(()=>loadedAnnotationsId.value===currentImageId.value&&
  currentImage.value?.status!=='reviewed'&&annotations.value.length>0&&defectClasses.value.length>1)
const canApplyReclassify = computed(()=>canReclassify.value&&defectClasses.value.some(cls=>cls.id===reclassifyClassId.value)&&
  reclassifySelection.value.some(({annotation})=>annotation.class_id!==reclassifyClassId.value))
watch([currentImageId,loadedAnnotationsId,canReclassify],resetReclassify)
watch(()=>reclassifySelection.value.length,count=>{if(!count)reclassifyClassId.value=undefined})
const annListRef = ref<HTMLElement>()
const currentTool = ref('select')
const brushSize = ref(2)
const { showAnnotations: showAnnotationLayer, showClassNames, showConfidence, inferConfidence } = useAnnotationPreferences()
const imageChannel = ref<'O'|'R'|'G'|'B'>('O')
const inferModels = ref<InferenceModelInfo[]>([])
const inferModelIdx = ref(0)
const selectedInferModel = computed(() => inferModels.value[inferModelIdx.value] || null)
const previewDialogOpen = ref(false)
type InferenceMode = 'preview'|'annotate'
type InferenceOptions = {conf:number;iou:number;resize_size:number}
const inferenceMode = ref<InferenceMode>('preview')
const previewScope = ref<'current'|'all'|'labeled'|'unlabeled'>('current')
const previewConfig = reactive({conf:0.15, iou:0.5, resize_size:0})
const inferenceRunning = ref(false)
const quickRun = ref(false)
const inferenceBusy = computed(()=>inferenceRunning.value)
const activeInferenceMode = ref<InferenceMode>('preview')
const markingOk = ref(false)
const completingImage = ref(false)
const imageStatusChanging = computed(()=>markingOk.value||completingImage.value)
const annotationEditsLocked = computed(()=>imageStatusChanging.value||(inferenceRunning.value&&activeInferenceMode.value==='annotate'))
const canCompleteImage = computed(()=>loadedAnnotationsId.value===currentImageId.value&&annotations.value.length>0)
const previewStopRequested = ref(false)
const previewDone = ref(0)
const previewTotal = ref(0)
const showPredictionPreview = ref(true)
const previewByImage = shallowReactive(new Map<number, AnnotationData[]>())
const currentPreview = computed(()=>previewByImage.get(currentImageId.value))
let previewController:AbortController|null = null
watch(inferenceMode,mode=>{previewConfig.conf=mode==='preview'?0.15:inferConfidence.value})
watch(showAnnotationLayer,(visible)=>{
  if(suppressViewControlWatch)return
  if(!visible){
    finishCanvasGesture()
    clearSelection()
    removeVertexHandles()
    cancelDrawing()
    canvas?.discardActiveObject()
  }
  renderAnnotations()
})
watch([showClassNames,showConfidence],()=>canvas?.requestRenderAll())
watch(showConfidence,()=>centerSelectedAnnotation(),{flush:'post'})
watch(selectedAnnIdx,()=>centerSelectedAnnotation(),{flush:'post'})
watch(imageChannel,()=>{
  if(suppressViewControlWatch)return
  if(!isSegTask.value||!currentImage.value)return
  loadCanvasBackground(currentImageId.value,false)
})
const isDrawing = ref(false)
const saving = ref(false)
const saveState = ref<'idle'|'pending'|'saving'|'saved'|'error'>('idle')
const saveStateText = computed(()=>({
  idle:'',pending:'未保存',saving:'保存中…',saved:'已自动保存',error:'保存失败'
}[saveState.value]))
const zoomLevel = ref(1)
const dirty = ref(false)
const spaceDown = ref(false)
const ctrlDown = ref(false)
const undoStack = ref<string[]>([])
const redoStack = ref<string[]>([])
const canUndo = computed(()=>isDrawing.value||undoStack.value.length>0)
const canRedo = computed(()=>redoStack.value.length>0)
const currentImageIdx = computed(()=>filteredImageList.value.findIndex(i=>i.id===currentImageId.value))
const currentProjectImageIdx = computed(()=>imageList.value.findIndex(i=>i.id===currentImageId.value))
const previousImage = computed(()=>findNeighborImage(-1))
const followingImage = computed(()=>findNeighborImage(1))
const hasPrev = computed(()=>Boolean(previousImage.value))
const hasNext = computed(()=>Boolean(followingImage.value))
const statusLabel = computed(()=>({unlabeled:'未标注',labeling:'标注中',labeled:'已标注',reviewed:'OK'})[currentImage.value?.status||'']||'')
const statusTagType = computed(()=>({unlabeled:'info',labeling:'warning',labeled:'',reviewed:'success'})[currentImage.value?.status||''] as any||'info')
const isSegTask = computed(()=>projectTaskType.value==='seg')
const showBrushSize = computed(()=>['brush','circle','polyline','eraser'].includes(currentTool.value))
const toolHint = computed(()=>{
  if(ctrlDown.value) return '按住 Ctrl 拖拽移动画布'
  if(!showAnnotationLayer.value)return '标注已隐藏，勾选“显示标注”后可编辑'
  const pointHint='点击加点 · 双击/回车完成 · Ctrl+Z 撤回一点 · Shift 完成时融合重叠标注 · Esc 取消'
  return({
    polygon:isDrawing.value?pointHint:'点击开始画多边形',
    rect:'拖拽画矩形 · Shift 松开时融合重叠标注',
    brush:'按住涂抹 · Shift 松开时融合重叠标注',circle:'拖拽画圆 · Shift 松开时融合重叠标注',
    polyline:isDrawing.value?pointHint:'点击开始画折线',
    eraser:'按住涂抹擦除标注区域',boxEraser:'拖拽框选删除',select:'左拖平移/顶点编辑 · Shift 点选/框选 · 空格拖对象/绿点 · 双击适应窗口',
  })[currentTool.value]||''
})
const canvasAreaRef = ref<HTMLElement>()
let canvas:fabric.Canvas|null=null
let drawingPoints:Point[]=[]
let draftMarks:fabric.Object[][]=[]
let draftPreview:fabric.Line|null=null
let brushPts:{x:number;y:number}[]=[]
let isBrushing=false
let isErasing=false
let eraserPts:{x:number;y:number}[]=[]
let circleStart:{x:number;y:number}|null=null
let rectStart:{x:number;y:number}|null=null
let boxEraserStart:{x:number;y:number}|null=null
let editHandles:fabric.Object[]=[]
let clipboard:AnnotationData|null=null   // 始终存原图坐标系（不随视图旋转失效）
let autoSaveTimer:any=null
let saveInFlight:Promise<boolean>|null=null
let editRevision=0
let switchingImage=false
type CanvasGesture = {
  kind:'pan'|'marquee'|'move'|'vertex'|'rotate'
  start:Point; end:Point; clientStart:Point; viewport:number[]
  hit:number; selectOnClick:boolean; toggle:boolean; moved:boolean
  original:Map<number,Point[]>; snapshot?:string
  pointIndex?:number; center?:Point; angle?:number
}
let canvasGesture:CanvasGesture|null=null
let selectionMarquee:fabric.Rect|null=null
const DRAG_THRESHOLD=4
let bgLoadSeq=0
let suppressViewControlWatch=false

// ================================================================
// 视图旋转：只旋转显示与编辑坐标系，图片文件和 DB 里的标注始终是原图坐标。
// 内存中 annotations 在"显示坐标系"下工作（这样所有绘图工具零改动），
// 加载时 原图→显示，保存时 显示→原图。仅支持 90° 整数倍，换算无损。
// ================================================================
const viewRot=ref(0)                      // 0|90|180|270，顺时针
const rotMap=new Map<number,number>()     // 本次会话内记住每张图的旋转角

function rotPoint(p:Point,rot:number):Point{
  switch(((rot%360)+360)%360){
    case 90:return{x:1-p.y,y:p.x}
    case 180:return{x:1-p.x,y:1-p.y}
    case 270:return{x:p.y,y:1-p.x}
    default:return{x:p.x,y:p.y}
  }
}
const origToDisp=(p:Point)=>rotPoint(p,viewRot.value)
const dispToOrig=(p:Point)=>rotPoint(p,(360-viewRot.value)%360)
watch([currentImageId,currentPreview,showPredictionPreview,viewRot,zoomLevel],renderPredictionPreview,{flush:'post'})
function transformAnns(anns:AnnotationData[],fn:(p:Point)=>Point):AnnotationData[]{
  return anns.map(a=>({...a,polygon:a.polygon.map(fn)}))
}
// 显示坐标系下的图像尺寸（旋转 90/270 时宽高互换）
function dispW():number{if(!currentImage.value)return 1;return viewRot.value%180===0?currentImage.value.width:currentImage.value.height}
function dispH():number{if(!currentImage.value)return 1;return viewRot.value%180===0?currentImage.value.height:currentImage.value.width}

// fabric 以对象左上角为原点旋转；旋转后平移，使图像 bbox 左上角回到场景 (0,0)
function placeBgImage(img:fabric.Image){
  const iw=img.width||1,ih=img.height||1
  let left=0,top=0
  if(viewRot.value===90)left=ih
  else if(viewRot.value===180){left=iw;top=ih}
  else if(viewRot.value===270)top=iw
  img.set({angle:viewRot.value,left,top})
  img.setCoords()
}

function makeChannelElement(src:HTMLImageElement,mode:'R'|'G'|'B',done:(el:HTMLImageElement)=>void){
  const w=src.naturalWidth||src.width
  const h=src.naturalHeight||src.height
  const cv=document.createElement('canvas')
  cv.width=w;cv.height=h
  const ctx=cv.getContext('2d')
  if(!ctx){done(src);return}
  try{
    ctx.drawImage(src,0,0,w,h)
    const imgData=ctx.getImageData(0,0,w,h)
    const offset=mode==='R'?0:mode==='G'?1:2
    for(let i=0;i<imgData.data.length;i+=4){
      const v=imgData.data[i+offset]
      imgData.data[i]=v
      imgData.data[i+1]=v
      imgData.data[i+2]=v
    }
    ctx.putImageData(imgData,0,0)
    const out=new Image()
    out.onload=()=>done(out)
    out.src=cv.toDataURL('image/png')
  }catch{
    done(src)
  }
}

function loadCanvasBackground(imageId:number,fit=true){
  if(!canvas)return
  const reqSeq=++bgLoadSeq
  const reqImageId=imageId
  const mode=imageChannel.value
  const url=imageApi.getFileUrl(reqImageId,false)
  const src=new Image()
  src.crossOrigin='anonymous'
  src.onload=()=>{
    if(!canvas||reqSeq!==bgLoadSeq||reqImageId!==currentImageId.value)return
    const addImage=(el:HTMLImageElement)=>{
      if(!canvas||reqSeq!==bgLoadSeq||reqImageId!==currentImageId.value)return
      canvas.getObjects().filter(o=>(o as any)._bg).forEach(o=>canvas!.remove(o))
      const img=new fabric.Image(el,{selectable:false,evented:false,originX:'left',originY:'top'})
      ;(img as any)._bg=true
      placeBgImage(img)
      canvas.add(img)
      canvas.sendToBack(img)
      if(fit)zoomFit()
      else canvas.requestRenderAll()
    }
    if(mode==='O')addImage(src)
    else makeChannelElement(src,mode,addImage)
  }
  src.src=url
}

function rotateView(delta:number){
  if(!canvas||!currentImage.value)return
  finishCanvasGesture()
  cancelDrawing()
  removeVertexHandles()
  const oldRot=viewRot.value
  const newRot=(((oldRot+delta)%360)+360)%360
  // 标注：旧显示坐标系 → 原图坐标系 → 新显示坐标系
  const remap=(p:Point)=>rotPoint(rotPoint(p,(360-oldRot)%360),newRot)
  annotations.value=transformAnns(annotations.value,remap)
  // undo/redo 栈同步换算，避免旋转后撤销跳回旧坐标系
  undoStack.value=undoStack.value.map(s=>JSON.stringify(transformAnns(JSON.parse(s),remap)))
  redoStack.value=redoStack.value.map(s=>JSON.stringify(transformAnns(JSON.parse(s),remap)))
  viewRot.value=newRot
  rotMap.set(currentImageId.value,newRot)
  const bg=canvas.getObjects().find((o:any)=>o._bg) as fabric.Image|undefined
  if(bg)placeBgImage(bg)
  renderAnnotations()
  if(currentTool.value==='select'&&selectedAnnIdx.value>=0)showSelectionHandles()
  zoomFit()
}

// ================================================================
// 栅格化→轮廓提取（涂抹/折线共用）
// ================================================================
function rasterContour(points:{x:number;y:number}[],lw:number,W:number,H:number):Point[]{
  if(points.length<2)return[]
  const pad=lw+2
  let x1=Infinity,y1=Infinity,x2=-Infinity,y2=-Infinity
  for(const p of points){if(p.x<x1)x1=p.x;if(p.y<y1)y1=p.y;if(p.x>x2)x2=p.x;if(p.y>y2)y2=p.y}
  x1=Math.max(0,Math.floor(x1-pad));y1=Math.max(0,Math.floor(y1-pad))
  x2=Math.min(W,Math.ceil(x2+pad));y2=Math.min(H,Math.ceil(y2+pad))
  const cw=x2-x1,ch=y2-y1;if(cw<1||ch<1)return[]
  const cv=document.createElement('canvas');cv.width=cw;cv.height=ch
  const ctx=cv.getContext('2d')!;ctx.fillStyle='#000';ctx.fillRect(0,0,cw,ch)
  ctx.strokeStyle='#FFF';ctx.fillStyle='#FFF';ctx.lineWidth=lw;ctx.lineCap='round';ctx.lineJoin='round'
  ctx.beginPath();ctx.moveTo(points[0].x-x1,points[0].y-y1)
  for(let i=1;i<points.length;i++)ctx.lineTo(points[i].x-x1,points[i].y-y1)
  ctx.stroke()
  for(const p of points){ctx.beginPath();ctx.arc(p.x-x1,p.y-y1,lw/2,0,Math.PI*2);ctx.fill()}
  return scanContour(ctx,cw,ch,x1,y1,W,H)
}

function scanContour(ctx:CanvasRenderingContext2D,cw:number,ch:number,ox:number,oy:number,W:number,H:number):Point[]{
  // Moore-Neighbor 边界追踪：沿真实轮廓 8 邻接行走，正确处理 U/S/L/C 形涂抹
  // 旧扫描线算法假设每行白像素连续，会把 S 形等的内凹"水平凸包化"，产生填实 bug
  const img=ctx.getImageData(0,0,cw,ch).data
  const m=new Uint8Array(cw*ch)
  for(let i=0;i<cw*ch;i++)if(img[i*4]>128)m[i]=1
  // 起点：row-major 第一个白点（其 N/NW/NE/W 方向必为黑，可直接从 NE 开始顺时针扫）
  let sx=-1,sy=-1
  for(let y=0;y<ch&&sx<0;y++)for(let x=0;x<cw;x++)if(m[y*cw+x]){sx=x;sy=y;break}
  if(sx<0)return[]
  // 方向编号：0:E 1:SE 2:S 3:SW 4:W 5:NW 6:N 7:NE
  const dxs=[1,1,0,-1,-1,-1,0,1],dys=[0,1,1,1,0,-1,-1,-1]
  const path:{x:number;y:number}[]=[{x:sx,y:sy}]
  let cx=sx,cy=sy,prev=6  // 起点 N 邻居为黑（row-major 第一个白点），从 prev+1=NE 开始查
  const maxIter=cw*ch*4
  for(let it=0;it<maxIter;it++){
    let nd=-1
    for(let i=1;i<=8;i++){
      const d_=(prev+i)%8
      const nx=cx+dxs[d_],ny=cy+dys[d_]
      if(nx<0||nx>=cw||ny<0||ny>=ch)continue
      if(m[ny*cw+nx]){nd=d_;cx=nx;cy=ny;break}
    }
    if(nd<0)break  // 孤立像素
    if(cx===sx&&cy===sy)break  // 回到起点
    path.push({x:cx,y:cy})
    prev=(nd+4)%8  // 新的"上一个黑邻居"位于来时方向的反方向
  }
  if(path.length<3)return[]
  // 等距抽稀到 ≤120 点（一像素一点会爆）
  let pts=path
  if(path.length>120){
    const stp=path.length/120
    pts=[]
    for(let i=0;i<120;i++)pts.push(path[Math.floor(i*stp)])
  }
  return pts.map(p=>({x:(p.x+ox)/W,y:(p.y+oy)/H}))
}

// ================================================================
// 像素级擦除：栅格化标注→减去擦除笔画→重新提取轮廓
// ================================================================
function subtractEraserFromAnnotations(eraserPath:{x:number;y:number}[],eraserWidth:number){
  if(!currentImage.value||eraserPath.length<2)return
  const W=dispW(),H=dispH()
  const pad=eraserWidth+4
  // 擦除路径包围盒
  let ex1=Infinity,ey1=Infinity,ex2=-Infinity,ey2=-Infinity
  for(const p of eraserPath){if(p.x<ex1)ex1=p.x;if(p.y<ey1)ey1=p.y;if(p.x>ex2)ex2=p.x;if(p.y>ey2)ey2=p.y}
  ex1-=pad;ey1-=pad;ex2+=pad;ey2+=pad

  let changed=false
  const newAnns:AnnotationData[]=[]

  for(const ann of annotations.value){
    // 检查标注是否与擦除区域有交集
    let overlap=false
    for(const p of ann.polygon){
      const px=p.x*W,py=p.y*H
      if(px>=ex1&&px<=ex2&&py>=ey1&&py<=ey2){overlap=true;break}
    }
    if(!overlap){newAnns.push(ann);continue}

    // 该标注与擦除区域有交集，需要处理
    // 计算标注的包围盒
    let ax1=Infinity,ay1=Infinity,ax2=-Infinity,ay2=-Infinity
    for(const p of ann.polygon){
      const px=p.x*W,py=p.y*H
      if(px<ax1)ax1=px;if(py<ay1)ay1=py;if(px>ax2)ax2=px;if(py>ay2)ay2=py
    }
    ax1=Math.max(0,Math.floor(ax1-2));ay1=Math.max(0,Math.floor(ay1-2))
    ax2=Math.min(W,Math.ceil(ax2+2));ay2=Math.min(H,Math.ceil(ay2+2))
    const cw=ax2-ax1,ch=ay2-ay1
    if(cw<1||ch<1)continue

    // 创建画布：画标注多边形(白色)，再用擦除笔画减去(黑色)
    const cv=document.createElement('canvas');cv.width=cw;cv.height=ch
    const ctx=cv.getContext('2d')!
    ctx.fillStyle='#000';ctx.fillRect(0,0,cw,ch)

    // 画标注多边形
    ctx.fillStyle='#FFF';ctx.beginPath()
    const pts=ann.polygon.map(p=>({x:p.x*W-ax1,y:p.y*H-ay1}))
    ctx.moveTo(pts[0].x,pts[0].y)
    for(let i=1;i<pts.length;i++)ctx.lineTo(pts[i].x,pts[i].y)
    ctx.closePath();ctx.fill()

    // 用擦除笔画减去（黑色覆盖）
    ctx.globalCompositeOperation='destination-out'
    ctx.strokeStyle='#FFF';ctx.fillStyle='#FFF'
    ctx.lineWidth=eraserWidth;ctx.lineCap='round';ctx.lineJoin='round'
    ctx.beginPath()
    ctx.moveTo(eraserPath[0].x-ax1,eraserPath[0].y-ay1)
    for(let i=1;i<eraserPath.length;i++)ctx.lineTo(eraserPath[i].x-ax1,eraserPath[i].y-ay1)
    ctx.stroke()
    for(const p of eraserPath){ctx.beginPath();ctx.arc(p.x-ax1,p.y-ay1,eraserWidth/2,0,Math.PI*2);ctx.fill()}
    ctx.globalCompositeOperation='source-over'

    // 重新提取轮廓
    const newPoly=scanContour(ctx,cw,ch,ax1,ay1,W,H)
    if(newPoly.length>=3){
      newAnns.push({...ann,polygon:newPoly})
    }
    // 如果 newPoly 为空，说明标注被完全擦掉了，不加入 newAnns
    changed=true
  }

  if(changed){
    pushUndo()
    annotations.value=newAnns
    dirty.value=true
    clearSelection()
    renderAnnotations()
    scheduleAutoSave()
  }
}

// ================================================================
// 初始化
// ================================================================
let resizeDebounce:any=null
function onWindowResize(){
  clearTimeout(resizeDebounce)
  resizeDebounce=setTimeout(()=>{
    if(canvas&&canvasAreaRef.value){
      canvas.setWidth(canvasAreaRef.value.clientWidth)
      canvas.setHeight(canvasAreaRef.value.clientHeight)
      zoomFit()
    }
  },200)
}

onMounted(async()=>{
  await loadProject();await loadInferModels();await loadImageList();initCanvas();await loadImageAndAnnotations()
  document.fonts.load('12px "ChillRoundF"')
    .then(()=>canvas?.requestRenderAll())
    .catch(error=>console.warn('标注圆体字体加载失败，使用系统字体',error))
  window.addEventListener('keydown',onKD);window.addEventListener('keyup',onKU)
  window.addEventListener('beforeunload',onBeforeUnload)
  window.addEventListener('resize',onWindowResize)
  window.addEventListener('blur',onWindowBlur)
  rootRef.value?.focus()
})
onBeforeRouteLeave(async()=>{
  if(imageStatusChanging.value||switchingImage)return false
  finishCanvasGesture()
  return confirmSaveBeforeLeaving()
})

onBeforeUnmount(()=>{
  previewController?.abort()
  finishCanvasGesture()
  if(autoSaveTimer)clearTimeout(autoSaveTimer)
  if(resizeDebounce)clearTimeout(resizeDebounce)
  window.removeEventListener('keydown',onKD);window.removeEventListener('keyup',onKU)
  window.removeEventListener('beforeunload',onBeforeUnload)
  window.removeEventListener('resize',onWindowResize)
  window.removeEventListener('blur',onWindowBlur)
  if(canvas)canvas.dispose()
})

function onBeforeUnload(e:BeforeUnloadEvent){
  finishCanvasGesture()
  if(dirty.value){
    e.preventDefault()
    e.returnValue=''
    // 不和还没完成的保存并发，以免旧快照最后落库覆盖新标注。
    if(saveInFlight||imageStatusChanging.value)return
    try{
      const token=localStorage.getItem('token')
      if(!token)return
      void fetch(`/api/images/${currentImageId.value}/annotations`,{
        method:'POST',keepalive:true,headers:{'Content-Type':'application/json',Authorization:`Bearer ${token}`},
        body:JSON.stringify({annotations:annotationsForSave()}),
      }).catch(()=>{})
    }catch{}
  }
}

async function loadProject(){
  const{data}=await projectApi.get(parseInt(props.projectId))
  projectTaskType.value=(data.task_type||'seg') as 'seg'|'det'|'cls'|'obb'
  defectClasses.value=data.defect_classes
  if(data.defect_classes.length>0)selectedClassId.value=data.defect_classes[0].id!
}
async function loadImageList(){
  const projectId=parseInt(props.projectId)
  const pageSize=1000
  const{data:first}=await imageApi.list(projectId,{page:1,page_size:pageSize,include_annotation_classes:true})
  const images=[...first.items]
  for(let page=2;images.length<first.total;page++){
    const{data}=await imageApi.list(projectId,{page,page_size:pageSize,include_annotation_classes:true})
    if(!data.items.length)break
    images.push(...data.items)
  }
  imageList.value=images
}

async function loadInferModels(){
  try{
    const{data}=await annotationApi.listInferenceModels(parseInt(props.projectId))
    inferModels.value=data.filter(m=>m.model_format==='pytorch'&&m.model_path?.endsWith('.pt'))
    inferModelIdx.value=0
  }catch{
    inferModels.value=[]
  }
}

function imagesForInference(scope:typeof previewScope.value){
  if(scope==='current')return currentImage.value?[currentImage.value]:[]
  const images=imageList.value.filter(image=>{
    const labeled=image.status==='reviewed'||imageAnnotationCount(image)>0
    return scope==='all'||(scope==='labeled'?labeled:!labeled)
  })
  const currentIndex=images.findIndex(image=>image.id===currentImageId.value)
  if(currentIndex>0)images.unshift(images.splice(currentIndex,1)[0])
  return images
}

async function runConfiguredInference(){
  const model=selectedInferModel.value
  if(!model||inferenceBusy.value||imageStatusChanging.value)return
  const config={...previewConfig}
  if(![config.conf,config.iou].every(v=>Number.isFinite(v)&&v>=0&&v<=1)||
     !Number.isInteger(config.resize_size)||config.resize_size<0||config.resize_size>8192){
    ElMessage.warning('请检查置信度、IoU 和 Resize')
    return
  }
  const mode=inferenceMode.value
  const scope=previewScope.value
  const images=imagesForInference(scope).filter(image=>mode==='preview'||image.status!=='reviewed')
  if(!images.length){ElMessage.warning(mode==='preview'?'这个范围没有可推理的图片':'这个范围没有可写入标注的图片');return}
  if(mode==='annotate'&&scope!=='current'){
    try{
      await ElMessageBox.confirm(
        '将对 '+images.length+' 张图片运行推理，把检出的结果追加到已有标注。停止后，已经写入的结果会保留。',
        '确认批量写入标注',{type:'warning',confirmButtonText:'开始标注',cancelButtonText:'返回设置'},
      )
    }catch{return}
  }
  previewDialogOpen.value=false
  await executeInference(images,mode,config,model)
}

async function runQuickInference(){
  const image=currentImage.value
  if(!image||image.status==='reviewed'||inferenceBusy.value||imageStatusChanging.value)return
  quickRun.value=true
  try{
    // 不指定任务，API 取该项目最近可用且可读取的 best.pt。
    await executeInference([image],'annotate',{conf:.35,iou:.5,resize_size:0})
  }finally{quickRun.value=false}
}

async function executeInference(images:ImageInfo[],mode:InferenceMode,config:InferenceOptions,model?:InferenceModelInfo){
  if(inferenceRunning.value||imageStatusChanging.value)return
  if(mode==='annotate'&&(isDrawing.value||isBrushing||isErasing||circleStart||rectStart||boxEraserStart)){
    ElMessage.warning('请先完成或取消正在绘制的标注')
    return
  }
  activeInferenceMode.value=mode
  inferenceRunning.value=true
  previewStopRequested.value=false
  previewTotal.value=images.length
  previewDone.value=0
  const controller=new AbortController()
  previewController=controller
  const modelOptions=model?{task_id:model.task_id,model_path:model.model_path}:{}
  let failed=0,appended=0,lastError=''
  try{
    if(mode==='annotate'){
      finishCanvasGesture()
      if(saving.value){ElMessage.warning('标注正在保存，请稍后再试');return}
      if(dirty.value)await handleSave({silent:true,immediate:true})
      if(dirty.value){ElMessage.error('当前标注保存失败，未开始推理标注');return}
    }else{
      previewByImage.clear()
      showPredictionPreview.value=true
    }
    for(const image of images){
      if(previewStopRequested.value||controller.signal.aborted)break
      try{
        const {data}=await annotationApi.inferCurrent({
          project_id:parseInt(props.projectId),image_id:image.id,...modelOptions,...config,
        },controller.signal)
        if(data.image_id!==image.id)throw new Error('推理图片不匹配')
        if(controller.signal.aborted)break
        if(mode==='annotate'&&previewStopRequested.value)break
        if(mode==='preview')previewByImage.set(image.id,data.annotations)
        else if(data.annotations.length){
          const predictions=data.annotations.map(a=>({...a,polygon:sanitizePolygon(a.polygon)})).filter(a=>a.polygon.length>=3)
          if(predictions.length){
            const {data:saved}=await annotationApi.appendInference(image.id,predictions,controller.signal)
            appended+=saved.appended
            applySavedInference(image,saved)
          }
        }
      }catch(error){
        if(controller.signal.aborted)break
        failed++
        lastError=error?.response?.data?.detail||error?.message||''
      }
      previewDone.value++
    }
    if(controller.signal.aborted)return
    const result=mode==='annotate'?'，已新增 '+appended+' 个标注':''
    if(previewStopRequested.value)ElMessage.info('已停止推理（'+previewDone.value+'/'+previewTotal.value+'）'+result)
    else if(failed)ElMessage.warning('推理完成，'+failed+' 张失败'+result+(images.length===1&&lastError?'：'+lastError:''))
    else ElMessage.success('推理完成 '+previewDone.value+' 张'+result)
  }finally{
    inferenceRunning.value=false
    previewController=null
  }
}

function applySavedInference(image:ImageInfo,saved:{status:ImageInfo['status'];appended:number;annotations:AnnotationData[]}){
  const previousStatus=image.status
  image.status=saved.status
  image.annotation_count=saved.annotations.length
  image.annotation_class_ids=[...new Set(saved.annotations.map(a=>a.class_id))]
  if(currentImageId.value!==image.id||(!saved.appended&&previousStatus===saved.status))return
  // 作废这张图尚未返回的旧 GET，避免把刚追加的标注覆盖。
  annotationLoadSeq++
  if(loadedAnnotationsId.value===image.id)pushUndo()
  else{undoStack.value=[];redoStack.value=[]}
  annotations.value=displayAnnotations(saved.annotations)
  loadedAnnotationsId.value=image.id
  clearSelection()
  renderAnnotations()
}

function initCanvas(){
  if(!canvasAreaRef.value)return
  const w=canvasAreaRef.value.clientWidth,h=canvasAreaRef.value.clientHeight
  canvas=new fabric.Canvas('annotationCanvas',{width:w,height:h,backgroundColor:'#2a2a2a',selection:false,fireRightClick:true,fireMiddleClick:true})
  canvas.on('after:render',drawAnnotationLabels)

  canvas.on('mouse:wheel',(opt)=>{
    if(canvasGesture){opt.e.preventDefault();return}
    let z=canvas!.getZoom()*(opt.e.deltaY>0?0.92:1.08)
    z=Math.max(0.05,Math.min(30,z))
    canvas!.zoomToPoint({x:opt.e.offsetX,y:opt.e.offsetY} as fabric.Point,z)
    zoomLevel.value=z;opt.e.preventDefault();opt.e.stopPropagation()
  })

  canvas.on('mouse:down',(opt)=>{
    rootRef.value?.focus({preventScroll:true})
    if(opt.e.ctrlKey||opt.e.button===2||opt.e.button===1||annotationEditsLocked.value){
      beginCanvasGesture(opt,true);return
    }
    if(opt.e.button!==0)return
    const p=canvas!.getPointer(opt.e),tool=currentTool.value
    if(tool==='select'){
      beginCanvasGesture(opt);return
    }
    if(!showAnnotationLayer.value)return
    if(tool==='polygon'||tool==='polyline')addDraftPoint(p)
    else if(tool==='brush'){isBrushing=true;brushPts=[{x:p.x,y:p.y}]}
    else if(tool==='eraser'){isErasing=true;eraserPts=[{x:p.x,y:p.y}]}
    else if(tool==='circle')circleStart={x:p.x,y:p.y}
    else if(tool==='rect')rectStart={x:p.x,y:p.y}
    else if(tool==='boxEraser')boxEraserStart={x:p.x,y:p.y}
  })

  canvas.on('mouse:move',(opt)=>{
    if(canvasGesture){moveCanvasGesture(opt.e);return}
    const p=canvas!.getPointer(opt.e)
    if(isDrawing.value)drawTmpLine(p)
    else if(currentTool.value==='brush'&&isBrushing){brushPts.push({x:p.x,y:p.y});drawDotAt(p,clsColor(selectedClassId.value)+'66')}
    else if(currentTool.value==='eraser'&&isErasing){eraserPts.push({x:p.x,y:p.y});drawDotAt(p,'rgba(255,80,80,0.5)')}
    else if(currentTool.value==='circle'&&circleStart)drawCirclePrev(p)
    else if(currentTool.value==='rect'&&rectStart)drawRectPrev(p)
    else if(currentTool.value==='boxEraser'&&boxEraserStart)drawBoxRect(p)
  })

  canvas.on('mouse:up',(opt)=>{
    if(canvasGesture){moveCanvasGesture(opt.e);finishCanvasGesture();return}
    const p=canvas!.getPointer(opt.e)
    if(currentTool.value==='brush'&&isBrushing)finishBrush(opt.e.shiftKey)
    else if(currentTool.value==='eraser'&&isErasing)finishEraser()
    else if(currentTool.value==='circle'&&circleStart)finishCircle(p,opt.e.shiftKey)
    else if(currentTool.value==='rect'&&rectStart)finishRect(p,opt.e.shiftKey)
    else if(currentTool.value==='boxEraser'&&boxEraserStart)finishBoxEraser()
  })

  canvas.on('mouse:dblclick',(opt)=>{
    if(opt.e.ctrlKey||opt.e.button!==0)return
    if(currentTool.value==='select')zoomFit()
    else if(isDrawing.value)finishPointDrawing(opt.e.shiftKey)
  })
  canvasAreaRef.value.addEventListener('contextmenu',e=>e.preventDefault())
}

function hitAnnotation(p:Point, selectedOnly=false){
  if(!showAnnotationLayer.value)return -1
  const normalized={x:p.x/dispW(),y:p.y/dispH()}
  for(let i=annotations.value.length-1;i>=0;i--){
    if(selectedOnly&&!selectedAnnIndices.value.has(i))continue
    if(pointInPolygon(normalized,annotations.value[i].polygon))return i
  }
  return -1
}

function hitSelectionHandle(p:Point,target:any){
  if(!showAnnotationLayer.value||!canvas)return null
  if(target?._rotHandle)return target
  // 小顶点保留 1 个屏幕像素的点击余量，密集处取最近点，避免命中后绘制的邻点。
  let nearest:any=null,best=Infinity
  for(let i=editHandles.length-1;i>=0;i--){
    const handle=editHandles[i] as any
    if(handle._ptIdx===undefined)continue
    const point=annotations.value[handle._annIdx]?.polygon[handle._ptIdx]
    if(!point)continue
    const distance=Math.hypot(p.x-point.x*dispW(),p.y-point.y*dispH())*canvas.getZoom()
    const radius=(handle.radius+handle.strokeWidth/2)*canvas.getZoom()+1
    if(distance<=radius&&distance<best){nearest=handle;best=distance}
  }
  return nearest
}

function beginCanvasGesture(opt:any,forcePan=false){
  if(!canvas||!currentImage.value||canvasGesture)return
  const e=opt.e,p=canvas.getPointer(e),target=opt.target
  const handle=hitSelectionHandle(p,target)
  const hit=handle?handle._annIdx:hitAnnotation(p)
  const selectedHit=handle&&!handle._rotHandle?handle._annIdx:hitAnnotation(p,true)
  let kind:CanvasGesture['kind']='pan'
  // 固定本次手势：Shift 框选；空格拖顶点时移动整组；普通左拖顶点调整该顶点。
  if(!forcePan&&showAnnotationLayer.value){
    if(e.shiftKey)kind='marquee'
    else if(spaceDown.value&&handle?._rotHandle)kind='rotate'
    else if(spaceDown.value&&selectedHit>=0)kind='move'
    else if(!spaceDown.value&&handle&&!handle._rotHandle)kind='vertex'
  }
  const g:CanvasGesture={
    kind,start:p,end:p,clientStart:{x:e.clientX,y:e.clientY},viewport:[...canvas.viewportTransform!],
    hit,selectOnClick:!forcePan&&showAnnotationLayer.value,toggle:!!e.shiftKey,moved:false,original:new Map(),
  }
  if(['move','vertex','rotate'].includes(kind)){
    g.snapshot=JSON.stringify(annotations.value)
    const indices=kind==='move'?[...selectedAnnIndices.value]:[handle._annIdx]
    indices.forEach(idx=>g.original.set(idx,annotations.value[idx].polygon.map(p=>({...p}))))
    if(kind==='move')selectedAnnIdx.value=selectedHit
    if(kind!=='move'){
      selectedAnnIdx.value=handle._annIdx
      g.hit=handle._annIdx
      g.pointIndex=handle._ptIdx
      const points=g.original.get(g.hit)!
      g.center={x:points.reduce((s,p)=>s+p.x,0)/points.length*dispW(),y:points.reduce((s,p)=>s+p.y,0)/points.length*dispH()}
      g.angle=Math.atan2(p.y-g.center.y,p.x-g.center.x)
    }
    // 不能在拖动半途自动保存；松开后统一提交，并只生成一个撤销记录。
    if(autoSaveTimer){clearTimeout(autoSaveTimer);autoSaveTimer=null}
  }
  canvasGesture=g
}

function moveCanvasGesture(e:MouseEvent){
  const g=canvasGesture
  if(!canvas||!g)return
  const dx=e.clientX-g.clientStart.x,dy=e.clientY-g.clientStart.y
  if(!g.moved&&Math.hypot(dx,dy)<DRAG_THRESHOLD)return
  g.moved=true
  if(g.kind==='pan'){
    const vpt=[...g.viewport]
    vpt[4]+=dx;vpt[5]+=dy
    canvas.setViewportTransform(vpt)
    canvas.setCursor('grabbing')
    canvas.requestRenderAll()
    return
  }
  // 视口在非平移手势中固定，使用起始像素差，避免 Fabric 缓存指针带来的偏差。
  const p={x:g.start.x+dx/g.viewport[0],y:g.start.y+dy/g.viewport[3]}
  g.end=p
  if(g.kind==='marquee'){
    if(!selectionMarquee){
      selectionMarquee=new fabric.Rect({fill:'rgba(64,158,255,.12)',stroke:'#409eff',selectable:false,evented:false})
      canvas.add(selectionMarquee)
    }
    selectionMarquee.set({
      left:Math.min(g.start.x,p.x),top:Math.min(g.start.y,p.y),
      width:Math.abs(p.x-g.start.x),height:Math.abs(p.y-g.start.y),
      strokeWidth:1/canvas.getZoom(),strokeDashArray:[5/canvas.getZoom(),3/canvas.getZoom()],
    })
    canvas.setCursor('crosshair');canvas.requestRenderAll()
    return
  }
  const W=dispW(),H=dispH()
  if(g.kind==='move'){
    const delta=clampGroupDelta([...g.original.values()],{x:(p.x-g.start.x)/W,y:(p.y-g.start.y)/H})
    g.original.forEach((polygon,idx)=>{
      annotations.value[idx].polygon=polygon.map(pt=>({x:pt.x+delta.x,y:pt.y+delta.y}))
    })
  }else if(g.kind==='vertex'){
    const polygon=g.original.get(g.hit)!.map(pt=>({...pt}))
    const original=polygon[g.pointIndex!]
    polygon[g.pointIndex!]={x:Math.max(0,Math.min(1,original.x+(p.x-g.start.x)/W)),y:Math.max(0,Math.min(1,original.y+(p.y-g.start.y)/H))}
    annotations.value[g.hit].polygon=polygon
  }else if(g.kind==='rotate'){
    const center=g.center!,angle=Math.atan2(p.y-center.y,p.x-center.x)-g.angle!
    const cos=Math.cos(angle),sin=Math.sin(angle)
    annotations.value[g.hit].polygon=g.original.get(g.hit)!.map(pt=>{
      const x=pt.x*W-center.x,y=pt.y*H-center.y
      return {x:Math.max(0,Math.min(1,(center.x+x*cos-y*sin)/W)),y:Math.max(0,Math.min(1,(center.y+x*sin+y*cos)/H))}
    })
  }
  // 按当前坐标重建轮廓和手柄，保证 pathOffset、边界与命中区域始终一致。
  renderAnnotations()
  showSelectionHandles()
  canvas.setCursor(g.kind==='rotate'?'crosshair':'move')
}

function finishCanvasGesture(cancel=false){
  const g=canvasGesture
  if(!g||!canvas)return
  canvasGesture=null
  if(selectionMarquee){canvas.remove(selectionMarquee);selectionMarquee=null}
  canvas.setCursor('default')
  if(g.snapshot){
    if(cancel){
      g.original.forEach((polygon,idx)=>{annotations.value[idx].polygon=polygon})
    }else if(g.snapshot!==JSON.stringify(annotations.value)){
      pushUndo(g.snapshot)
      dirty.value=true
    }
    renderAnnotations();showSelectionHandles()
    if(dirty.value)scheduleAutoSave()
  }else if(!cancel&&g.selectOnClick){
    if(g.moved&&g.kind==='marquee'){
      const start={x:g.start.x/dispW(),y:g.start.y/dispH()},end={x:g.end.x/dispW(),y:g.end.y/dispH()}
      const hits=annotations.value.flatMap((ann,idx)=>polygonIntersectsRect(ann.polygon,start,end)?[idx]:[])
      if(hits.length)applySelection(new Set([...selectedAnnIndices.value,...hits]),hits[hits.length-1])
    }else if(!g.moved){
      if(g.hit>=0)selectAnn(g.hit,g.toggle)
      else if(!g.toggle)clearSelection()
    }
  }
}

function onWindowBlur(){
  spaceDown.value=false
  ctrlDown.value=false
  finishCanvasGesture()
}

function onToolChange(){
  finishCanvasGesture()
  cancelDrawing()
  // 手势由选择工具统一管理，其他绘制工具保持原来的绘制逻辑。
  renderAnnotations()
  // 仅在 select 工具下显示顶点 handle，其他工具关掉避免事件冲突
  if(currentTool.value==='select'){
    if(selectedAnnIdx.value>=0) showSelectionHandles()
  }else{
    removeVertexHandles()
  }
}

async function loadImageAndAnnotations(){
  if(!canvas)return
  cancelDrawing()
  const requestSeq=++annotationLoadSeq
  loadedAnnotationsId.value=null
  currentImage.value=imageList.value.find(i=>i.id===currentImageId.value)||null
  viewRot.value=rotMap.get(currentImageId.value)??0
  suppressViewControlWatch=true
  imageChannel.value='O'
  suppressViewControlWatch=false
  removeVertexHandles()
  canvas.clear();canvas.backgroundColor='#2a2a2a'
  // 锁定本次请求对应的 imageId；如果用户在 await 期间切了图，丢弃这次返回，
  // 否则旧请求的标注会把新图覆盖（实际表现：切到新图却显示前一张的标注）
  const reqImageId=currentImageId.value
  loadCanvasBackground(reqImageId,true)
  try{
    const{data}=await annotationApi.get(reqImageId)
    if(reqImageId!==currentImageId.value||requestSeq!==annotationLoadSeq)return  // 切图了，本次响应作废
    annotations.value=displayAnnotations(data)
    loadedAnnotationsId.value=reqImageId
    if(currentImage.value){
      currentImage.value.annotation_class_ids=[...new Set(annotations.value.map(a=>a.class_id))]
    }
    await nextTick()
    if(reqImageId!==currentImageId.value||requestSeq!==annotationLoadSeq)return  // nextTick 后还得再确认一次
    renderAnnotations()
  }catch{
    if(reqImageId===currentImageId.value&&requestSeq===annotationLoadSeq)annotations.value=[]
  }
  if(reqImageId!==currentImageId.value||requestSeq!==annotationLoadSeq)return
  dirty.value=false;undoStack.value=[];redoStack.value=[];clearSelection()
}

function displayAnnotations(data:AnnotationData[]){
  return data.map(a=>({
    class_id:a.class_id,
    confidence:a.confidence,
    polygon:sanitizePolygon(a.polygon.map(p=>Array.isArray(p)?{x:p[0],y:p[1]}:p)).map(origToDisp),
  })).filter(a=>a.polygon.length>=3)
}

function annotationMaskStyle(color:string){
  return {fill:color+'55',stroke:color,strokeWidth:0.375}
}

function renderPredictionPreview(){
  if(!canvas)return
  const layer=canvas.getObjects().filter(o=>(o as any)._predictionPreview)
  if(layer.length)canvas.remove(...layer)
  if(!currentImage.value||!showPredictionPreview.value||!currentPreview.value?.length){
    canvas.requestRenderAll()
    return
  }
  const W=dispW(),H=dispH(),zoom=canvas.getZoom()
  const masks:fabric.Object[]=[],boxes:fabric.Object[]=[],tags:fabric.Object[]=[]
  for(const prediction of currentPreview.value){
    const points=sanitizePolygon(prediction.polygon).map(origToDisp).map(p=>({x:p.x*W,y:p.y*H}))
    if(points.length<3)continue
    const color=clsColor(prediction.class_id)
    masks.push(new fabric.Polygon(points,{
      ...annotationMaskStyle(color),selectable:false,evented:false,objectCaching:false,
    }))
    const xs=points.map(p=>p.x),ys=points.map(p=>p.y)
    const minX=Math.min(...xs),minY=Math.min(...ys)
    const boxStyle={fill:'transparent',stroke:color,strokeWidth:1/zoom,
      selectable:false,evented:false,objectCaching:false}
    if(projectTaskType.value==='obb'&&points.length===4){
      boxes.push(new fabric.Polygon(points,boxStyle))
    }else{
      boxes.push(new fabric.Rect({...boxStyle,left:minX,top:minY,
        width:Math.max(...xs)-minX,height:Math.max(...ys)-minY}))
    }
    const name=prediction.class_name||clsName(prediction.class_id)
    const confidence=prediction.confidence==null?'':` ${formatConfidence(prediction.confidence)}`
    const tag=new fabric.Text(`推理:${name}${confidence}`,{
      left:0,top:0,fontFamily:'Microsoft YaHei, sans-serif',fontSize:13/zoom,
      originX:'left',originY:'top',fill:color,backgroundColor:labelBackground(color),
      selectable:false,evented:false,objectCaching:false,
    })
    tag.set({left:Math.max(0,Math.min(W-(tag.width||0),minX)),top:Math.max(0,minY-(tag.height||0))})
    tags.push(tag)
  }
  let index=canvas.getObjects().findIndex(o=>(o as any)._bg)+1
  for(const object of [...masks,...boxes,...tags]){
    ;(object as any)._predictionPreview=true
    canvas.insertAt(object,index++,false)
  }
  canvas.requestRenderAll()
}

function renderAnnotations(){
  if(!canvas||!currentImage.value)return
  canvas.getObjects().filter(o=>(o as any)._ann).forEach(o=>canvas!.remove(o))
  if(!showAnnotationLayer.value){
    removeVertexHandles()
    canvas.requestRenderAll()
    return
  }
  const W=dispW(),H=dispH()
  // 禁用 Fabric 原生拖动，避免和画布平移、空格编辑手势同时生效。
  const isSelectTool=currentTool.value==='select'
  annotations.value.forEach((ann,idx)=>{
    const c=clsColor(ann.class_id)
    const pts=ann.polygon.map(p=>({x:p.x*W,y:p.y*H}))
    const poly=new fabric.Polygon(pts,{
      ...annotationMaskStyle(c),
      selectable:false,
      hasControls:false,hasBorders:false,
      lockRotation:true,lockScalingX:true,lockScalingY:true,
      hoverCursor:isSelectTool?'grab':'default',
      objectCaching:false,
    })
    ;(poly as any)._ann=true
    ;(poly as any)._idx=idx
    canvas!.add(poly)
  })
  highlightSelected()
}

// ====== 多边形 / 折线 ======
function finishPointDrawing(append:boolean){
  const points=drawingPoints
  const isPolygon=currentTool.value==='polygon'
  cancelDrawing()
  if(!currentImage.value||points.length<(isPolygon?3:2))return
  const W=dispW(),H=dispH()
  const polygon=isPolygon?points.map(p=>({x:p.x/W,y:p.y/H})):rasterContour(points,brushSize.value,W,H)
  commitDrawing(polygon,append)
}

// ====== 涂抹 ======
function finishBrush(append:boolean){
  const points=brushPts
  brushPts=[]
  isBrushing=false;cleanTmp()
  if(!currentImage.value||points.length<2)return
  commitDrawing(rasterContour(points,brushSize.value,dispW(),dispH()),append)
}

// ====== 圆形 ======
function drawCirclePrev(p:{x:number;y:number}){
  if(!canvas||!circleStart)return;cleanTmp()
  const c=clsColor(selectedClassId.value)
  const r=Math.sqrt((p.x-circleStart.x)**2+(p.y-circleStart.y)**2)
  const ci=new fabric.Circle({left:circleStart.x-r,top:circleStart.y-r,radius:r,fill:c+'33',stroke:c,strokeWidth:0.5,selectable:false,evented:false})
  ;(ci as any)._tmp=true;canvas.add(ci);canvas.requestRenderAll()
}
function finishCircle(p:Point,append:boolean){
  const start=circleStart
  circleStart=null;cleanTmp()
  if(!currentImage.value||!start)return
  const r=Math.hypot(p.x-start.x,p.y-start.y)
  if(r<2)return
  const W=dispW(),H=dispH()
  const poly:Point[]=[]
  for(let i=0;i<32;i++){
    const a=2*Math.PI*i/32
    poly.push({x:(start.x+r*Math.cos(a))/W,y:(start.y+r*Math.sin(a))/H})
  }
  commitDrawing(poly,append)
}

// ====== 矩形 ======
function drawRectPrev(p:{x:number;y:number}){
  if(!canvas||!rectStart)return;cleanTmp()
  const c=clsColor(selectedClassId.value)
  const x=Math.min(rectStart.x,p.x),y=Math.min(rectStart.y,p.y)
  const w=Math.abs(p.x-rectStart.x),h=Math.abs(p.y-rectStart.y)
  const r=new fabric.Rect({left:x,top:y,width:w,height:h,fill:c+'33',stroke:c,strokeWidth:0.5,selectable:false,evented:false})
  ;(r as any)._tmp=true;canvas.add(r);canvas.requestRenderAll()
}
function finishRect(p:Point,append:boolean){
  const start=rectStart
  rectStart=null;cleanTmp()
  if(!currentImage.value||!start)return
  const W=dispW(),H=dispH()
  const x1=Math.min(start.x,p.x),y1=Math.min(start.y,p.y)
  const x2=Math.max(start.x,p.x),y2=Math.max(start.y,p.y)
  if(x2-x1<3||y2-y1<3)return
  const poly:Point[]=[
    {x:x1/W,y:y1/H},{x:x2/W,y:y1/H},{x:x2/W,y:y2/H},{x:x1/W,y:y2/H},
  ]
  commitDrawing(poly,append)
}

// ====== 像素级擦除 ======
function finishEraser(){
  isErasing=false;cleanTmp()
  if(eraserPts.length<2)return
  subtractEraserFromAnnotations(eraserPts,brushSize.value)
  eraserPts=[]
}

// ====== 框选擦除 ======
function drawBoxRect(p:{x:number;y:number}){
  if(!canvas||!boxEraserStart)return;cleanTmp()
  const x=Math.min(boxEraserStart.x,p.x),y=Math.min(boxEraserStart.y,p.y)
  const r=new fabric.Rect({left:x,top:y,width:Math.abs(p.x-boxEraserStart.x),height:Math.abs(p.y-boxEraserStart.y),fill:'rgba(255,0,0,0.15)',stroke:'#F44',strokeWidth:0.5,strokeDashArray:[4,4],selectable:false,evented:false})
  ;(r as any)._tmp=true;canvas.add(r);canvas.requestRenderAll()
}
function finishBoxEraser(){
  if(!canvas||!boxEraserStart||!currentImage.value){boxEraserStart=null;cleanTmp();return}
  const W=dispW(),H=dispH()
  const t=canvas.getObjects().find(o=>(o as any)._tmp&&o.type==='rect') as fabric.Rect
  if(!t){boxEraserStart=null;return}
  const l=(t.left||0)/W,tp=(t.top||0)/H,r=l+(t.width||0)/W,b=tp+(t.height||0)/H
  const rm:number[]=[];annotations.value.forEach((a,i)=>{if(a.polygon.some(p=>p.x>=l&&p.x<=r&&p.y>=tp&&p.y<=b))rm.push(i)})
  if(rm.length>0){pushUndo();for(let i=rm.length-1;i>=0;i--)annotations.value.splice(rm[i],1);dirty.value=true;clearSelection();removeVertexHandles();scheduleAutoSave()}
  boxEraserStart=null;cleanTmp();renderAnnotations()
}

// ====== 标记OK / 取消OK ======
function setLocalImageStatus(status:ImageInfo['status'], annotationCount=annotations.value.length){
  if(currentImage.value){
    currentImage.value.status=status
    currentImage.value.annotation_count=annotationCount
  }
  const il=imageList.value.find(i=>i.id===currentImageId.value)
  if(il){
    il.status=status
    il.annotation_count=annotationCount
    if(status==='reviewed')il.annotation_class_ids=[]
  }
}

async function ensureCanAddDefect(){
  if(currentImage.value?.status!=='reviewed')return true
  const imageId=currentImageId.value
  try{
    await ElMessageBox.confirm(
      '当前图片已标记为 OK，添加缺陷会取消 OK 状态，并按缺陷样本参与训练。是否继续？',
      '取消 OK 标记',
      {confirmButtonText:'继续标注缺陷',cancelButtonText:'取消',type:'warning'},
    )
    if(imageId!==currentImageId.value)return false
    setLocalImageStatus(annotations.value.length>0?'labeled':'unlabeled')
    return true
  }catch{
    return false
  }
}

async function markAsOk(){
  if(!currentImage.value||annotationEditsLocked.value)return
  finishCanvasGesture()
  const imageId=currentImageId.value
  if(annotations.value.length>0){
    try{
      await ElMessageBox.confirm(
        `当前已有 ${annotations.value.length} 个缺陷标注。标记 OK 会清空这些标注，并按 OK 负样本参与训练。是否继续？`,
        '标记 OK',
        {confirmButtonText:'清空并标记 OK',cancelButtonText:'取消',type:'warning'},
      )
    }catch{return}
  }
  if(currentImageId.value!==imageId||annotationEditsLocked.value)return
  markingOk.value=true
  try{
    if(saveInFlight)await saveInFlight
    clearAutoSaveTimer()
    // 状态更新在后端同一次事务内删除旧标注。
    await imageApi.updateStatus(imageId,'reviewed')
    pushUndo();annotations.value=[];dirty.value=false;clearSelection()
    saveState.value='idle'
    setLocalImageStatus('reviewed',0)
    renderAnnotations();ElMessage.success('已标记为OK（负样本）')
  }catch(e:any){
    ElMessage.error('标注为 OK 失败：'+(e?.response?.data?.detail||e?.message||''))
  }finally{
    markingOk.value=false
    if(dirty.value)queueAutoSave()
  }
}
async function completeCurrentImage(){
  if(!canCompleteImage.value||annotationEditsLocked.value||switchingImage)return
  if(isDrawing.value){ElMessage.warning('请先完成或取消正在绘制的标注');return}
  finishCanvasGesture()
  const imageId=currentImageId.value
  completingImage.value=true
  try{
    if(!(await handleSave({silent:true,immediate:true}))){
      ElMessage.error('当前标注保存失败，未完成标注')
      return
    }
    const {data}=await annotationApi.complete(imageId)
    if(currentImageId.value!==imageId)return
    setLocalImageStatus(data.status)
    ElMessage.success('已完成标注')
  }catch(e:any){
    ElMessage.error('完成标注失败：'+(e?.response?.data?.detail||e?.message||''))
  }finally{completingImage.value=false}
}

async function unmarkOk(){
  if(!currentImage.value)return
  const newStatus=annotations.value.length>0?'labeled':'unlabeled'
  await imageApi.updateStatus(currentImageId.value,newStatus)
  setLocalImageStatus(newStatus)
  ElMessage.info('已取消OK标记')
}
async function clearAll(){
  try{await ElMessageBox.confirm('确定清空所有标注？','清空',{confirmButtonText:'清空',cancelButtonText:'取消',type:'warning'})}catch{return}
  pushUndo();annotations.value=[];dirty.value=true;clearSelection();removeVertexHandles();renderAnnotations();scheduleAutoSave()
}

// ====== 通用 ======
/**
 * 将顶点 clamp 到 [0,1]，并去除连续重复点。
 * 确保后端校验 (PointSchema ge=0 le=1) 不会因越界报 422。
 */
function sanitizePolygon(polygon:Point[]):Point[]{
  const out:Point[]=[]
  for(const p of polygon){
    const x=Math.max(0,Math.min(1,Number(p.x)||0))
    const y=Math.max(0,Math.min(1,Number(p.y)||0))
    // 去重相邻完全相同点（避免 0 长度边）
    const last=out[out.length-1]
    if(!last||Math.abs(last.x-x)>1e-6||Math.abs(last.y-y)>1e-6) out.push({x,y})
  }
  return out
}

async function commitDrawing(polygon:Point[],append:boolean){
  const image=currentImage.value,classId=selectedClassId.value
  const cleaned=sanitizePolygon(polygon)
  if(!image||cleaned.length<3)return
  if(image.status==='reviewed'&&!(await ensureCanAddDefect()))return
  if(image!==currentImage.value||classId!==selectedClassId.value)return

  let merge:ReturnType<typeof mergeOverlappingPolygons>=null
  if(append){
    const candidates=annotations.value.flatMap((ann,index)=>ann.class_id===classId?[{index,polygon:ann.polygon}]:[])
    try{
      merge=mergeOverlappingPolygons(cleaned,candidates)
      if(merge){
        merge.polygon=sanitizePolygon(merge.polygon)
        if(merge.polygon.length<3)throw new Error('融合轮廓无效')
      }
    }catch{
      merge=null
      ElMessage.warning('融合轮廓无法保存，本次绘制保留为新标注')
    }
  }
  pushUndo()
  if(merge){
    const indices=new Set(merge.indices)
    const mergedAnnotation={class_id:classId,polygon:merge.polygon}
    annotations.value=annotations.value.flatMap((ann,index)=>
      index===merge.indices[0]?[mergedAnnotation]:indices.has(index)?[]:[ann])
    clearSelection()
  }else{
    annotations.value.push({class_id:classId,polygon:cleaned})
  }
  setLocalImageStatus('labeled',annotations.value.length)
  dirty.value=true
  renderAnnotations()
  scheduleAutoSave()
}

function addDraftPoint(p:Point){
  if(!canvas)return
  clearDraftPreview()
  const marks:fabric.Object[]=[]
  const previous=drawingPoints[drawingPoints.length-1]
  if(previous&&(previous.x!==p.x||previous.y!==p.y))marks.push(dashedDraftLine(previous,p))
  const radius=1.5/canvas.getZoom()
  const dot=new fabric.Circle({left:p.x-radius,top:p.y-radius,radius,fill:'#fff',selectable:false,evented:false})
  ;(dot as any)._tmp=true
  marks.push(dot)
  canvas.add(...marks)
  draftMarks.push(marks)
  drawingPoints.push({x:p.x,y:p.y})
  isDrawing.value=true
  canvas.requestRenderAll()
}
function undoDraftPoint(){
  if(!canvas)return
  drawingPoints.pop()
  const marks=draftMarks.pop()
  if(marks)canvas.remove(...marks)
  clearDraftPreview()
  isDrawing.value=drawingPoints.length>0
  canvas.requestRenderAll()
}
function drawDotAt(p:{x:number;y:number},color:string){
  if(!canvas)return
  const d=new fabric.Circle({left:p.x-brushSize.value/2,top:p.y-brushSize.value/2,radius:brushSize.value/2,fill:color,selectable:false,evented:false})
  ;(d as any)._tmp=true;canvas.add(d)
}
function dashedDraftLine(start:Point,end:Point){
  const zoom=canvas!.getZoom()
  const line=new fabric.Line([start.x,start.y,end.x,end.y],{
    stroke:clsColor(selectedClassId.value),strokeWidth:1.25/zoom,
    strokeDashArray:[5/zoom,3/zoom],selectable:false,evented:false,objectCaching:false,
  })
  ;(line as any)._tmp=true
  return line
}
function clearDraftPreview(){
  if(draftPreview)canvas?.remove(draftPreview)
  draftPreview=null
}
function drawTmpLine(p:Point){
  if(!canvas||drawingPoints.length===0)return
  clearDraftPreview()
  draftPreview=dashedDraftLine(drawingPoints[drawingPoints.length-1],p)
  canvas.add(draftPreview);canvas.requestRenderAll()
}
function cancelDrawing(){
  isDrawing.value=false;drawingPoints=[];draftMarks=[];draftPreview=null
  isBrushing=false;brushPts=[];isErasing=false;eraserPts=[]
  circleStart=null;rectStart=null;boxEraserStart=null;cleanTmp()
}
function cleanTmp(){if(!canvas)return;canvas.getObjects().filter(o=>(o as any)._tmp).forEach(o=>canvas!.remove(o));canvas.requestRenderAll()}
function clearSelection(){
  selectedAnnIndices.value=new Set()
  selectedAnnIdx.value=-1
  removeVertexHandles()
  highlightSelected()
}

function applySelection(indices:Set<number>,primary:number){
  selectedAnnIndices.value=indices
  selectedAnnIdx.value=indices.has(primary)?primary:([...indices].pop()??-1)
  highlightSelected()
  showSelectionHandles()
  nextTick(centerSelectedAnnotation)
}

async function selectAnn(idx:number,toggle=false){
  if(!annotations.value[idx])return
  if(!showAnnotationLayer.value){
    showAnnotationLayer.value=true
    await nextTick()
  }
  const indices=toggle?new Set(selectedAnnIndices.value):new Set<number>()
  if(toggle&&indices.has(idx))indices.delete(idx)
  else indices.add(idx)
  applySelection(indices,indices.has(idx)?idx:selectedAnnIdx.value)
}

function resetReclassify(){
  reclassifyMode.value=false
  reclassifyTargets.clear()
  reclassifyClassId.value=undefined
}

function toggleReclassifyMode(){
  if(reclassifyMode.value){resetReclassify();return}
  if(!canReclassify.value||annotationEditsLocked.value||switchingImage||isDrawing.value)return
  finishCanvasGesture()
  reclassifyMode.value=true
}

function toggleReclassifyTarget(annotation:AnnotationData){
  if(!reclassifyMode.value||!canReclassify.value||annotationEditsLocked.value||switchingImage||isDrawing.value)return
  if(reclassifyTargets.has(annotation))reclassifyTargets.delete(annotation)
  else reclassifyTargets.add(annotation)
}

function applyReclassify(){
  const classId=reclassifyClassId.value
  if(classId==null||!reclassifyMode.value||!canApplyReclassify.value||annotationEditsLocked.value||switchingImage||isDrawing.value)return
  finishCanvasGesture()
  pushUndo()
  for(const {index,annotation} of reclassifySelection.value){
    if(annotation.class_id===classId)continue
    // 旧分数反映原推理类别，改类后清除。
    annotations.value[index]={...annotation,class_id:classId,class_name:undefined,class_color:undefined,confidence:null}
  }
  resetReclassify()
  dirty.value=true
  renderAnnotations()
  showSelectionHandles()
  scheduleAutoSave()
}

function centerSelectedAnnotation(){
  const list=annListRef.value
  const row=list?.querySelector<HTMLElement>(`[data-ann-index="${selectedAnnIdx.value}"]`)
  if(!list||!row)return
  const offset=row.getBoundingClientRect().top-list.getBoundingClientRect().top
  list.scrollTop+=offset-(list.clientHeight-row.offsetHeight)/2
}

function formatConfidence(conf:number){return `${(conf*100).toFixed(1)}%`}

// 在上一版 6px 基础上再缩小三分之二，适应窗口时为 2px，随后同比缩放。
let annotationLabelReferenceZoom=1
function labelBackground(color:string){
  if(!/^#[0-9a-f]{6}$/i.test(color))return '#000'
  const r=parseInt(color.slice(1,3),16),g=parseInt(color.slice(3,5),16),b=parseInt(color.slice(5,7),16)
  const linear=(channel:number)=>{
    const v=channel/255
    return v<=.04045?v/12.92:((v+.055)/1.055)**2.4
  }
  // Choose a contrasting backdrop without changing the actual project category color.
  const luminance=.2126*linear(r)+.7152*linear(g)+.0722*linear(b)
  return luminance<.179?'#fff':'#000'
}

function drawAnnotationLabels(){
  if(!canvas||!showAnnotationLayer.value||(!showClassNames.value&&!showConfidence.value))return
  const ctx=canvas.getContext()
  const ratio=canvas.getRetinaScaling()
  const scale=canvas.getZoom()/annotationLabelReferenceZoom/6
  const labelHeight=21*scale
  ctx.save()
  ctx.setTransform(ratio,0,0,ratio,0,0)
  ctx.font=`${12*scale}px "ChillRoundF", "Microsoft YaHei", sans-serif`
  ctx.textBaseline='middle'
  // 选中对象最后绘制，密集标注时优先看清它的完整名称与置信度。
  const objects=canvas.getObjects().filter(o=>(o as any)._ann)
  objects.sort((a,b)=>Number((a as any)._idx===selectedAnnIdx.value)-Number((b as any)._idx===selectedAnnIdx.value))
  for(const object of objects){
    const idx=(object as any)._idx
    const ann=annotations.value[idx]
    if(!ann)continue
    const parts=[]
    if(showClassNames.value)parts.push(`#${idx+1} 标注:${clsName(ann.class_id)}`)
    if(showConfidence.value&&ann.confidence!=null)parts.push(formatConfidence(ann.confidence))
    if(!parts.length)continue
    const bounds=object.getBoundingRect(false,true)
    if(bounds.left+bounds.width<0||bounds.top+bounds.height<0||bounds.left>canvas.width!||bounds.top>canvas.height!)continue
    const label=(showClassNames.value?'':'标注:')+parts.join(' · ')
    const width=ctx.measureText(label).width+12*scale
    const left=Math.max(0,Math.min(bounds.left,canvas.width!-width))
    const top=Math.max(0,Math.min(bounds.top-labelHeight-2*scale,canvas.height!-labelHeight))
    const color=clsColor(ann.class_id)
    ctx.fillStyle=labelBackground(color)
    ctx.fillRect(left,top,width,labelHeight)
    ctx.fillStyle=color
    ctx.fillRect(left,top,(selectedAnnIndices.value.has(idx)?5:3)*scale,labelHeight)
    ctx.fillText(label,left+7*scale,top+labelHeight/2)
  }
  ctx.restore()
}

function highlightSelected(){
  if(!canvas)return
  canvas.getObjects().forEach(o=>{
    if((o as any)._ann){
      const selected=selectedAnnIndices.value.has((o as any)._idx)
      o.set({strokeWidth:selected?0.75:0.375,opacity:selectedAnnIndices.value.size===0||selected?1:0.7})
    }
  })
  canvas.requestRenderAll()
}

// ====== 所有选中对象的顶点与旋转手柄；左拖顶点，空格拖对象或绿点 ======
function showSelectionHandles(){
  removeVertexHandles()
  if(!canvas||!currentImage.value||!showAnnotationLayer.value||currentTool.value!=='select')return
  const W=dispW(),H=dispH()
  // 当前对象最后绘制，重叠手柄时优先响应最近选择的对象。
  const indices=[...selectedAnnIndices.value].sort((a,b)=>Number(a===selectedAnnIdx.value)-Number(b===selectedAnnIdx.value))
  for(const idx of indices){
    const ann=annotations.value[idx]
    if(!ann)continue
    const points=ann.polygon.map(p=>({x:p.x*W,y:p.y*H}))
    const cx=points.reduce((s,p)=>s+p.x,0)/points.length,cy=points.reduce((s,p)=>s+p.y,0)/points.length
    const rotating=canvasGesture?.kind==='rotate'&&canvasGesture.hit===idx&&canvasGesture.moved
    const rotPoint=rotating?canvasGesture!.end:{x:cx,y:Math.max(8,Math.min(...points.map(p=>p.y))-22)}
    const stem=new fabric.Line([cx,cy,rotPoint.x,rotPoint.y],{
      stroke:'#52C41A',strokeWidth:1,strokeDashArray:[3,3],selectable:false,evented:false,
    })
    ;(stem as any)._handle=true
    canvas.add(stem);editHandles.push(stem)
    const addHandle=(p:Point,radius:number,pointIndex?:number)=>{
      const rotation=pointIndex===undefined
      const handle=new fabric.Circle({
        left:p.x-radius,top:p.y-radius,radius,
        fill:rotation?'#52C41A':'#fff',stroke:rotation?'#fff':'#409EFF',strokeWidth:rotation?1.5:0.2,
        hasControls:false,hasBorders:false,selectable:false,evented:true,hoverCursor:rotation?'grab':'move',
        originX:'left',originY:'top',
      })
      Object.assign(handle,{_handle:true,_annIdx:idx,_ptIdx:pointIndex,_rotHandle:rotation})
      canvas!.add(handle);editHandles.push(handle)
    }
    addHandle(rotPoint,5)
    points.forEach((p,i)=>addHandle(p,0.6,i))
  }
  canvas.requestRenderAll()
}

function removeVertexHandles(){
  if(!canvas)return
  editHandles.forEach(handle=>canvas!.remove(handle))
  editHandles=[]
}

// ====== 复制粘贴 ======
function copyAnn(){
  if(selectedAnnIdx.value<0)return
  const ann=annotations.value[selectedAnnIdx.value]
  if(!ann)return
  // 剪贴板统一存原图坐标系，粘贴时再转当前显示坐标系（旋转前后复制粘贴不错位）
  clipboard={class_id:ann.class_id,polygon:ann.polygon.map(dispToOrig)}
  ElMessage.info('已复制')
}
async function pasteAnn(){
  if(!showAnnotationLayer.value)return
  if(!clipboard||!currentImage.value)return
  if(!(await ensureCanAddDefect()))return
  const W=dispW(),H=dispH()
  // 像素偏移 20px，转归一化
  const dx=20/W,dy=20/H
  const newPoly=clipboard.polygon.map(origToDisp).map(p=>({
    x:Math.max(0,Math.min(1,p.x+dx)),
    y:Math.max(0,Math.min(1,p.y+dy)),
  }))
  pushUndo()
  annotations.value.push({class_id:clipboard.class_id,polygon:newPoly})
  setLocalImageStatus('labeled',annotations.value.length)
  dirty.value=true
  renderAnnotations()
  applySelection(new Set([annotations.value.length-1]),annotations.value.length-1)
  scheduleAutoSave()
  ElMessage.success('已粘贴')
}
function delAnn(idx:number){pushUndo();annotations.value.splice(idx,1);dirty.value=true;clearSelection();removeVertexHandles();renderAnnotations();scheduleAutoSave()}
function pushUndo(snapshot=JSON.stringify(annotations.value)){undoStack.value.push(snapshot);redoStack.value=[];if(undoStack.value.length>50)undoStack.value.shift()}
function undo(){
  finishCanvasGesture()
  if(isDrawing.value){undoDraftPoint();return}
  if(!undoStack.value.length)return
  redoStack.value.push(JSON.stringify(annotations.value))
  annotations.value=JSON.parse(undoStack.value.pop()!)
  dirty.value=true;clearSelection();renderAnnotations();scheduleAutoSave()
}
function redo(){finishCanvasGesture();if(!canRedo.value)return;undoStack.value.push(JSON.stringify(annotations.value));annotations.value=JSON.parse(redoStack.value.pop()!);dirty.value=true;clearSelection();renderAnnotations();scheduleAutoSave()}

/**
 * 标注变化后调度自动保存（600ms 防抖）。
 * 频繁拖动顶点不会每次都触发请求，最后一次操作 600ms 后才发。
 */
function scheduleAutoSave(){
  if(!dirty.value)return
  editRevision++
  queueAutoSave()
}

function clearAutoSaveTimer(){
  if(autoSaveTimer){clearTimeout(autoSaveTimer);autoSaveTimer=null}
}

function queueAutoSave(){
  if(!dirty.value||markingOk.value)return
  saveState.value='pending'
  clearAutoSaveTimer()
  autoSaveTimer=setTimeout(()=>{
    autoSaveTimer=null
    void handleSave({silent:true})
  },600)
}

function annotationsForSave(){
  return annotations.value.map(a=>({
    ...a,
    polygon:sanitizePolygon(a.polygon.map(dispToOrig)),
  })).filter(a=>a.polygon.length>=3)
}

async function handleSave(opt:{silent?:boolean;immediate?:boolean}={}):Promise<boolean>{
  if(markingOk.value)return false
  if(canvasGesture?.snapshot){queueAutoSave();return false}
  if(saveInFlight){
    const saved=await saveInFlight
    if(saved&&opt.immediate&&dirty.value)return handleSave(opt)
    return saved&&!dirty.value
  }
  if(!dirty.value)return true
  clearAutoSaveTimer()
  const imgId=currentImageId.value
  const revision=editRevision
  const payload=annotationsForSave()
  saving.value=true
  saveState.value='saving'
  const request=(async()=>{
    try{
      await annotationApi.save(imgId,payload)
      const image=imageList.value.find(i=>i.id===imgId)
      if(image){
        image.annotation_count=payload.length
        image.annotation_class_ids=[...new Set(payload.map(a=>a.class_id))]
        if(imgId!==currentImageId.value||revision===editRevision)image.status=payload.length?'labeled':'unlabeled'
      }
      if(imgId===currentImageId.value){
        if(revision===editRevision){
          dirty.value=false
          saveState.value='saved'
          setTimeout(()=>{if(saveState.value==='saved')saveState.value='idle'},2000)
          if(!opt.silent)ElMessage.success('保存成功')
        }else{
          queueAutoSave()
        }
      }
      return true
    }catch(e:any){
      saveState.value='error'
      if(!opt.silent)ElMessage.error('保存失败：'+(e?.response?.data?.detail||e?.message||''))
      return false
    }
  })()
  saveInFlight=request
  let saved:boolean
  try{saved=await request}
  finally{saveInFlight=null;saving.value=false}
  if(saved&&opt.immediate&&dirty.value)return handleSave(opt)
  return saved&&!dirty.value
}

async function confirmSaveBeforeLeaving(){
  if(await handleSave({silent:true,immediate:true}))return true
  try{
    await ElMessageBox.confirm('标注保存失败，仍要离开当前图片吗？','提示',{
      confirmButtonText:'丢弃并离开',cancelButtonText:'留下',type:'warning',
    })
    dirty.value=false
    clearAutoSaveTimer()
    return true
  }catch{return false}
}

async function switchImage(id:number){
  if(id===currentImageId.value||switchingImage||imageStatusChanging.value)return
  switchingImage=true
  try{
    finishCanvasGesture()
    if(!(await confirmSaveBeforeLeaving()))return
    removeVertexHandles();clearSelection()
    currentImageId.value=id
    await loadImageAndAnnotations()
  }finally{switchingImage=false}
}

function imageAnnotationCount(image:ImageInfo){
  return loadedAnnotationsId.value===image.id?annotations.value.length:image.annotation_count
}

function matchesImageFilter(image:ImageInfo){
  if(predictionClassFilter.value&&!previewByImage.get(image.id)?.some(a=>a.class_id===predictionClassFilter.value))return false
  if(imageClassFilter.value){
    const classes=loadedAnnotationsId.value===image.id
      ?annotations.value.map(ann=>ann.class_id):image.annotation_class_ids
    if(!classes?.includes(imageClassFilter.value))return false
  }
  if(imageFilter.value==='all')return true
  if(imageFilter.value==='ok')return image.status==='reviewed'
  if(image.status==='reviewed')return false
  const count=imageAnnotationCount(image)
  return imageFilter.value==='labeled'?count>0:count===0
}

function clearImageFilters(){
  imageFilter.value='all'
  imageClassFilter.value=0
  predictionClassFilter.value=0
}

function findNeighborImage(step:1|-1){
  const images=imageList.value
  for(let index=currentProjectImageIdx.value+step;index>=0&&index<images.length;index+=step){
    if(matchesImageFilter(images[index]))return images[index]
  }
}
function prevImage(){if(previousImage.value)switchImage(previousImage.value.id)}
function nextImage(){if(followingImage.value)switchImage(followingImage.value.id)}
function goBack(){router.push(`/project/${props.projectId}`)}
function zoomFit(){
  if(!canvas||!canvasAreaRef.value)return
  finishCanvasGesture()
  const bg=canvas.getObjects().find(o=>(o as any)._bg);if(!bg)return
  // 用显示坐标系尺寸（旋转 90/270 时宽高互换），不能直接用 fabric 对象的 width/height
  const cw=canvasAreaRef.value.clientWidth,ch=canvasAreaRef.value.clientHeight
  const iw=dispW(),ih=dispH()
  const z=Math.min(cw/iw,ch/ih)*0.95
  annotationLabelReferenceZoom=z
  // 一次更新视口及命中坐标，避免适应窗口后多边形仍使用旧的点击范围。
  canvas.setViewportTransform([z,0,0,z,(cw-iw*z)/2,(ch-ih*z)/2])
  canvas.requestRenderAll();zoomLevel.value=z
}
function onKD(e:KeyboardEvent){
  if(previewDialogOpen.value||filterOpen.value)return
  if((e.target as HTMLElement)?.closest('input:not([type="radio"]):not([type="checkbox"]):not([type="button"]):not([type="submit"]),textarea,select,[contenteditable="true"],[role="spinbutton"]'))return
  if(annotationEditsLocked.value&&e.ctrlKey&&['z','y','s','v'].includes(e.key.toLowerCase())){e.preventDefault();return}
  if(e.key==='Control')ctrlDown.value=true
  else if(e.code==='Space'){e.preventDefault();spaceDown.value=true}
  else if(!e.ctrlKey&&!e.metaKey&&!e.altKey&&(e.key==='v'||e.key==='V')){
    e.preventDefault()
    if(currentTool.value!=='select'){currentTool.value='select';onToolChange()}
  }
  else if(e.key==='Escape'){finishCanvasGesture(true);cancelDrawing()}
  else if(e.key==='Enter'&&isDrawing.value){e.preventDefault();finishPointDrawing(e.shiftKey)}
  else if(e.ctrlKey&&e.key.toLowerCase()==='z'){e.preventDefault();undo()}
  else if(e.ctrlKey&&e.key==='y'){e.preventDefault();redo()}
  else if(e.ctrlKey&&e.key==='s'){e.preventDefault();handleSave({immediate:true})}
  else if(e.ctrlKey&&(e.key==='c'||e.key==='C')){e.preventDefault();copyAnn()}
  else if(e.ctrlKey&&(e.key==='v'||e.key==='V')){e.preventDefault();pasteAnn()}
  else if(!e.ctrlKey&&(e.key==='a'||e.key==='ArrowLeft'))prevImage()
  else if(!e.ctrlKey&&(e.key==='d'||e.key==='ArrowRight'))nextImage()
  else if(!e.ctrlKey&&(e.key==='r'||e.key==='R'))rotateView(90)
}
function onKU(e:KeyboardEvent){
  if(e.code==='Space')spaceDown.value=false
  if(e.key==='Control')ctrlDown.value=e.ctrlKey
}
function getThumbUrl(id:number){return imageApi.getFileUrl(id,true)}
function clsColor(cid:number){return defectClasses.value.find(c=>c.id===cid)?.color||'#FF0000'}
function clsName(cid:number){return defectClasses.value.find(c=>c.id===cid)?.name||'未知'}
function cntCls(cid:number){return annotations.value.filter(a=>a.class_id===cid).length}
function stText(s:string){return({unlabeled:'未标注',labeling:'标注中',labeled:'已标注',reviewed:'OK'})[s]||s}
function imgSC(img:ImageInfo){return{'sc-u':img.status==='unlabeled','sc-l':img.status==='labeled','sc-r':img.status==='reviewed'}}
// resize 监听器在 onMounted / onBeforeUnmount 里配对管理（见上方），避免每次进入标注页都泄漏一个监听器
</script>

<style scoped>
@font-face{font-family:ChillRoundF;src:url('/fonts/ChillRoundF.ttf') format('truetype');font-style:normal;font-weight:400;font-display:swap}
.annotator{display:flex;flex-direction:column;height:100vh;background:#1a1a1a;color:#ddd;outline:none}
.toolbar{display:grid;grid-template-columns:minmax(160px,1fr) minmax(0,max-content) minmax(160px,1fr);align-items:center;padding:6px 12px;background:#2d2d2d;border-bottom:1px solid #444;height:48px;box-sizing:border-box;gap:12px;flex-shrink:0}
.toolbar-left,.toolbar-center,.toolbar-status{display:flex;align-items:center;gap:6px}
.toolbar-left{width:100%;max-width:300px;min-width:0}
.toolbar-left .el-button,.toolbar-left .el-divider,.toolbar-left .el-tag{flex-shrink:0}
.toolbar-center{min-width:0;overflow-x:auto;white-space:nowrap}
.toolbar-center>*{flex-shrink:0}
.toolbar-center :deep(.el-radio-group){display:inline-flex;flex-wrap:nowrap}
.toolbar-status{justify-self:end;flex-shrink:0}
.inference-toolbar{display:flex;align-items:center;gap:10px;padding:6px 12px;background:#252525;border-bottom:1px solid #444;min-height:44px;box-sizing:border-box;flex-shrink:0;overflow-x:auto;white-space:nowrap}
.inference-toolbar>*{flex-shrink:0}
.inference-toolbar>:first-child{margin-left:auto}
.filename{font-weight:500;font-size:14px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.brush-size-ctrl{display:flex;align-items:center;gap:6px}
.ctrl-label{font-size:12px;color:#aaa}.ctrl-value{font-size:12px;color:#aaa;min-width:36px}
.seg-view-controls{display:flex;align-items:center;gap:8px;margin-left:8px}
.channel-radio{white-space:nowrap}
.main-area{display:flex;flex:1;overflow:hidden}
.nav-panel{width:200px;background:#252525;border-right:1px solid #444;display:flex;flex-direction:column}
.nav-header{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 12px;font-size:13px;font-weight:600;border-bottom:1px solid #333;color:#aaa}
.image-filter-content{display:grid;gap:7px}
.image-filter-label{font-size:12px;font-weight:600}
.image-filter-select{width:100%}
.image-filter-content small{color:#606266;line-height:1.4}
.image-filter-content > .el-button{justify-self:start;margin:0}
.nav-list{flex:1;overflow-y:auto}
.nav-empty{padding:16px 8px;text-align:center;font-size:12px;color:#999}
.nav-item{display:flex;align-items:center;gap:8px;padding:6px 8px;cursor:pointer;border-bottom:1px solid #333;border-left:3px solid transparent;transition:all .15s}
.nav-item:hover{background:#333}.nav-item.active{background:#1a3a5c;border-left-color:#409EFF}
.nav-item.sc-u{border-left-color:#555}.nav-item.sc-l{border-left-color:#E6A23C}.nav-item.sc-r{border-left-color:#67C23A}
.nav-thumb{width:48px;height:48px;object-fit:cover;border-radius:4px;background:#333}
.nav-info{flex:1;min-width:0}.nav-filename{font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#ccc}
.nav-status-row{display:flex;align-items:center;gap:4px;margin-top:2px}
.status-dot{width:8px;height:8px;border-radius:50%;flex-shrink:0}
.dot-unlabeled{background:#555}.dot-labeling{background:#E6A23C}.dot-labeled{background:#E6A23C;box-shadow:0 0 4px #E6A23C}.dot-reviewed{background:#67C23A;box-shadow:0 0 4px #67C23A}
.nav-status-text{font-size:10px;color:#999}
.nav-ann-count{font-size:10px;background:#555;color:#eee;padding:0 5px;border-radius:8px;margin-left:auto}
.nav-footer{display:flex;gap:4px;padding:8px;border-top:1px solid #333}
.canvas-area{flex:1;position:relative;overflow:hidden}
.draw-hint{position:absolute;bottom:12px;left:50%;transform:translateX(-50%);background:rgba(0,0,0,.7);color:#eee;padding:6px 16px;border-radius:20px;font-size:12px;pointer-events:none}
.side-panel{--ann-row-height:36px;width:270px;flex-shrink:0;min-height:0;background:#252525;border-left:1px solid #444;display:flex;flex-direction:column}
.class-section{flex:1;min-height:120px;overflow:hidden;display:flex;flex-direction:column}
.class-section .class-list{flex:1;min-height:0;overflow-y:auto}
.annotations-section{flex:0 1 auto;min-height:0;display:flex;flex-direction:column}
.ann-list{height:calc(var(--ann-row-height) * 10);flex:0 1 auto;min-height:0;overflow-y:auto;position:relative}
.display-options{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:center;gap:3px 8px;padding:6px 10px;flex-shrink:0}
.display-options :deep(.el-checkbox){color:#ddd;margin-right:0;height:22px}
.display-options :deep(.el-checkbox__label){font-size:11px;padding-left:4px;line-height:18px}
.preview-progress{font-size:12px;color:#9ae9f8;white-space:nowrap}
.preview-form-help{color:#606266;margin-left:8px;line-height:1.4}
.inference-mode-help{flex-basis:100%;color:#606266;line-height:1.4;padding-top:7px}
.inference-model-field{width:100%}
.status-action{min-width:104px;font-weight:600}
.selected-summary{padding:6px 12px;background:#15354e;font-size:12px;color:#d2eaff;overflow-wrap:anywhere;flex-shrink:0}
.ann-header{display:flex;align-items:center;gap:8px;white-space:nowrap}
.panel-title.ann-header{padding-block:6px}
.reclassify-actions{display:flex;align-items:center;gap:4px;min-width:0}
.reclassify-actions :deep(.el-button){width:24px;padding:0;flex-shrink:0}
.reclassify-select{width:100px;min-width:0}
.reclassify-select :deep(.el-select__wrapper:not(.is-disabled)){background:#203f56;box-shadow:0 0 0 1px #58778d inset}
.reclassify-select :deep(.el-select__wrapper.is-focused){box-shadow:0 0 0 1px #409eff inset}
.reclassify-select :deep(.el-select__wrapper:not(.is-disabled) .el-select__placeholder),
.reclassify-select :deep(.el-select__wrapper:not(.is-disabled) .el-select__caret){color:#e0effa}
.reclassify-option{display:flex;align-items:center;gap:8px}
.reclassify-checkbox{width:14px;height:14px;margin:0 2px 0 0;flex-shrink:0;accent-color:#409eff;cursor:pointer}
.ann-confidence{display:block;color:#93caff;font-size:11px;line-height:14px}
.panel-section{border-bottom:1px solid #333}.panel-title{padding:10px 12px;font-size:13px;font-weight:600;color:#aaa;flex-shrink:0}
.class-list{padding:0 8px 10px}
.class-item{display:flex;align-items:center;gap:8px;padding:8px 10px;border-radius:6px;cursor:pointer;transition:background .15s}
.class-item:hover{background:#333}.class-item.active{background:#1a3a5c}
.class-dot{width:14px;height:14px;border-radius:3px;flex-shrink:0}.class-name{flex:1;font-size:13px}.class-count{font-size:12px;color:#888}
.empty-hint{padding:20px;text-align:center;color:#666;font-size:13px}
.ann-item{display:flex;align-items:center;gap:6px;height:var(--ann-row-height);box-sizing:border-box;padding:4px 9px;border-left:3px solid transparent;cursor:pointer;transition:background .15s}
.ann-item:hover{background:#333}.ann-item.selected{background:#1a3a5c;border-left-color:#409eff}
.ann-label{flex:1;min-width:0;font-size:12px;line-height:14px}.ann-name{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ann-points{font-size:11px;color:#888;flex-shrink:0}
.statusbar{display:flex;align-items:center;gap:24px;padding:4px 16px;background:#2d2d2d;border-top:1px solid #444;font-size:12px;color:#888}
.status-shortcuts{margin-left:auto;color:#666}
.save-indicator{font-size:12px;min-width:80px;text-align:right;transition:color .2s}
.save-indicator.idle{color:transparent}
.save-indicator.pending{color:#E6A23C}
.save-indicator.saving{color:#909399}
.save-indicator.saved{color:#67C23A}
.save-indicator.error{color:#F56C6C;font-weight:600}
</style>
