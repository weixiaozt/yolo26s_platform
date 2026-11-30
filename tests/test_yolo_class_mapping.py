"""Detection and rotated detection use their exported class order end to end."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from server.database import Base
from server.models import Annotation, DefectClass, Image, Project
from server.routers import inference
from server.services import dataset_service


class YoloClassMappingTests(unittest.TestCase):
    def test_detection_and_obb_export_use_dense_indices_and_keep_database_ids(self):
        for task_type, prepare in (
            ('det', dataset_service.prepare_detection_dataset),
            ('obb', dataset_service.prepare_obb_dataset),
        ):
            with self.subTest(task_type=task_type):
                engine = create_engine('sqlite://')
                self.addCleanup(engine.dispose)
                Base.metadata.create_all(engine)
                with tempfile.TemporaryDirectory() as directory, Session(engine) as db:
                    path = Path(directory)
                    project = Project(name=task_type, task_type=task_type)
                    db.add(project)
                    db.flush()
                    leak = DefectClass(project_id=project.id, name='Leak', class_index=8)
                    crack = DefectClass(project_id=project.id, name='Crack', class_index=1)
                    db.add_all([leak, crack])
                    db.flush()
                    for cls in (leak, crack):
                        filename = cls.name + '.png'
                        (path / filename).write_bytes(b'fixture')
                        image = Image(project_id=project.id, filename=filename, file_path=filename,
                                      status='labeled', width=100, height=100)
                        db.add(image)
                        db.flush()
                        db.add(Annotation(image_id=image.id, class_id=cls.id, polygon=[
                            {'x':.1,'y':.1},{'x':.3,'y':.1},{'x':.3,'y':.3},{'x':.1,'y':.3},
                        ]))
                    db.commit()
                    with patch.object(dataset_service, 'settings', SimpleNamespace(upload_path=path)):
                        result = prepare(project.id, str(path / 'task'), db, train_ratio=.5)
                    self.assertEqual(result['class_names'], ['Crack','Leak'])
                    labels = (path / 'task' / 'dataset' / 'labels').glob('*/*.txt')
                    self.assertEqual({int(p.read_text().split()[0]) for p in labels}, {0,1})
                    self.assertEqual(result['export_stats']['class_mapping'], {'0':crack.id,'1':leak.id})
                    self.assertEqual((crack.class_index,leak.class_index), (1,8))

    def test_task_mapping_uses_model_indices_without_reinterpreting_legacy_models(self):
        maps = {'index_to_id':{1:101,8:108},'name_to_id':{'Crack':101,'Leak':108},'id_to_name':{101:'Crack',108:'Leak'}}
        for task_type, key in [('det','detection_class_mapping'),('obb','obb_class_mapping')]:
            with self.subTest(task_type=task_type):
                new = {key:{'0':101,'1':108}}
                resolve = inference._annotation_prediction_class_id
                self.assertEqual(resolve(0,task_type,new,maps,{}),101)
                self.assertEqual(resolve(1,task_type,new,maps,{}),108)
                self.assertIsNone(resolve(8,task_type,new,maps,{}))
                self.assertEqual(resolve(1,task_type,{},maps,{}),101)
                self.assertIsNone(resolve(1,task_type,{key:{'1':999}},maps,{}))
