# -*- coding: utf-8 -*-
"""
图像管理 API
"""

import hashlib
import shutil
import uuid
from pathlib import Path
from typing import Annotated, Literal

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import FileResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..config import settings
from ..models.project import Project
from ..models.image import Image
from ..models.annotation import Annotation
from ..models.defect_class import DefectClass
from ..schemas.image import ImageOut, ImageListOut, ImageStatusUpdate, ImageUploadOut, FolderLabelOut

router = APIRouter(prefix="/api", tags=["图像管理"])

# 支持的图像格式
ALLOWED_EXTS = {".bmp", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def _normalize_upload_rel_path(filename: str | None) -> str:
    if not filename:
        return ""
    parts = [p.strip() for p in filename.replace("\\", "/").split("/") if p.strip() and p not in (".", "..")]
    return "/".join(parts)


def _display_name_from_rel_path(rel_path: str) -> str:
    name = Path(rel_path).name
    return name[:300] if name else f"{uuid.uuid4().hex}.img"


def _next_unique_display_name(original: str, used_lower: set[str]) -> tuple[str, bool]:
    candidate = original
    stem = Path(original).stem or "image"
    suffix = Path(original).suffix
    n = 2
    renamed = False
    while candidate.lower() in used_lower:
        candidate = f"{stem}_dup{n}{suffix}"
        n += 1
        renamed = True
    used_lower.add(candidate.lower())
    return candidate, renamed


def _class_id_from_folder(rel_path: str, class_name_to_id: dict[str, int]) -> tuple[int | None, str | None]:
    parts = [p.strip() for p in rel_path.replace("\\", "/").split("/") if p.strip()]
    if len(parts) < 2:
        return None, None
    folders = parts[:-1]
    for folder in reversed(folders):
        cid = class_name_to_id.get(folder.casefold())
        if cid is not None:
            return cid, folder
    return None, folders[-1] if folders else None


def _image_out(img: Image, annotation_count: int = 0, annotation_class_ids: list[int] | None = None) -> ImageOut:
    return ImageOut(
        id=img.id,
        project_id=img.project_id,
        filename=img.filename,
        source_relative_path=img.source_relative_path,
        width=img.width,
        height=img.height,
        file_size=img.file_size,
        status=img.status,
        annotator=img.annotator,
        reviewer=img.reviewer,
        created_at=img.created_at,
        annotation_count=annotation_count,
        annotation_class_ids=annotation_class_ids,
        class_id=img.class_id,
    )


def _make_thumbnail(src_path: Path, thumb_path: Path, max_size: int = 256):
    """生成缩略图"""
    img = cv2.imread(str(src_path), cv2.IMREAD_UNCHANGED)
    if img is None:
        return
    h, w = img.shape[:2]
    scale = min(max_size / w, max_size / h, 1.0)
    if scale < 1.0:
        new_w, new_h = int(w * scale), int(h * scale)
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(thumb_path), img)


