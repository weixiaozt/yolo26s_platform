"""分类图像状态筛选，使用内存数据库验证筛选和分页。"""

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from server.database import Base
from server.models import Annotation, DefectClass, Image, Project
from server.routers.images import list_images


class ClassificationImageFilterTests(unittest.TestCase):
    def test_instance_list_can_include_unique_annotated_categories(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            project = Project(name='Category list',task_type='seg')
            db.add(project)
            db.flush()
            first = DefectClass(project_id=project.id,name='Crack',class_index=0)
            second = DefectClass(project_id=project.id,name='Stain',class_index=1)
            mixed = Image(project_id=project.id,filename='mixed',file_path='mixed')
            empty = Image(project_id=project.id,filename='empty',file_path='empty')
            db.add_all([first,second,mixed,empty])
            db.flush()
            db.add_all([Annotation(image_id=mixed.id,class_id=c.id,polygon=[]) for c in (first,first,second)])
            db.commit()
            result = list_images(project.id,1,50,None,None,None,db,include_annotation_classes=True)
            items = {i.filename:(i.annotation_count,i.annotation_class_ids) for i in result.items}
            self.assertEqual(items, {'mixed':(3,[first.id,second.id]),'empty':(0,[])})

    def test_status_groups_and_legacy_api(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            project = Project(name="Filter test", task_type="cls")
            db.add(project)
            db.flush()
            good, normal, defect = [
                DefectClass(project_id=project.id, class_index=index, name=name)
                for index, name in enumerate((" oK ", "正常", "缺口"))
            ]
            db.add_all([good, normal, defect])
            db.flush()
            for name, status, class_id in (
                ("reviewed", "reviewed", None),
                ("ok-class", "labeled", good.id),
                ("normal-class", "labeled", normal.id),
                ("defect", "labeled", defect.id),
                ("reviewed-with-class", "reviewed", defect.id),
                ("unlabeled", "unlabeled", None),
                ("labeling-without-class", "labeling", None),
            ):
                db.add(Image(project_id=project.id, filename=name, file_path=name,
                             width=32, height=32, status=status, class_id=class_id))
            db.commit()

            def get(filter_value=None, *, status=None, page=1, size=50, class_ids=None):
                return list_images(project.id, page=page, page_size=size, status=status,
                                   class_id=None, class_ids=class_ids, db=db,
                                   **({"classification_filter": filter_value} if filter_value else {}))

            names = lambda result: {image.filename for image in result.items}
            expected_ok = {"reviewed", "ok-class", "normal-class", "reviewed-with-class"}
            self.assertEqual(names(get("ok")), expected_ok)
            self.assertEqual(names(get("labeled")), {"defect"})
            self.assertEqual(names(get("unlabeled")), {"unlabeled", "labeling-without-class"})
            first, second = get("ok", size=2), get("ok", page=2, size=2)
            self.assertEqual((first.total, second.total), (4, 4))
            self.assertEqual(names(first) | names(second), expected_ok)
            self.assertEqual(get().total, 7)
            self.assertEqual(names(get(status="labeled")), {"ok-class", "normal-class", "defect"})
            self.assertEqual(names(get("ok", class_ids=str(defect.id))), {"reviewed-with-class"})
