# -*- coding: utf-8 -*-
"""
数据集构建服务 (dataset_service.py)
====================================
核心桥接模块：从 MySQL 读取 Web 标注数据，生成 YOLO 格式的训练数据集，
然后调用现有 core/ 模块执行完整的训练流水线。

这是 Web 标注系统和现有训练代码之间最关键的连接层。

数据流：
    MySQL annotations 表
        → 按 image 分组
        → polygon JSON → YOLO polygon TXT
        → 生成 images/ + labels/ 目录
        → 调用 core/preprocess → core/sliding_window → core/dataset_split
        → 输出可直接用于 core/train 的完整数据集
"""

import os
import sys
import shutil
from pathlib import Path
from typing import Optional


def _link_or_copy(src, dst):
    """优先用硬链接（同盘 NTFS 0 字节，多 task 共享 inode），失败 fallback 到复制。
    安全前提：原始图永远只读不改（项目里 storage/uploads 就是这样）。
    删除某个引用不会影响其他引用，引用计数到 0 才真正释放磁盘块。"""
    src, dst = str(src), str(dst)
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)  # 不用 copy2，避免下面 replace_all 误改

# 确保项目根目录在 sys.path 中，以便导入 core/ 模块
_project_root = str(Path(__file__).parent.parent.parent)
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

from sqlalchemy.orm import Session

from ..config import settings
from ..models.project import Project
from ..models.image import Image
from ..models.annotation import Annotation
from ..models.defect_class import DefectClass


def _merge_close_polygons_by_class(annotations, class_map, img_w, img_h,
                                   cluster_thresh=80, closing_kernel=100, preserve_instances=()):
    """把同类相邻 polygon 合并成一个 instance。

    场景：大缺陷被分多次涂抹生成 N 个独立 annotation（YOLO 实例分割视角
    下是 N 个独立 instance），训练后模型学到分段形态，推理输出 N 个小框
    拼不回整体（如硅片 V 型大缺口边缘被多次涂抹拆成 4-8 段）。

    算法（两步）：
      1. 同类内按 bbox 边距聚类：距离 < cluster_thresh px 的 polygon 归
         同一簇（union-find），覆盖"同一缺陷分多段"场景。
      2. 单簇 polygon 转 mask → morph closing(closing_kernel) → contours
         → 拟合回 polygon，相邻段连成一片。

    参数（基于项目 8 实测段间距分布 median=58 P75=219 max=635 px 选定）：
      - cluster_thresh=80: 段间距 < 80 px 视为同一缺陷的多段。超过则视为
        独立缺陷，保留不合。
      - closing_kernel: 簇内段间隙用该尺寸的闭运算核桥接。

    Returns: [(cls_index, [(x_norm, y_norm), ...]), ...]
    """
    import numpy as np
    import cv2
    from collections import defaultdict

    # 按类分组 + 坐标归一化
    groups = defaultdict(list)
    for ann in annotations:
        cls_index = class_map.get(ann.class_id)
        if cls_index is None or not ann.polygon or len(ann.polygon) < 3:
            continue
        pts = []
        for p in ann.polygon:
            if isinstance(p, dict):
                px, py = p['x'], p['y']
            else:
                px, py = p[0], p[1]
            if px > 1 or py > 1:
                px = px / img_w
                py = py / img_h
            pts.append((px, py))
        groups[cls_index].append(pts)

    def _bbox_dist(b1, b2):
        """两个 bbox 之间最近边的距离，重叠则 0。"""
        dx = max(0.0, max(b1[0], b2[0]) - min(b1[2], b2[2]))
        dy = max(0.0, max(b1[1], b2[1]) - min(b1[3], b2[3]))
        return (dx * dx + dy * dy) ** 0.5

    out = []
    for cls_index, polys in groups.items():
        if len(polys) == 1 or cls_index in preserve_instances:
            out.extend((cls_index, poly) for poly in polys)
            continue

        # 计算每个 polygon 的 bbox（像素坐标）
        bboxes = []
        for poly in polys:
            xs = [p[0] * img_w for p in poly]
            ys = [p[1] * img_h for p in poly]
            bboxes.append((min(xs), min(ys), max(xs), max(ys)))

        # 层次聚类（union-find）：距离 < cluster_thresh 的归一簇
        n = len(polys)
        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(n):
            for j in range(i + 1, n):
                if _bbox_dist(bboxes[i], bboxes[j]) < cluster_thresh:
                    px_, py_ = find(i), find(j)
                    if px_ != py_:
                        parent[px_] = py_

        clusters = defaultdict(list)
        for i in range(n):
            clusters[find(i)].append(i)

        # 每个簇独立处理：单 polygon 直接保留，多 polygon 走 closing
        for cluster_idxs in clusters.values():
            if len(cluster_idxs) == 1:
                out.append((cls_index, polys[cluster_idxs[0]]))
                continue
            mask = np.zeros((img_h, img_w), dtype=np.uint8)
            for idx in cluster_idxs:
                pixel_pts = np.array(
                    [[int(px * img_w), int(py * img_h)] for px, py in polys[idx]],
                    dtype=np.int32,
                )
                cv2.fillPoly(mask, [pixel_pts], 255)
            k = cv2.getStructuringElement(cv2.MORPH_RECT, (closing_kernel, closing_kernel))
            closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)
            contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in contours:
                if cv2.contourArea(c) < 9:
                    continue
                eps = max(1.0, 0.003 * cv2.arcLength(c, True))
                approx = cv2.approxPolyDP(c, eps, True)
                if len(approx) < 3:
                    continue
                normed = [(float(p[0][0]) / img_w, float(p[0][1]) / img_h) for p in approx]
                out.append((cls_index, normed))
    return out


