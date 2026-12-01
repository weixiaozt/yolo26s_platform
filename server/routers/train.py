# -*- coding: utf-8 -*-
"""
训练管理 API
"""

import logging
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models.project import Project
from ..models.train_task import TrainTask, TrainEpochLog
from ..schemas.train_task import TrainTaskCreate, TrainTaskOut, EpochLogOut

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["训练管理"])


@router.post("/projects/{project_id}/train", response_model=TrainTaskOut, status_code=201)
def create_train_task(
    project_id: int,
    body: TrainTaskCreate,
    db: Session = Depends(get_db),
):
    """创建训练任务（异步执行）"""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 将项目参数合并到训练配置中
    config = body.config.model_dump()
    config["resize_h"] = project.resize_h
    config["resize_w"] = project.resize_w
    config["crop_size"] = project.crop_size
    config["overlap"] = project.overlap

    task = TrainTask(
        project_id=project_id,
        task_name=body.task_name,
        config=config,
        epochs=config.get("epochs", 200),
        status="pending",
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    # 提交 Celery 异步任务
    from ..tasks.train_task import run_training_pipeline
    task_id = task.id
    try:
        celery_result = run_training_pipeline.delay(task_id)
    except Exception:
        log.exception("Could not dispatch training task %s", task_id)
        db.rollback()
        changed = (db.query(TrainTask).filter(TrainTask.id == task_id, TrainTask.status == "pending")
                   .update({"status":"failed", "finished_at":datetime.now(),
                            "error_message":"训练队列不可用，任务未能投递，请稍后重试。"}, synchronize_session=False))
        db.commit()
        # Broker acknowledgement can be lost even after a worker has started the task.
        if not changed:
            current = db.get(TrainTask, task_id)
            if current and current.status in ("preparing", "training", "exporting", "completed"):
                return current
        raise HTTPException(status_code=503, detail="训练队列不可用，任务未能投递，请稍后重试。")
    task.celery_task_id = celery_result.id
    db.commit()
    db.refresh(task)

    return task


@router.get("/projects/{project_id}/train/tasks")
def list_train_tasks(project_id: int, db: Session = Depends(get_db)):
    """获取项目的训练任务列表"""
    project = db.query(Project).filter(Project.id == project_id).first()
    is_cls_project = bool(project and project.task_type == "cls")
    tasks = (
        db.query(TrainTask)
        .filter(TrainTask.project_id == project_id)
        # 加 id 做 tiebreaker：created_at 精度只到秒，并行提交的多个 task
        # 时间会完全相同，仅按时间排序会按插入顺序（正序）返回，最新的反而沉底。
        .order_by(TrainTask.created_at.desc(), TrainTask.id.desc())
        .all()
    )
    result = []
    for t in tasks:
        d = TrainTaskOut.model_validate(t).model_dump()
        # 任务配置历史上没有持久化 task_type，前端无法仅凭 best_map50
        # 判断分类任务，导致分类项目仍显示“mAP50”。返回时以所属项目为准
        # 补齐展示字段；不改变数据库中的历史配置。
        d["config"] = {**(d.get("config") or {}), "task_type": project.task_type}
        # 分类任务的最佳指标是 epoch 日志里的 Top-1，不是 train_tasks.best_map50。
        # 兼容旧表结构：继续复用 best_map50 输出字段，但在 API 中动态填入真实值。
        if is_cls_project:
            best_top1 = (
                db.query(func.max(TrainEpochLog.top1_acc))
                .filter(TrainEpochLog.task_id == t.id)
                .scalar()
            )
            if best_top1 is not None:
                d["best_map50"] = float(best_top1)
        # 从 config 中提取类别数
        if t.config and "class_names" in t.config:
            d["num_classes"] = len(t.config["class_names"])
        result.append(d)
    return result


@router.get("/train/tasks/{task_id}", response_model=TrainTaskOut)
def get_train_task(task_id: int, db: Session = Depends(get_db)):
    """获取训练任务详情"""
    task = db.query(TrainTask).filter(TrainTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@router.get("/train/tasks/{task_id}/epochs", response_model=list[EpochLogOut])
def get_epoch_logs(task_id: int, db: Session = Depends(get_db)):
    """获取训练 Epoch 日志（用于前端绘制训练曲线）"""
    logs = (
        db.query(TrainEpochLog)
        .filter(TrainEpochLog.task_id == task_id)
        .order_by(TrainEpochLog.epoch)
        .all()
    )
    return logs


@router.post("/train/tasks/{task_id}/cancel")
def cancel_train_task(task_id: int, db: Session = Depends(get_db)):
    """友好取消训练任务。

    不 terminate Celery 进程，只把任务标记为 cancelled。
    core/train.py 中的 cancel_check 回调会在 epoch/batch 边界检测到状态变化，
    设置 trainer.stop=True，让 Ultralytics 自行收尾并保留 best.pt / last.pt。
    强制 revoke 只保留在删除任务的兜底路径中，避免中断权重写盘。
    """
    task = db.query(TrainTask).filter(TrainTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    if task.status in ("completed", "failed", "cancelled"):
        raise HTTPException(status_code=400, detail=f"任务已处于终态: {task.status}")

    task.status = "cancelled"
    # 不立即写 finished_at：训练线程会检测 cancelled 并在收尾后写入真实结束时间。
    # 这样前端计时不会在 trainer 仍在保存 best/last 时提前停止。
    task.finished_at = None
    db.commit()
    return {"ok": True, "message": "已请求友好取消，训练将在最近检查点停止"}


@router.delete("/train/tasks/{task_id}", status_code=204)
def delete_train_task(task_id: int, db: Session = Depends(get_db)):
    """删除训练任务（DB + runs/task_<id>/ + 关联 ExportedModel / InferenceResult）。

    ExportedModel.task_id 和 InferenceResult.task_id 没有声明外键（历史遗留），
    所以 ORM cascade 抓不到——手动清，否则会留孤儿行 + 磁盘上的 ONNX/推断图。
    """
    from ..models.exported_model import ExportedModel
    from ..models.inference_result import InferenceResult

    task = db.query(TrainTask).filter(TrainTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    # 所有非终态都不允许直接删除，必须先取消（取消会真正停掉 Celery 训练循环）
    active_states = ("pending", "preparing", "training", "exporting")
    if task.status in active_states:
        raise HTTPException(status_code=400, detail=f"任务处于活跃状态 ({task.status})，请先取消再删除")

    # 即使是 cancelled / failed，也兜底再 revoke 一次，防止 Celery Worker 残留运行
    if task.celery_task_id:
        try:
            from ..tasks import celery_app
            celery_app.control.revoke(task.celery_task_id, terminate=True)
        except Exception:
            pass

    # 抓出磁盘路径再删 DB（output_dir 可能为空，回退到 runs/task_<id>）
    run_dir: Path | None = None
    if task.output_dir:
        run_dir = Path(task.output_dir)
    else:
        run_dir = Path(settings.STORAGE_ROOT).resolve() / settings.RUNS_DIR / f"task_{task_id}"

    export_paths: list[str] = [
        e.export_path for e in db.query(ExportedModel)
            .filter(ExportedModel.task_id == task_id, ExportedModel.export_path.isnot(None))
            .all()
    ]
    inference_paths: list[str] = []
    for r in db.query(InferenceResult).filter(InferenceResult.task_id == task_id).all():
        for p in (r.original_path, r.overlay_path, r.overlay_morph_path, r.mask_path):
            if p:
                inference_paths.append(p)

    db.query(ExportedModel).filter(ExportedModel.task_id == task_id).delete(synchronize_session=False)
    db.query(InferenceResult).filter(InferenceResult.task_id == task_id).delete(synchronize_session=False)
    db.delete(task)
    db.commit()

    storage_root = Path(settings.STORAGE_ROOT).resolve()
    runs_root = (storage_root / settings.RUNS_DIR).resolve()
    try:
        if run_dir and run_dir.exists() and run_dir.resolve().is_relative_to(runs_root):
            shutil.rmtree(str(run_dir), ignore_errors=True)
    except Exception:
        log.exception("delete_train_task: failed to rm run_dir %s", run_dir)
    for ep_str in export_paths:
        try:
            ep = Path(ep_str).resolve()
            if ep.exists() and ep.is_relative_to(storage_root):
                if ep.is_file():
                    ep.unlink(missing_ok=True)
                elif ep.is_dir():
                    shutil.rmtree(str(ep), ignore_errors=True)
        except Exception:
            log.exception("delete_train_task: failed to rm export %s", ep_str)
    for url in inference_paths:
        try:
            rel = url.replace("/static/storage/", "", 1).lstrip("/\\")
            if not rel:
                continue
            target = (storage_root / rel).resolve()
            if target.exists() and target.is_relative_to(storage_root):
                target.unlink(missing_ok=True)
        except Exception:
            log.exception("delete_train_task: failed to rm inference file %s", url)


@router.get("/projects/{project_id}/train/completed-tasks")
def list_completed_tasks(project_id: int, db: Session = Depends(get_db)):
    """列出已完成的训练任务（供继承训练选择）"""
    from ..models.defect_class import DefectClass
    tasks = (
        db.query(TrainTask)
        .filter(TrainTask.project_id == project_id, TrainTask.status == "completed")
        .order_by(TrainTask.finished_at.desc())
        .all()
    )
    # 当前项目类别数
    current_nc = db.query(DefectClass).filter(DefectClass.project_id == project_id).count()

    result = []
    for t in tasks:
        prev_nc = len(t.config.get("class_names", [])) if t.config and "class_names" in t.config else None
        nc_match = (prev_nc == current_nc) if prev_nc is not None else None
        result.append({
            "task_id": t.id,
            "task_name": t.task_name,
            "best_map50": t.best_map50,
            "has_best": bool(t.best_model_path),
            "has_last": bool(t.last_model_path),
            "prev_nc": prev_nc,
            "current_nc": current_nc,
            "nc_match": nc_match,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        })
    return result