@router.post("/projects/{project_id}/images/upload", response_model=ImageUploadOut)
async def upload_images(
    project_id: int,
    files: list[UploadFile] = File(...),
    auto_label_by_folder: bool = Form(default=False),
    db: Session = Depends(get_db),
):
    """批量上传图像"""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    uploaded = []
    renamed: list[dict] = []
    unknown_folders: set[str] = set()
    matched_classes: dict[str, int] = {}
    auto_labeled = 0
    project_dir = settings.upload_path / str(project_id)
    thumb_dir = project_dir / "thumbs"
    project_dir.mkdir(parents=True, exist_ok=True)
    thumb_dir.mkdir(parents=True, exist_ok=True)

    max_size = settings.MAX_UPLOAD_SIZE
    class_name_to_id: dict[str, int] = {}
    class_id_to_name: dict[int, str] = {}
    if project.task_type == "cls":
        classes = db.query(DefectClass).filter(DefectClass.project_id == project_id).all()
        class_name_to_id = {c.name.strip().casefold(): c.id for c in classes}
        class_id_to_name = {c.id: c.name for c in classes}
    used_names = {
        name.lower()
        for (name,) in db.query(Image.filename).filter(Image.project_id == project_id).all()
        if name
    }

    for file in files:
        # 检查格式
        source_rel_path = _normalize_upload_rel_path(file.filename)
        if not source_rel_path:
            continue
        display_original = _display_name_from_rel_path(source_rel_path)
        ext = Path(display_original).suffix.lower()
        if ext not in ALLOWED_EXTS:
            continue

        # 上传前如果框架已提供 size，先快速拒绝过大文件，避免无谓读盘
        if file.size is not None and file.size > max_size:
            print(f"[upload] skipped {file.filename}: size {file.size} > MAX_UPLOAD_SIZE {max_size}")
            continue

        # 生成唯一文件名，避免重名冲突
        unique_name = f"{uuid.uuid4().hex}{ext}"
        save_path = project_dir / unique_name
        thumb_path = thumb_dir / f"{unique_name}.jpg"

        # 保存文件（流式读取以便提前发现超限，防止 OOM）
        content_chunks: list[bytes] = []
        total = 0
        oversized = False
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_size:
                oversized = True
                break
            content_chunks.append(chunk)
        if oversized:
            print(f"[upload] skipped {file.filename}: exceeded MAX_UPLOAD_SIZE {max_size} mid-stream")
            continue
        content = b"".join(content_chunks)
        save_path.write_bytes(content)
        content_hash = hashlib.sha256(content).hexdigest()

        # 读取图像尺寸
        img_array = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_UNCHANGED)
        if img_array is None:
            save_path.unlink(missing_ok=True)
            continue
        h, w = img_array.shape[:2]

        # 生成缩略图
        _make_thumbnail(save_path, thumb_path, settings.THUMB_SIZE)

        display_name, did_rename = _next_unique_display_name(display_original, used_names)
        if did_rename:
            renamed.append({"original": display_original, "new": display_name})

        class_id = None
        status = "unlabeled"
        if auto_label_by_folder and project.task_type == "cls":
            class_id, folder_name = _class_id_from_folder(source_rel_path, class_name_to_id)
            if class_id is not None:
                status = "labeled"
                auto_labeled += 1
                class_name = class_id_to_name.get(class_id, str(class_id))
                matched_classes[class_name] = matched_classes.get(class_name, 0) + 1
            elif folder_name:
                unknown_folders.add(folder_name)

        # 写数据库
        rel_path = f"{project_id}/{unique_name}"
        rel_thumb = f"{project_id}/thumbs/{unique_name}.jpg"
        image = Image(
            project_id=project_id,
            filename=display_name,
            source_relative_path=source_rel_path if "/" in source_rel_path else None,
            file_path=rel_path,
            thumb_path=rel_thumb,
            width=w,
            height=h,
            file_size=len(content),
            content_hash=content_hash,
            class_id=class_id,
            status=status,
        )
        db.add(image)
        db.flush()
        uploaded.append(image)

    db.commit()

    return ImageUploadOut(
        items=[_image_out(img, 0) for img in uploaded],
        uploaded=len(uploaded),
        auto_labeled=auto_labeled,
        renamed=renamed,
        unknown_folders=sorted(unknown_folders),
        matched_classes=matched_classes,
    )