def _yolo_class_order(project_id: int, db: Session) -> tuple[dict[int, int], list[str]]:
    """数据库编号只决定类别顺序；YOLO 下标从零连续排列。"""
    classes = db.query(DefectClass).filter(DefectClass.project_id == project_id).all()
    ordered = sorted(classes, key=lambda dc: (dc.class_index, dc.id))
    return {dc.id: i for i, dc in enumerate(ordered)}, [dc.name for dc in ordered]


def build_dataset_from_db(
    project_id: int,
    output_dir: str,
    db: Session,
    only_reviewed: bool = False,
) -> dict:
    """
    从 MySQL 读取标注数据，生成原始图像 + YOLO 标注文件。

    这一步产出的目录结构：
        output_dir/
        ├── images/       # 原始图像（复制）
        │   ├── 0001.png
        │   └── 0002.png
        └── masks_yolo/   # YOLO polygon 标注
            ├── 0001.txt
            └── 0002.txt

    后续交给 core/preprocess → core/sliding_window → core/dataset_split 处理。

    Args:
        project_id: 项目ID
        output_dir: 输出目录
        db: 数据库 Session
        only_reviewed: 是否仅使用已审核的图像

    Returns:
        统计信息字典
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    class_map, class_names = _yolo_class_order(project_id, db)
    # 漏液细线是独立实例，即使相距很近也应保留原轮廓。
    preserve_instances = {index for index, name in enumerate(class_names)
                          if name.strip().casefold() in {"漏液", "leakage"}}

    # 查询图像（只取已标注/已审核的 + 无标注的背景图）
    status_filter = ["labeled", "reviewed"] if not only_reviewed else ["reviewed"]
    # 有标注的图像 + OK图像
    labeled_images = (
        db.query(Image)
        .filter(Image.project_id == project_id, Image.status.in_(status_filter))
        .all()
    )
    # 无标注的图像不参与训练（避免引入未确认的脏数据）
    bg_images = []
    all_images = labeled_images + bg_images

    if not all_images:
        raise ValueError("没有可用的图像数据")

    # 创建输出目录
    out_dir = Path(output_dir)
    img_out = out_dir / "images"
    lbl_out = out_dir / "labels"
    img_out.mkdir(parents=True, exist_ok=True)
    lbl_out.mkdir(parents=True, exist_ok=True)

    stats = {
        "total_images": len(all_images),
        "labeled_images": 0,
        "background_images": 0,
        "ok_images": 0,
        "total_annotations": 0,
        "class_names": class_names,
        "class_distribution": {},
        "ok_stems": [],  # OK图像的文件名stem，用于强制加入训练集
    }

    for image in all_images:
        # 复制图像文件（兼容绝对路径和相对路径）
        fp = Path(image.file_path)
        if fp.is_absolute() and fp.exists():
            src_path = fp
        else:
            src_path = settings.upload_path / image.file_path
        if not src_path.exists():
            continue

        # 用 image.id 作为文件名，避免重名
        stem = f"{image.id:06d}"
        dst_img = img_out / f"{stem}.png"
        _link_or_copy(str(src_path), str(dst_img))

        # 查询该图像的所有标注
        annotations = (
            db.query(Annotation)
            .filter(Annotation.image_id == image.id)
            .all()
        )

        # 生成 YOLO polygon 标注文件
        # 大缺陷常被用户分段涂抹（如硅片 V 型大缺口被拆成 N 个 polygon），
        # 实例分割训练时模型会学到"分段"特征，推理时输出 N 个小框拼不回整体。
        # 这里把同类相邻 polygon 合并成一个 instance：rasterize → morphological
        # closing（kernel=20px 容差）→ findContours 重新拟合。
        # kernel=20 在 4K 图上 ≈ 0.5mm，能合并标注断段又不至于误合两个独立缺陷。
        img_w = image.width or 1
        img_h = image.height or 1
        merged = _merge_close_polygons_by_class(
            annotations, class_map, img_w, img_h,
            cluster_thresh=80, closing_kernel=100,
            preserve_instances=preserve_instances,
        )
        lines = []
        for cls_index, poly in merged:
            parts = [f"{px:.6f} {py:.6f}" for px, py in poly]
            coords = " ".join(parts)
            lines.append(f"{cls_index} {coords}")
            stats["class_distribution"][cls_index] = \
                stats["class_distribution"].get(cls_index, 0) + 1
            stats["total_annotations"] += 1

        # 写标注文件（空标注也写空文件，标识为背景图）
        lbl_path = lbl_out / f"{stem}.txt"
        lbl_path.write_text("\n".join(lines) + ("\n" if lines else ""))

        if lines:
            stats["labeled_images"] += 1
        elif image.status == "reviewed":
            # 显式标记为OK的图像（负样本），需要全部参与训练
            stats["ok_images"] += 1
            stats["ok_stems"].append(stem)
        else:
            stats["background_images"] += 1

    return stats


def build_detection_dataset_from_db(
    project_id: int,
    output_dir: str,
    db: Session,
    only_reviewed: bool = False,
) -> dict:
    """
    目标检测数据集构建：将 polygon (4点矩形) → YOLO det txt (class cx cy w h)

    输出结构：
        output_dir/
        ├── images/   # 原始图像（复制）
        └── labels/   # YOLO det txt（每行: class_id cx cy w h，归一化）

    Args:
        project_id: 项目ID
        output_dir: 输出目录
        db: 数据库 Session
        only_reviewed: 是否仅使用已审核的图像

    Returns:
        统计信息字典
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    class_map, class_names = _yolo_class_order(project_id, db)

    # 查询图像
    status_filter = ["labeled", "reviewed"] if not only_reviewed else ["reviewed"]
    images_q = (
        db.query(Image)
        .filter(Image.project_id == project_id, Image.status.in_(status_filter))
        .all()
    )

    if not images_q:
        raise ValueError("没有可用的已标注图像")

    out_dir = Path(output_dir)
    img_out = out_dir / "images"
    lbl_out = out_dir / "labels"
    img_out.mkdir(parents=True, exist_ok=True)
    lbl_out.mkdir(parents=True, exist_ok=True)

    stats = {
        "total_images": len(images_q),
        "labeled_images": 0,
        "background_images": 0,
        "total_annotations": 0,
        "class_names": class_names,
        "class_mapping": {str(index): class_id for class_id, index in class_map.items()},
        "class_distribution": {},
    }

    for image in images_q:
        # 源图路径
        fp = Path(image.file_path)
        if fp.is_absolute() and fp.exists():
            src_path = fp
        else:
            src_path = settings.upload_path / image.file_path
        if not src_path.exists():
            continue

        # 用 image.id 作为 stem 保证唯一
        stem = f"{image.id:06d}"
        # 保留原始扩展名（YOLO 支持 .bmp/.png/.jpg）
        ext = src_path.suffix.lower()
        if ext not in {'.bmp', '.png', '.jpg', '.jpeg', '.tif', '.tiff'}:
            ext = '.png'
        dst_img = img_out / f"{stem}{ext}"
        _link_or_copy(str(src_path), str(dst_img))

        # 读取标注
        annotations = (
            db.query(Annotation)
            .filter(Annotation.image_id == image.id)
            .all()
        )

        img_w = image.width or 1
        img_h = image.height or 1

        lines = []
        for ann in annotations:
            cls_index = class_map.get(ann.class_id)
            if cls_index is None:
                continue

            # 优先用 bbox 字段（更准），否则从 polygon 推算
            x1 = y1 = x2 = y2 = None
            if ann.bbox and isinstance(ann.bbox, dict):
                try:
                    x1 = float(ann.bbox.get("x1"))
                    y1 = float(ann.bbox.get("y1"))
                    x2 = float(ann.bbox.get("x2"))
                    y2 = float(ann.bbox.get("y2"))
                except (TypeError, ValueError):
                    x1 = y1 = x2 = y2 = None

            if x1 is None and ann.polygon:
                xs, ys = [], []
                for p in ann.polygon:
                    if isinstance(p, dict):
                        xs.append(float(p['x']))
                        ys.append(float(p['y']))
                    else:
                        xs.append(float(p[0]))
                        ys.append(float(p[1]))
                if xs and ys:
                    x1, y1 = min(xs), min(ys)
                    x2, y2 = max(xs), max(ys)

            if x1 is None:
                continue

            # 自动判断坐标空间：>1 像素，否则归一化
            if max(x1, y1, x2, y2) > 1.0:
                x1 /= img_w
                y1 /= img_h
                x2 /= img_w
                y2 /= img_h

            # clamp [0, 1]
            x1 = max(0.0, min(1.0, x1))
            y1 = max(0.0, min(1.0, y1))
            x2 = max(0.0, min(1.0, x2))
            y2 = max(0.0, min(1.0, y2))

            bw = x2 - x1
            bh = y2 - y1
            if bw <= 0 or bh <= 0:
                continue
            cx = x1 + bw / 2.0
            cy = y1 + bh / 2.0

            lines.append(f"{cls_index} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")

            stats["class_distribution"][cls_index] = \
                stats["class_distribution"].get(cls_index, 0) + 1
            stats["total_annotations"] += 1

        lbl_path = lbl_out / f"{stem}.txt"
        lbl_path.write_text("\n".join(lines) + ("\n" if lines else ""))

        if lines:
            stats["labeled_images"] += 1
        else:
            stats["background_images"] += 1

    return stats


