from unittest import mock

import luigi.worker

from loading_pipeline.lib.core import DatasetType, ReferenceGenome, SampleType
from loading_pipeline.lib.tasks.write_success_file import WriteSuccessFileTask
from loading_pipeline.lib.tasks.write_validation_errors_for_run import (
    UpdatedValidationErrorsForRunTask,
)
from loading_pipeline.lib.test.mock_complete_task import MockCompleteTask
from loading_pipeline.lib.test.mocked_dataroot_testcase import MockedDatarootTestCase


class WriteSuccessFileTaskTest(MockedDatarootTestCase):
    @mock.patch(
        'loading_pipeline.lib.tasks.write_success_file.RunPipelineTask',
    )
    def test_write_success_file_task(
        self,
        mock_run_pipeline_task: mock.Mock,
    ) -> None:
        mock_run_pipeline_task.return_value = MockCompleteTask()
        worker = luigi.worker.Worker()
        write_success_file = WriteSuccessFileTask(
            reference_genome=ReferenceGenome.GRCh38,
            dataset_type=DatasetType.SNV_INDEL,
            sample_type=SampleType.WGS,
            callset_path='test_callset',
            project_guids=['R0113_test_project'],
            run_id='manual__2024-04-03',
            attempt_id=0,
        )
        worker.add(write_success_file)
        worker.run()
        self.assertTrue(write_success_file.complete())
        with open(write_success_file.output().path) as f:
            self.assertEqual(f.read(), '')

    def test_write_success_file_task_previous_validation_failure(self) -> None:
        write_success_file = WriteSuccessFileTask(
            reference_genome=ReferenceGenome.GRCh38,
            dataset_type=DatasetType.SNV_INDEL,
            sample_type=SampleType.WGS,
            callset_path='test_callset',
            project_guids=['R0113_test_project'],
            run_id='manual__2024-04-03',
            attempt_id=1,
        )
        write_success_file.clone(
            UpdatedValidationErrorsForRunTask,
            error_messages=['Missing the following expected contigs:chr10'],
        ).run()
        with self.assertRaises(RuntimeError) as cm:
            write_success_file.complete()
        self.assertEqual(str(cm.exception), 'Previous attempt failed validation')

    @mock.patch(
        'loading_pipeline.lib.tasks.write_success_file.RunSvPipelineTask',
    )
    def test_sv_write_success_file_task(
        self,
        mock_run_pipeline_task: mock.Mock,
    ) -> None:
        mock_run_pipeline_task.return_value = MockCompleteTask()
        worker = luigi.worker.Worker()
        write_success_file = WriteSuccessFileTask(
            reference_genome=ReferenceGenome.GRCh38,
            dataset_type=DatasetType.SV,
            sample_type=SampleType.WGS,
            callset_path='test_callset',
            project_guids=['R0113_test_project'],
            run_id='manual__2024-04-03',
            attempt_id=0,
        )
        worker.add(write_success_file)
        worker.run()
        self.assertTrue(write_success_file.complete())
        with open(write_success_file.output().path) as f:
            self.assertEqual(f.read(), '')
