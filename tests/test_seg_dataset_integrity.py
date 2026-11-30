"""Regression checks for segmentation class IDs and original-image splits."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.dataset_split import run_dataset_split
from server.database import Base
from server.models import Annotation, DefectClass, Image, Project
from server.services import dataset_service


class SegDatasetIntegrityTests(unittest.TestCase):
    def test_export_uses_dense_model_indices_without_changing_project_classes(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with tempfile.TemporaryDirectory() as directory, Session(engine) as db:
            path = Path(directory)
            (path / "original.png").write_bytes(b"fixture")
            project = Project(name="Sparse classes", task_type="seg")
            db.add(project)
            db.flush()
            classes = [DefectClass(project_id=project.id, class_index=i, name=n)
                       for i, n in [(8, "Leak"), (1, "Crack")]]
            img = Image(project_id=project.id, filename="original.png", file_path="original.png",
                        status="labeled", width=100, height=100)
            db.add_all([img, *classes])
            db.flush()
            for ordinal, cls in enumerate(classes):
                x = .1 + ordinal * .3
                db.add(Annotation(image_id=img.id, class_id=cls.id, polygon=[
                    {"x":x, "y":.1}, {"x":x+.1, "y":.1}, {"x":x, "y":.2},
                ]))
            db.commit()
            with patch.object(dataset_service, "settings", SimpleNamespace(upload_path=path)):
                stats = dataset_service.build_dataset_from_db(project.id, str(path / "raw"), db)
            labels = (path / "raw" / "labels" / f"{img.id:06d}.txt").read_text().splitlines()
            self.assertEqual(stats["class_names"], ["Crack", "Leak"])
            self.assertEqual({int(line.split()[0]) for line in labels}, {0, 1})
            self.assertEqual([cls.class_index for cls in classes], [8, 1])

    def test_all_tiles_follow_the_original_and_singleton_class_stays_in_train(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for subdir in ("images", "labels"):
                (root / "crop" / subdir).mkdir(parents=True, exist_ok=True)
            for source in range(1, 7):
                for tile in range(3):
                    stem = f"{source:06d}_0000_{tile:04d}"
                    (root / "crop" / "images" / f"{stem}.png").write_bytes(b"fixture")
                    label = "1 .1 .1 .2 .1 .2 .2\n" if source == 1 else "0 .1 .1 .2 .1 .2 .2\n"
                    (root / "crop" / "labels" / f"{stem}.txt").write_text(label if source != 6 and tile < 2 else "")
            out = root / "dataset"
            run_dataset_split(str(root / "crop"), str(out), train_ratio=.7, bg_keep_ratio=1,
                              force_train_prefixes=["000006"], source_key=lambda name: name.rsplit("_", 2)[0])
            def sources(split):
                return {p.stem.split("_")[0] for p in (out / "images" / split).glob("*.png")}
            train, val = sources("train"), sources("val")
            self.assertTrue(val)
            self.assertFalse(train & val)
            self.assertTrue({"000001", "000006"} <= train)
            self.assertEqual(len(list((out / "images" / "val").glob("*.png"))), 3 * len(val))
