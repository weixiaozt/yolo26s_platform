import unittest
from unittest.mock import patch

from fastapi import HTTPException
from kombu.exceptions import OperationalError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from server.database import Base
from server.models import Project, TrainTask
from server.routers.train import create_train_task
from server.schemas.train_task import TrainTaskCreate,TrainConfig


class TrainingQueueFailureTests(unittest.TestCase):
    def test_failed_dispatch_returns_503_and_does_not_leave_pending_task(self):
        engine=create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            project=Project(name='Unavailable queue',task_type='seg')
            db.add(project);db.commit()
            config=TrainTaskCreate(task_name='failed dispatch',config=TrainConfig())
            with patch('server.tasks.train_task.run_training_pipeline.delay',side_effect=OperationalError('offline')), self.assertLogs('server.routers.train',level='ERROR'):
                with self.assertRaises(HTTPException) as raised:
                    create_train_task(project.id,config,db)
            self.assertEqual(raised.exception.status_code,503)
            task=db.query(TrainTask).one()
            self.assertEqual(task.status,'failed')
            self.assertIsNotNone(task.finished_at)
            self.assertIn('训练队列',task.error_message)

    def test_does_not_fail_a_task_that_the_worker_claimed_before_ack_was_lost(self):
        engine=create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            project=Project(name='Lost acknowledgement',task_type='seg')
            db.add(project);db.commit()
            config=TrainTaskCreate(task_name='claimed task',config=TrainConfig())

            def dispatch_with_lost_ack(task_id):
                task=db.get(TrainTask,task_id)
                task.status='preparing'
                db.commit()
                raise OperationalError('acknowledgement lost')

            with patch('server.tasks.train_task.run_training_pipeline.delay',side_effect=dispatch_with_lost_ack), self.assertLogs('server.routers.train',level='ERROR'):
                task=create_train_task(project.id,config,db)
            self.assertEqual(task.status,'preparing')
            self.assertIsNone(task.error_message)