def prepare_detection_dataset(
    project_id: int,
    task_output_dir: str,
    db: Session,
    train_ratio: float = 0.85,
    seed: int = 42,
    progress_callback=None,
    tile_size: int | None = None,
    overlap: float = 0.25,
    bg_keep_ratio: float = 0.25,
) -> dict:
    """
    目标检测数据集准备流程（不滑窗）：
        1. build_detection_dataset_from_db() → 原图 + YOLO det txt
        2. 按 train_ratio 划分 train/val
        3. 复制到 dataset/images/{train,val} + dataset/labels/{train,val}
    """
    import random

    task_dir = Path(task_output_dir)

    # ---- 阶段 1: 从数据库导出 ----
    if progress_callback:
        progress_callback(0, 2, "从数据库导出标注数据...")

    raw_dir = str(task_dir / "raw")
    export_stats = build_detection_dataset_from_db(project_id, raw_dir, db)
    class_names = export_stats["class_names"]
    if tile_size is not None:
        import json
        from .detection_tiles import tile_detection_dataset
        frozen_path = settings.upload_path / str(project_id) / "det_split.json"
        frozen = json.loads(frozen_path.read_text(encoding="utf-8")) if frozen_path.exists() else None
        dataset_dir = task_dir / "dataset"
        tiled = tile_detection_dataset(
            raw_dir, dataset_dir, tile_size=tile_size, overlap=overlap,
            train_ratio=train_ratio, seed=seed, bg_keep_ratio=bg_keep_ratio,
            split_manifest=frozen, progress_callback=progress_callback,
        )
        return {"dataset_dir": str(dataset_dir), "class_names": class_names,
                "export_stats": export_stats, **tiled}


    raw_path = Path(raw_dir)
    img_files = sorted((raw_path / "images").iterdir())
    if not img_files:
        raise ValueError("数据集为空")

    # 只保留有对应 label 的图（label 文件总是会被写出，但要保证图存在）
    valid = []
    for f in img_files:
        if f.is_file():
            valid.append(f)

    # ---- 阶段 2: 划分 train/val ----
    if progress_callback:
        progress_callback(1, 2, "划分训练集 / 验证集...")

    random.seed(seed)
    indices = list(range(len(valid)))
    random.shuffle(indices)
    split_idx = max(1, int(len(indices) * train_ratio))
    train_set = set(indices[:split_idx])

    dataset_dir = task_dir / "dataset"
    for split in ("train", "val"):
        (dataset_dir / "images" / split).mkdir(parents=True, exist_ok=True)
        (dataset_dir / "labels" / split).mkdir(parents=True, exist_ok=True)

    train_count = 0
    val_count = 0
    for i, img_path in enumerate(valid):
        split = "train" if i in train_set else "val"
        if split == "train":
            train_count += 1
        else:
            val_count += 1
        # 复制图
        _link_or_copy(str(img_path), str(dataset_dir / "images" / split / img_path.name))
        # 复制 label（同名 .txt）
        lbl_src = raw_path / "labels" / f"{img_path.stem}.txt"
        if lbl_src.exists():
            _link_or_copy(str(lbl_src), str(dataset_dir / "labels" / split / f"{img_path.stem}.txt"))
        else:
            # 缺标注，写空文件（背景）
            (dataset_dir / "labels" / split / f"{img_path.stem}.txt").touch()

    if progress_callback:
        progress_callback(2, 2, "数据集准备完成")

    return {
        "dataset_dir": str(dataset_dir),
        "class_names": class_names,
        "export_stats": export_stats,
        "split_stats": {"train": train_count, "val": val_count, "total": len(valid)},
    }


