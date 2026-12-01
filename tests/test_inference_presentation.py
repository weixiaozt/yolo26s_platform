import unittest

import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.inference import _draw_overlay
from core.inference_labels import detection_label, readable_detection_color
from server.database import Base
from server.models import Annotation, DefectClass, Image, Project
from server.routers.inference import list_project_images_for_inference


class InferencePresentationTests(unittest.TestCase):
    def test_image_scope_partitions_project_by_actual_annotation(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for task_type in ('seg','cls'):
                with self.subTest(task_type=task_type):
                    p = Project(name=task_type, task_type=task_type)
                    db.add(p)
                    db.flush()
                    cls = DefectClass(project_id=p.id, name='隐裂', class_index=0)
                    db.add(cls)
                    db.flush()
                    for name, status in [('positive','labeling'),('empty','unlabeled'),('ok','reviewed')]:
                        image = Image(project_id=p.id, filename=name, file_path=name, status=status,
                                      class_id=cls.id if task_type=='cls' and name=='positive' else None)
                        db.add(image)
                        db.flush()
                        if task_type=='seg' and name=='positive':
                            db.add(Annotation(image_id=image.id, class_id=cls.id, polygon=[]))
                    db.commit()
                    def names(status):
                        result = list_project_images_for_inference(p.id,status,None,10,False,db)
                        return {item['filename'] for item in result['items']}
                    self.assertEqual(names('all'), {'positive','empty','ok'})
                    self.assertEqual(names('labeled'), {'positive','ok'})
                    self.assertEqual(names('unlabeled'), {'empty'})
                    self.assertEqual(names('reviewed'), {'ok'})

    def test_chinese_labels_render_different_glyphs_on_a_dark_background(self):
        image = np.full((240,320,3), 180, dtype=np.uint8)
        boxes = np.array([[30,80,120,170]])
        scores = np.array([.85])
        classes = np.array([0])
        labels = [_draw_overlay(image,boxes,scores,classes,[],{0:name}) for name in ('隐裂','黑片')]
        crop = labels[0][:78,35:]
        expected = readable_detection_color((255,0,0))
        self.assertTrue(np.any(np.all(crop == (26,22,19),axis=2)))
        self.assertTrue(np.any(np.all(crop == expected,axis=2)))
        self.assertEqual(tuple(labels[0][120,30]), expected)
        self.assertFalse(np.array_equal(labels[0][:80], labels[1][:80]))

    def test_unknown_names_do_not_reuse_numeric_c_labels(self):
        self.assertEqual(detection_label('C5', 5, .82), '类别 5 82.0%')
