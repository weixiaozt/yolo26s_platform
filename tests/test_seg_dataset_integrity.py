"""Regression checks for segmentation class IDs and original-image splits."""

import tempfile
import unittest
import cv2
import numpy as np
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
    def test_leak_export_keeps_independent_strips(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with tempfile.TemporaryDirectory() as directory, Session(engine) as db:
            path=Path(directory)
            (path/'source.png').write_bytes(b'fixture')
            project=Project(name='Leak instances',task_type='seg')
            db.add(project);db.flush()
            category=DefectClass(project_id=project.id,class_index=7,name='漏液')
            other=DefectClass(project_id=project.id,class_index=8,name='黑斑')
            image=Image(project_id=project.id,file_path='source.png',filename='source.png',status='labeled',width=200,height=200)
            db.add_all([category,other,image]);db.flush()
            for cls in (category,other):
                for x in (.2,.35,.50):
                    db.add(Annotation(image_id=image.id,class_id=cls.id,polygon=[
                        {'x':x,'y':.2},{'x':x+.025,'y':.2},{'x':x+.025,'y':.8},{'x':x,'y':.8}]))
            db.commit()
            with patch.object(dataset_service,'settings',SimpleNamespace(upload_path=path)):
                stats=dataset_service.build_dataset_from_db(project.id,str(path/'raw'),db)
            self.assertEqual(stats['class_distribution'],{0:3,1:1})

    def test_tall_strip_crossing_a_tile_keeps_its_intersection(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            image_dir=root/'images'; label_dir=root/'labels'
            image_dir.mkdir();label_dir.mkdir()
            cv2.imwrite(str(image_dir/'source.png'),np.zeros((192,64,3),np.uint8))
            (label_dir/'source.txt').write_text('0 .40 .02 .48 .02 .48 .98 .40 .98\n'
                '1 .15 .15 .27 .15 .27 .8 .62 .8 .62 .15 .76 .15 .76 .9 .15 .9\n')
            dataset_service._sliding_window_with_yolo_labels(
                str(image_dir),str(label_dir),str(root/'tiles'),crop_size=64,overlap=0,img_h=192,img_w=64)
            middle=[line.split() for line in (root/'tiles'/'labels'/'source_0064_0000.txt').read_text().splitlines()]
            self.assertEqual([line[0] for line in middle],['0','1','1'])
            self.assertEqual(set(map(float,middle[0][2::2])),{0.,1.})

    def test_single_tile_still_uses_resized_morphology_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)

            def export(_, raw_dir, _db):
                images=Path(raw_dir)/'images';labels=Path(raw_dir)/'labels'
                images.mkdir(parents=True);labels.mkdir()
                for iid in ('000001','000002'):
                    pattern=np.tile((np.arange(704)%256).astype(np.uint8), (688,1))
                    cv2.imwrite(str(images/f'{iid}.png'),pattern)
                    (labels/f'{iid}.txt').write_text('0 .25 .25 .75 .25 .75 .75 .25 .75\n')
                return {'class_names':['Crack'],'ok_stems':[]}

            with patch.object(dataset_service,'build_dataset_from_db',side_effect=export):
                result=dataset_service.prepare_full_dataset(1,str(root/'task'),None,target_h=640,target_w=640,
                    crop_size=640,train_ratio=.5,oversample_factor=1,use_morphology=True)
            images=list(Path(result['dataset_dir']).glob('images/*/*.png'))
            self.assertEqual(len(images),2)
            self.assertTrue(all(cv2.imread(str(path),cv2.IMREAD_UNCHANGED).shape==(640,640,3) for path in images))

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