def build_obb_dataset_from_db(
    project_id: int,
    output_dir: str,
    db: Session,
    only_reviewed: bool = False,
) -> dict:
    """
    OBB 数据集构建：将 polygon → 最小外接旋转矩形 4 点 → YOLO OBB txt
        每行: class_id x1 y1 x2 y2 x3 y3 x4 y4   （8 个归一化坐标，顺时针/逆时针均可）

    Args:
        project_id: 项目ID
        output_dir: 输出目录（含 images/ 与 labels/）
        db: SQLAlchemy Session
        only_reviewed: 仅使用已审核的图像
    """
    import numpy as np
    import cv2

    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    class_map, class_names = _yolo_class_order(project_id, db)

    status_filter = ["labeled", "reviewed"] if not only_reviewed else ["reviewed"]
    images_q = (
        db.query(Image)
        .filter(Image.project_id == project_id, Image.status.in_(status_filter))
        .all()
    )
    if not images_q:
        raise ValueError("没有可用的已标注图像")

    out_dir = Path(output_dir)
    img_out = out_dir / "images"
    lbl_out = out_dir / "labels"
    img_out.mkdir(parents=True, exist_ok=True)
    lbl_out.mkdir(parents=True, exist_ok=True)

    stats = {
        "total_images": len(images_q),
        "labeled_images": 0,
        "background_images": 0,
        "total_annotations": 0,
        "class_names": class_names,
        "class_mapping": {str(index): class_id for class_id, index in class_map.items()},
        "class_distribution": {},
    }

    for image in images_q:
        fp = Path(image.file_path)
        src_path = fp if (fp.is_absolute() and fp.exists()) else settings.upload_path / image.file_path
        if not src_path.exists():
            continue

        stem = f"{image.id:06d}"
        ext = src_path.suffix.lower()
        if ext not in {'.bmp', '.png', '.jpg', '.jpeg', '.tif', '.tiff'}:
            ext = '.png'
        dst_img = img_out / f"{stem}{ext}"
        _link_or_copy(str(src_path), str(dst_img))

        annotations = (
            db.query(Annotation).filter(Annotation.image_id == image.id).all()
        )
        img_w = image.width or 1
        img_h = image.height or 1

        lines = []
        for ann in annotations:
            cls_index = class_map.get(ann.class_id)
            if cls_index is None or not ann.polygon:
                continue
            # 收集多边形点（图像坐标 or 归一化都接受）
            xs, ys = [], []
            for p in ann.polygon:
                if isinstance(p, dict):
                    xs.append(float(p['x']))
                    ys.append(float(p['y']))
                else:
                    xs.append(float(p[0]))
                    ys.append(float(p[1]))
            if len(xs) < 3:
                continue
            # 归一化坐标转图像坐标（minAreaRect 需要图像坐标）
            if max(xs + ys) <= 1.0:
                px = [x * img_w for x in xs]
                py = [y * img_h for y in ys]
            else:
                px = xs
                py = ys

            pts = np.array(list(zip(px, py)), dtype=np.float32)
            try:
                rect = cv2.minAreaRect(pts)              # ((cx,cy),(w,h),angle)
                box = cv2.boxPoints(rect)                # 4×2 角点（图像坐标）
            except cv2.error:
                continue

            # 归一化 + clamp
            norm = []
            for (x, y) in box:
                nx = max(0.0, min(1.0, float(x) / img_w))
                ny = max(0.0, min(1.0, float(y) / img_h))
                norm.append((nx, ny))

            # 退化检查（4 点中任意两点重合 → 跳过）
            if len({(round(n[0], 5), round(n[1], 5)) for n in norm}) < 4:
                continue

            coords = " ".join(f"{x:.6f} {y:.6f}" for x, y in norm)
            lines.append(f"{cls_index} {coords}")

            stats["class_distribution"][cls_index] = \
                stats["class_distribution"].get(cls_index, 0) + 1
            stats["total_annotations"] += 1

        lbl_path = lbl_out / f"{stem}.txt"
        lbl_path.write_text("\n".join(lines) + ("\n" if lines else ""))

        if lines:
            stats["labeled_images"] += 1
        else:
            stats["background_images"] += 1

    return stats