@router.get("/projects/{project_id}/images", response_model=ImageListOut)
def list_images(
    project_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=1000),
    status: str = Query(default=None, description="按标注状态过滤"),
    class_id: int | None = Query(default=None, description="按图像分类 id 过滤（cls 项目专用）"),
    class_ids: str | None = Query(default=None, description="按多个图像分类 id 过滤，逗号分隔（cls 项目专用）"),
    db: Session = Depends(get_db),
    classification_filter: Annotated[
        Literal["ok", "labeled", "unlabeled"] | None,
        Query(description="分类标注列表筛选：OK、有标注或未标注"),
    ] = None,
    include_annotation_classes: Annotated[bool, Query(description="返回每张图实际包含的实例标注类别")] = False,
):
    """获取图像列表（分页）"""
    query = db.query(Image).filter(Image.project_id == project_id)
    if status:
        query = query.filter(Image.status == status)
    if classification_filter:
        ok_classes = select(DefectClass.id).where(
            DefectClass.project_id == project_id,
            func.lower(func.trim(DefectClass.name)).in_(("ok", "正常")),
        )
        has_class = Image.class_id.is_not(None)
        is_ok = or_(Image.status == "reviewed", and_(has_class, Image.class_id.in_(ok_classes)))
        if classification_filter == "ok":
            query = query.filter(is_ok)
        elif classification_filter == "labeled":
            query = query.filter(~is_ok, has_class)
        else:
            query = query.filter(~is_ok, ~has_class)
    parsed_class_ids: list[int] = []
    if class_ids:
        for raw in class_ids.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                parsed_class_ids.append(int(raw))
            except ValueError:
                raise HTTPException(status_code=400, detail=f"无效 class_ids: {class_ids}")
    elif class_id is not None:
        parsed_class_ids.append(class_id)
    if parsed_class_ids:
        query = query.filter(Image.class_id.in_(parsed_class_ids))

    total = query.count()
    images = (
        query
        .order_by(Image.created_at.desc(), Image.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    # 批量查询标注数
    image_ids = [img.id for img in images]
    ann_classes: dict[int, list[int]] = {}
    if image_ids and include_annotation_classes:
        ann_counts = {}
        groups = (db.query(Annotation.image_id, Annotation.class_id, func.count(Annotation.id))
                  .filter(Annotation.image_id.in_(image_ids))
                  .group_by(Annotation.image_id, Annotation.class_id).all())
        for image_id, annotation_class_id, count in groups:
            ann_counts[image_id] = ann_counts.get(image_id, 0) + count
            ann_classes.setdefault(image_id, []).append(annotation_class_id)
    elif image_ids:
        ann_counts = dict(
            db.query(Annotation.image_id, func.count(Annotation.id))
            .filter(Annotation.image_id.in_(image_ids))
            .group_by(Annotation.image_id)
            .all()
        )
    else:
        ann_counts = {}

    items = [_image_out(img, ann_counts.get(img.id, 0),
                        sorted(ann_classes.get(img.id, [])) if include_annotation_classes else None)
             for img in images]

    return ImageListOut(total=total, page=page, page_size=page_size, items=items)


@router.get("/images/{image_id}/file")
def get_image_file(
    image_id: int,
    thumb: bool = Query(default=False, description="是否返回缩略图"),
    db: Session = Depends(get_db),
):
    """获取图像文件（原图或缩略图）。

    file_path 来自 DB（正常流程下由我们自己写入），但加 resolve + is_relative_to
    防御万一 DB 被改后通过本端点读取 STORAGE_ROOT 之外的任意文件。本接口默认
    不走 AuthMiddleware（见 main.py 白名单），所以匿名可访问，更需要这层校验。
    """
    image = db.query(Image).filter(Image.id == image_id).first()
    if not image:
        raise HTTPException(status_code=404, detail="图像不存在")

    upload_root = settings.upload_path.resolve()
    if thumb and image.thumb_path:
        file_path = (settings.upload_path / image.thumb_path).resolve()
    else:
        file_path = (settings.upload_path / image.file_path).resolve()

    try:
        file_path.relative_to(upload_root)
    except ValueError:
        raise HTTPException(status_code=400, detail="非法路径")

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")

    return FileResponse(str(file_path))


@router.put("/images/{image_id}/status")
def update_image_status(
    image_id: int,
    body: ImageStatusUpdate,
    db: Session = Depends(get_db),
):
    """更新图像标注状态"""
    image = db.query(Image).filter(Image.id == image_id).with_for_update().first()
    if not image:
        raise HTTPException(status_code=404, detail="图像不存在")

    valid_statuses = {"unlabeled", "labeling", "labeled", "reviewed"}
    if body.status not in valid_statuses:
        raise HTTPException(status_code=400, detail=f"无效状态: {body.status}")

    image.status = body.status
    if body.status == "reviewed":
        db.query(Annotation).filter(Annotation.image_id == image_id).delete()
    if body.annotator is not None:
        image.annotator = body.annotator
    if body.reviewer is not None:
        image.reviewer = body.reviewer

    db.commit()
    return {"ok": True}


@router.post("/projects/{project_id}/images/label-by-folder", response_model=FolderLabelOut)
def label_images_by_folder(
    project_id: int,
    body: dict | None = None,
    db: Session = Depends(get_db),
):
    """按上传时的相对文件夹名给 cls 项目图片打标签。默认只处理未标注图片。"""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.task_type != "cls":
        raise HTTPException(status_code=400, detail=f"仅分类项目支持按文件夹名标注，当前 task_type={project.task_type}")

    only_unlabeled = True if body is None else bool(body.get("only_unlabeled", True))
    classes = db.query(DefectClass).filter(DefectClass.project_id == project_id).all()
    class_name_to_id = {c.name.strip().casefold(): c.id for c in classes}
    class_id_to_name = {c.id: c.name for c in classes}

    q = db.query(Image).filter(Image.project_id == project_id, Image.source_relative_path.isnot(None))
    if only_unlabeled:
        q = q.filter(Image.class_id.is_(None))
    images = q.all()

    updated = 0
    skipped = 0
    unknown_folders: set[str] = set()
    matched_classes: dict[str, int] = {}
    for img in images:
        class_id, folder_name = _class_id_from_folder(img.source_relative_path or "", class_name_to_id)
        if class_id is None:
            skipped += 1
            if folder_name:
                unknown_folders.add(folder_name)
            continue
        img.class_id = class_id
        if img.status != "reviewed":
            img.status = "labeled"
        updated += 1
        class_name = class_id_to_name.get(class_id, str(class_id))
        matched_classes[class_name] = matched_classes.get(class_name, 0) + 1

    db.commit()
    return FolderLabelOut(
        updated=updated,
        skipped=skipped,
        unknown_folders=sorted(unknown_folders),
        matched_classes=matched_classes,
    )


@router.put("/projects/{project_id}/images/batch-class")
def batch_set_class(
    project_id: int,
    body: dict,  # {"image_ids": [int], "class_id": int|null, "annotator": str|null}
    db: Session = Depends(get_db),
):
    """
    批量给图片打分类标签（cls 项目专用）。
    image_ids: 要打标的图片 id 列表
    class_id: 类别 id（null 表示清空标签 → unlabeled）
    """
    from ..models.project import Project
    from ..models.defect_class import DefectClass

    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.task_type != "cls":
        raise HTTPException(status_code=400, detail=f"仅分类项目支持批量打标，当前 task_type={project.task_type}")

    image_ids = body.get("image_ids") or []
    class_id = body.get("class_id")
    annotator = body.get("annotator")

    if not isinstance(image_ids, list) or not image_ids:
        raise HTTPException(status_code=400, detail="image_ids 不能为空")

    # 校验 class_id 属于项目
    if class_id is not None:
        ok = (
            db.query(DefectClass.id)
            .filter(DefectClass.id == class_id, DefectClass.project_id == project_id)
            .first()
        )
        if not ok:
            raise HTTPException(status_code=400, detail=f"class_id {class_id} 不属于项目 {project_id}")

    # 批量更新
    images = (
        db.query(Image)
        .filter(Image.project_id == project_id, Image.id.in_(image_ids))
        .all()
    )
    updated = 0
    for img in images:
        img.class_id = class_id
        # 状态：有 class_id → labeled，否则 → unlabeled
        if img.status != "reviewed":  # OK 标记不覆盖
            img.status = "labeled" if class_id is not None else "unlabeled"
        if annotator:
            img.annotator = annotator
        updated += 1
    db.commit()
    return {"ok": True, "updated": updated}


@router.get("/projects/{project_id}/images/class-stats")
def get_class_stats(project_id: int, db: Session = Depends(get_db)):
    """
    返回项目每个类别下的图片计数 + 未分类的数量（cls 项目右侧统计面板用）。
    返回:
        {"by_class": {class_id: count, ...}, "unlabeled": int, "total": int}
    """
    from sqlalchemy import func
    rows = (
        db.query(Image.class_id, func.count(Image.id))
        .filter(Image.project_id == project_id)
        .group_by(Image.class_id)
        .all()
    )
    by_class: dict[int, int] = {}
    unlabeled = 0
    total = 0
    for cid, cnt in rows:
        total += cnt
        if cid is None:
            unlabeled += cnt
        else:
            by_class[int(cid)] = int(cnt)
    return {"by_class": by_class, "unlabeled": unlabeled, "total": total}


def _safe_unlink_under(upload_root: Path, rel: str | None) -> None:
    """删除 upload_root 下的相对路径文件；越界路径直接忽略。

    rel 来自 DB。写操作（unlink）比读取更敏感——一旦 DB 行
    被改成 '../../../something'，没有边界校验就会删掉 STORAGE_ROOT 之外的文件。
    """
    if not rel:
        return
    try:
        target = (settings.upload_path / rel).resolve()
        target.relative_to(upload_root)
    except (ValueError, OSError):
        return
    target.unlink(missing_ok=True)


@router.delete("/images/{image_id}", status_code=204)
def delete_image(image_id: int, db: Session = Depends(get_db)):
    """删除图像及其标注 + 磁盘文件。"""
    image = db.query(Image).filter(Image.id == image_id).first()
    if not image:
        raise HTTPException(status_code=404, detail="图像不存在")

    upload_root = settings.upload_path.resolve()
    _safe_unlink_under(upload_root, image.file_path)
    _safe_unlink_under(upload_root, image.thumb_path)

    db.delete(image)
    db.commit()


@router.post("/images/batch-delete")
def batch_delete_images(
    body: dict,  # {"image_ids": [int]}
    db: Session = Depends(get_db),
):
    """批量删除图像及其标注 + 磁盘文件（一个事务内完成）。"""
    image_ids = body.get("image_ids") or []
    if not isinstance(image_ids, list) or not image_ids:
        raise HTTPException(status_code=400, detail="image_ids 不能为空")
    if not all(isinstance(i, int) and not isinstance(i, bool) for i in image_ids):
        raise HTTPException(status_code=400, detail="image_ids 必须是整数列表")

    upload_root = settings.upload_path.resolve()
    images = db.query(Image).filter(Image.id.in_(image_ids)).all()
    for image in images:
        _safe_unlink_under(upload_root, image.file_path)
        _safe_unlink_under(upload_root, image.thumb_path)
        db.delete(image)
    db.commit()
    return {"ok": True, "deleted": len(images)}