def prepare_obb_dataset(
    project_id: int,
    task_output_dir: str,
    db: Session,
    train_ratio: float = 0.85,
    seed: int = 42,
    progress_callback=None,
) -> dict:
    """
    OBB 数据集准备（结构与 detection 一致，区别仅在 label 内容）。
    """
    import random

    task_dir = Path(task_output_dir)

    if progress_callback:
        progress_callback(0, 2, "从数据库导出 OBB 标注数据...")

    raw_dir = str(task_dir / "raw")
    export_stats = build_obb_dataset_from_db(project_id, raw_dir, db)
    class_names = export_stats["class_names"]

    raw_path = Path(raw_dir)
    img_files = sorted((raw_path / "images").iterdir())
    if not img_files:
        raise ValueError("数据集为空")
    valid = [f for f in img_files if f.is_file()]

    if progress_callback:
        progress_callback(1, 2, "划分训练集 / 验证集...")

    random.seed(seed)
    indices = list(range(len(valid)))
    random.shuffle(indices)
    split_idx = max(1, int(len(indices) * train_ratio))
    train_set = set(indices[:split_idx])

    dataset_dir = task_dir / "dataset"
    for split in ("train", "val"):
        (dataset_dir / "images" / split).mkdir(parents=True, exist_ok=True)
        (dataset_dir / "labels" / split).mkdir(parents=True, exist_ok=True)

    train_count = val_count = 0
    for i, img_path in enumerate(valid):
        split = "train" if i in train_set else "val"
        if split == "train":
            train_count += 1
        else:
            val_count += 1
        _link_or_copy(str(img_path), str(dataset_dir / "images" / split / img_path.name))
        lbl_src = raw_path / "labels" / f"{img_path.stem}.txt"
        if lbl_src.exists():
            _link_or_copy(str(lbl_src), str(dataset_dir / "labels" / split / f"{img_path.stem}.txt"))
        else:
            (dataset_dir / "labels" / split / f"{img_path.stem}.txt").touch()

    if progress_callback:
        progress_callback(2, 2, "OBB 数据集准备完成")

    return {
        "dataset_dir": str(dataset_dir),
        "class_names": class_names,
        "export_stats": export_stats,
        "split_stats": {"train": train_count, "val": val_count, "total": len(valid)},
    }


_CLS_SEMANTIC_ALIASES = {
    # 二级分类的中英文历史名称。key 是内部语义键，防止显示名或 ImageFolder
    # 的字典序变化后，继承训练时标签错位。
    "crack": "crack",
    "隐裂": "crack",
    "edgechip": "edge_chip",
    "edge chip": "edge_chip",
    "崩边": "edge_chip",
    "notch": "notch",
    "缺口": "notch",
    "ok": "ok",
    "正常": "ok",
}


def _classification_semantic_key(name: str) -> str:
    """将类别名归一为稳定的语义键；未知类别使用规范化原名。"""
    normalized = " ".join(str(name or "").strip().lower().split())
    return _CLS_SEMANTIC_ALIASES.get(normalized, normalized)


def resolve_classification_display_names(classes, model_class_names: Optional[list[str]] = None) -> list:
    """返回与模型输出 index 对齐的项目类别对象列表。

    从头训练以项目 class_index 定义模型输出顺序；继承训练以父模型的输出
    顺序为准，再按类别语义映射回当前项目的中文显示名。
    """
    ordered = sorted(classes, key=lambda dc: dc.class_index)
    if not model_class_names:
        return ordered

    by_semantic = {}
    for defect_class in ordered:
        key = _classification_semantic_key(defect_class.name)
        if not key:
            raise ValueError(f"分类类别存在空名称（C{defect_class.class_index}）")
        if key in by_semantic:
            raise ValueError(
                f"当前项目存在语义重复的分类类别：{by_semantic[key].name} / {defect_class.name}"
            )
        by_semantic[key] = defect_class

    resolved = []
    used_ids = set()
    for model_name in model_class_names:
        defect_class = by_semantic.get(_classification_semantic_key(model_name))
        if defect_class is None:
            raise ValueError(
                f"无法将继承模型类别“{model_name}”映射到当前项目类别；"
                "请确认类别语义一致，或选择从头训练。"
            )
        if defect_class.id in used_ids:
            raise ValueError(f"继承模型类别“{model_name}”映射重复，无法安全继承训练")
        used_ids.add(defect_class.id)
        resolved.append(defect_class)

    if len(resolved) != len(ordered):
        missing = [dc.name for dc in ordered if dc.id not in used_ids]
        raise ValueError(f"继承模型类别数与当前项目不一致，未匹配：{', '.join(missing)}")
    return resolved


def prepare_classification_dataset(
    project_id: int,
    task_output_dir: str,
    db: Session,
    train_ratio: float = 0.8,
    seed: int = 42,
    model_class_names: Optional[list[str]] = None,
    progress_callback=None,
) -> dict:
    """
    分类数据集准备（YOLO 标准结构）：

        dataset/
        ├── train/
        │   ├── ClassA/
        │   │   ├── 1.bmp ...
        │   ├── ClassB/
        ├── val/
        │   ├── ClassA/
        │   ├── ClassB/

    数据来源：images.class_id（图级分类标签）。
    """
    import random

    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    # 类别映射: class_id → class_name
    classes = (
        db.query(DefectClass)
        .filter(DefectClass.project_id == project_id)
        .order_by(DefectClass.class_index)
        .all()
    )
    if not classes:
        raise ValueError("项目无类别定义")
    output_classes = resolve_classification_display_names(classes, model_class_names)
    cls_id_to_output_index = {dc.id: index for index, dc in enumerate(output_classes)}
    class_names = [dc.name for dc in output_classes]
    folder_names = [f"{index:04d}" for index in range(len(output_classes))]

    # 已标注（有 class_id）的图片
    images = (
        db.query(Image)
        .filter(Image.project_id == project_id, Image.class_id.isnot(None))
        .all()
    )
    if not images:
        raise ValueError("没有已打分类标签的图像")

    if progress_callback:
        progress_callback(0, 2, "分类数据集导出...")

    # 按类别分组
    by_class: dict[int, list[Image]] = {}
    for img in images:
        by_class.setdefault(img.class_id, []).append(img)

    task_dir = Path(task_output_dir)
    dataset_dir = task_dir / "dataset"
    for split in ("train", "val"):
        for folder_name in folder_names:
            (dataset_dir / split / folder_name).mkdir(parents=True, exist_ok=True)

    random.seed(seed)
    train_count = 0
    val_count = 0
    per_class_stats = {}

    for cls_id, imgs in by_class.items():
        output_index = cls_id_to_output_index.get(cls_id)
        if output_index is None:
            continue
        cls_name = class_names[output_index]
        random.shuffle(imgs)
        if train_ratio >= 1.0:
            # 闭集复核模式：用户明确选择用同一批已人工确认的小图做训练和
            # 验证，验收值即该固定样本集的一致率。硬链接不会复制原始图片。
            train_imgs = list(imgs)
            val_imgs = list(imgs)
        else:
            split_idx = max(1, int(len(imgs) * train_ratio))
            train_imgs = imgs[:split_idx]
            val_imgs = imgs[split_idx:]
            # 至少 1 张验证集
            if not val_imgs and len(train_imgs) > 1:
                val_imgs = [train_imgs.pop()]
        per_class_stats[cls_name] = {"train": len(train_imgs), "val": len(val_imgs)}

        for split, img_list in (("train", train_imgs), ("val", val_imgs)):
            for img in img_list:
                # 源路径
                fp = Path(img.file_path)
                if not fp.is_absolute():
                    fp = settings.upload_path / img.file_path
                if not fp.exists():
                    continue

                # 目标：dataset/<split>/<class>/<image_id>.<ext>
                ext = fp.suffix.lower() or '.png'
                if ext not in {'.bmp', '.png', '.jpg', '.jpeg', '.tif', '.tiff'}:
                    ext = '.png'
                dst = dataset_dir / split / folder_names[output_index] / f"{img.id:08d}{ext}"
                _link_or_copy(str(fp), str(dst))
                if split == "train":
                    train_count += 1
                else:
                    val_count += 1

    if progress_callback:
        progress_callback(2, 2, "数据集准备完成")

    return {
        "dataset_dir": str(dataset_dir),
        "class_names": class_names,
        "class_folder_names": folder_names,
        "class_mapping": [
            {
                "model_index": index,
                "project_class_index": dc.class_index,
                "project_class_id": dc.id,
                "display_name": dc.name,
            }
            for index, dc in enumerate(output_classes)
        ],
        "split_stats": {
            "train": train_count,
            "val": val_count,
            "per_class": per_class_stats,
        },
    }


def prepare_full_dataset(
    project_id: int,
    task_output_dir: str,
    db: Session,
    target_h: int = 2048,
    target_w: int = 2048,
    crop_size: int = 640,
    overlap: float = 0.2,
    train_ratio: float = 0.8,
    oversample_factor: int = 5,
    bg_keep_ratio: float = 0.1,
    use_morphology: bool = True,
    preserve_aspect: bool = False,
    dilate_kernel: int = 3,
    erode_kernel: int = 3,
    mask_dilate_kernel: int = 0,
    progress_callback=None,
) -> dict:
    """
    完整数据集准备流程：从数据库标注 → 训练就绪的数据集。

    调用顺序：
        1. build_dataset_from_db() → 原始图像 + YOLO 标注
        2. core/preprocess.run_preprocess() → Resize
        3. core/sliding_window.run_sliding_window() → 滑窗切割
        4. core/dataset_split.run_dataset_split() → 训练/验证划分

    Args:
        project_id: 项目ID
        task_output_dir: 任务输出根目录
        db: 数据库 Session
        其余参数: 与现有 core/ 模块参数对齐

    Returns:
        包含 dataset_dir 和 class_names 的字典
    """
    task_dir = Path(task_output_dir)

    # 确保 core/ 可导入
    import sys as _sys
    _root = str(Path(__file__).parent.parent.parent)
    if _root not in _sys.path:
        _sys.path.insert(0, _root)

    # ---- 阶段 1: 从数据库导出 ----
    if progress_callback:
        progress_callback(0, 4, "从数据库导出标注数据...")

    raw_dir = str(task_dir / "raw")
    export_stats = build_dataset_from_db(project_id, raw_dir, db)
    class_names = export_stats["class_names"]

    raw_img_dir = str(Path(raw_dir) / "images")
    raw_lbl_dir = str(Path(raw_dir) / "labels")

    # ---- 阶段 2: 预处理 Resize ----
    if progress_callback:
        progress_callback(1, 4, "预处理 Resize + 形态学处理...")

    from core.preprocess import run_preprocess
    resized_dir = str(task_dir / "resized")
    run_preprocess(
        image_dir=raw_img_dir,
        mask_dir=raw_lbl_dir,
        output_dir=resized_dir,
        target_h=target_h,
        target_w=target_w,
        dilate_kernel=dilate_kernel,
        erode_kernel=erode_kernel,
        use_morphology=use_morphology,
        preserve_aspect=preserve_aspect,
        mask_dilate_kernel=mask_dilate_kernel,
    )

    # 注意：preprocess 是为 mask 格式设计的，但我们的标注是 YOLO TXT 格式。
    # 对于 YOLO polygon 标注（归一化坐标），Resize 不影响标注坐标。
    # 所以我们只 Resize 图像，标注文件直接复制过去。
    resized_img_dir = str(Path(resized_dir) / "images")

    # 将 YOLO 标注文件复制到 resized 目录旁边
    # sliding_window 需要的是 mask 格式，但我们的标注已经是 YOLO 格式
    # 所以这里跳过 sliding_window 的 mask→YOLO 转换，直接构建数据集

    # 即使只产生一个切片，也要使用预处理后的图像，保留 Resize 和形态学通道。
    if progress_callback:
        progress_callback(2, 4, "滑窗切割...")
    cropped_dir = str(task_dir / "cropped")
    _sliding_window_with_yolo_labels(
        image_dir=resized_img_dir,
        label_dir=raw_lbl_dir,
        output_dir=cropped_dir,
        crop_size=crop_size,
        overlap=overlap,
        img_h=target_h,
        img_w=target_w,
    )

    # ---- 阶段 3: 数据集划分 ----
    if progress_callback:
        progress_callback(3, 4, "数据集划分...")

    from core.dataset_split import run_dataset_split
    dataset_dir = str(task_dir / "dataset")
    split_stats = run_dataset_split(
        cropped_dir=cropped_dir,
        output_dir=dataset_dir,
        train_ratio=train_ratio,
        oversample_factor=oversample_factor,
        bg_keep_ratio=bg_keep_ratio,
        force_train_prefixes=export_stats.get("ok_stems", []),
        source_key=lambda stem: stem.rsplit("_", 2)[0],
    )

    # ---- 强制将 OK 图像（负样本）全部加入训练集 ----
    # dataset_split 可能只保留了 bg_keep_ratio 比例的背景图，
    # 但用户显式标记为 OK 的图像必须全部参与训练
    ok_stems = export_stats.get("ok_stems", [])
    if ok_stems:
        ds_path = Path(dataset_dir)
        cropped_path = Path(cropped_dir)
        ok_added = 0
        for stem in ok_stems:
            # OK 图像经过滑窗后可能有多个子图，匹配所有以该 stem 开头的文件
            for img_file in (cropped_path / "images").glob(f"{stem}*.png"):
                dst_img = ds_path / "images" / "train" / img_file.name
                dst_lbl = ds_path / "labels" / "train" / f"{img_file.stem}.txt"
                if not dst_img.exists():
                    _link_or_copy(str(img_file), str(dst_img))
                    # 空标注文件（负样本）
                    lbl_src = cropped_path / "labels" / f"{img_file.stem}.txt"
                    if lbl_src.exists():
                        _link_or_copy(str(lbl_src), str(dst_lbl))
                    else:
                        dst_lbl.touch()
                    ok_added += 1
        split_stats["ok_force_added"] = ok_added

    if progress_callback:
        progress_callback(4, 4, "数据集准备完成")

    return {
        "dataset_dir": dataset_dir,
        "class_names": class_names,
        "export_stats": export_stats,
        "split_stats": split_stats,
    }


def _sliding_window_with_yolo_labels(
    image_dir: str,
    label_dir: str,
    output_dir: str,
    crop_size: int,
    overlap: float,
    img_h: int,
    img_w: int,
):
    """
    对已有 YOLO polygon 标注的图像进行滑窗切割（多线程加速）。
    """
    import cv2
    import numpy as np
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from core.sliding_window import compute_window_positions
    from shapely import Polygon, box, make_valid

    img_dir = Path(image_dir)
    lbl_dir = Path(label_dir)
    out_img = Path(output_dir) / "images"
    out_lbl = Path(output_dir) / "labels"
    out_img.mkdir(parents=True, exist_ok=True)
    out_lbl.mkdir(parents=True, exist_ok=True)

    img_files = sorted(img_dir.glob("*.png"))
    if not img_files:
        return

    def polygon_parts(geometry):
        if geometry.geom_type == "Polygon":
            yield geometry
        elif geometry.geom_type in ("MultiPolygon", "GeometryCollection"):
            for part in geometry.geoms:
                yield from polygon_parts(part)

    def process_one_image(img_path):
        """处理单张图片的滑窗切割"""
        img = cv2.imread(str(img_path), cv2.IMREAD_UNCHANGED)
        if img is None:
            return 0
        h, w = img.shape[:2]

        # 读取 YOLO 标注
        lbl_path = lbl_dir / f"{img_path.stem}.txt"
        annotations = []
        if lbl_path.exists():
            for line in lbl_path.read_text().strip().split("\n"):
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                cls_id = int(parts[0])
                coords = list(map(float, parts[1:]))
                if len(coords) < 6 or len(coords) % 2:
                    continue
                geom = Polygon([(x*w,y*h) for x,y in zip(coords[::2],coords[1::2])])
                if not geom.is_valid:
                    geom = make_valid(geom)
                if not geom.is_empty and geom.area > 0:
                    annotations.append((cls_id,geom,geom.bounds))

        y_positions = compute_window_positions(h, crop_size, overlap)
        x_positions = compute_window_positions(w, crop_size, overlap)
        count = 0

        for y_start in y_positions:
            for x_start in x_positions:
                crop = img[y_start:y_start + crop_size, x_start:x_start + crop_size]
                if crop.shape[0] != crop_size or crop.shape[1] != crop_size:
                    padded = np.zeros((crop_size, crop_size) + crop.shape[2:], dtype=crop.dtype)
                    padded[:crop.shape[0], :crop.shape[1]] = crop
                    crop = padded

                crop_name = f"{img_path.stem}_{y_start:04d}_{x_start:04d}"
                tile_path = out_img / f"{crop_name}.png"
                if h == crop_size and w == crop_size:
                    _link_or_copy(str(img_path), str(tile_path))
                else:
                    cv2.imwrite(str(tile_path), crop)

                crop_lines = []
                right,bottom=x_start+crop_size,y_start+crop_size
                window=box(x_start,y_start,right,bottom)
                for cls_id, geom, (x1,y1,x2,y2) in annotations:
                    if x2<=x_start or x1>=right or y2<=y_start or y1>=bottom:
                        continue
                    # 多边形可穿过切片而没有一个原顶点落在内部，须计算真实交集。
                    clipped = geom if x_start<=x1 and y_start<=y1 and x2<=right and y2<=bottom else geom.intersection(window)
                    for part in polygon_parts(clipped):
                        if part.area < 9:
                            continue
                        points=part.exterior.coords[:-1]
                        coords_str=" ".join(f"{(px-x_start)/crop_size:.6f} {(py-y_start)/crop_size:.6f}"
                                            for px,py in points)
                        crop_lines.append(f"{cls_id} {coords_str}")

                lbl_out_path = out_lbl / f"{crop_name}.txt"
                lbl_out_path.write_text("\n".join(crop_lines) + ("\n" if crop_lines else ""))
                count += 1

        return count

    # 多线程并行处理所有图像（I/O 密集型，线程池效果好）
    import os
    max_workers = min(os.cpu_count() or 4, len(img_files), 8)
    total_crops = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(process_one_image, p): p for p in img_files}
        for future in as_completed(futures):
            try:
                total_crops += future.result()
            except Exception as e:
                print(f"[滑窗错误] {futures[future].name}: {e}")
