import os
from unittest import mock
from unittest.mock import Mock

import luigi.worker
import pandas as pd

from loading_pipeline.lib.core import (
    DatasetType,
    ReferenceGenome,
    SampleType,
)
from loading_pipeline.lib.misc.validation import ALL_VALIDATIONS
from loading_pipeline.lib.paths import (
    existing_variants_parquet_path,
    new_variants_parquet_path,
)
from loading_pipeline.lib.tasks.sv.write_new_variants_parquet import (
    WriteNewSvVariantsParquetTask,
)
from loading_pipeline.lib.test.misc import (
    convert_ndarray_to_list,
    copy_project_pedigree_to_mocked_dir,
)
from loading_pipeline.lib.test.mocked_reference_datasets_testcase import (
    MockedReferenceDatasetsTestCase,
)

TEST_SV_VCF = 'loading_pipeline/var/test/callsets/sv_1/*.vcf.gz'
TEST_PEDIGREE_5 = 'loading_pipeline/var/test/pedigrees/test_pedigree_5.tsv'

TEST_RUN_ID = 'manual__2024-04-03'

EXISTING_SV_VARIANT_IDS = [
    'BND_chr1_6',
    'DUP_chr1_5',
    'BND_chr1_9',
    'CPX_chr1_41',
    'INS_chr1_268',
    'CPX_chr1_54',
    'INS_chr1_688',
    'CPX_chr1_251',
    'CPX_chrX_251',
    'CPX_chrX_252',
    'DEL_chr2_17',
    'DEL_chr2_31',
    'DUP_chr4_44',
    'DEL_chr4_60',
    'DEL_chr8_26',
    'DEL_chrX_16',
    'DUP_chr6_15',
    'DUP_chr12_5',
    'DUP_chr17_21',
    'INS_chrY_4',
]


def _write_existing_variants_parquet_fixture() -> None:
    n = len(EXISTING_SV_VARIANT_IDS)
    path = existing_variants_parquet_path(
        ReferenceGenome.GRCh38,
        DatasetType.SV,
        TEST_RUN_ID,
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pd.DataFrame(
        {
            'variant_id': EXISTING_SV_VARIANT_IDS,
            'key_': range(727 - n, 727),
            'xpos_end': [
                5000020404,
                1000263666,
                1000789481,
                9081330412,
                1017465723,
                10060218330,
                1048963135,
                1181074952,
                23002781000,
                23002781780,
                2030118625,
                2061463950,
                4088201722,
                4120332606,
                8052332040,
                23031203620,
                6029916118,
                12009689307,
                17041268412,
                24007412388,
            ],
            'xpos': [
                1000180928,
                1000257666,
                1000789481,
                1016088760,
                1017465707,
                1021427498,
                1048963084,
                1180540234,
                23002712428,
                23002781715,
                2030118442,
                2061404226,
                4088200310,
                4120330514,
                8052330100,
                23031201553,
                6029910401,
                12009640117,
                17041230799,
                24007412388,
            ],
            'svType': [
                b'BND',
                b'DUP',
                b'BND',
                b'CTX',
                b'INS',
                b'CPX',
                b'INS',
                b'CPX',
                b'INV',
                b'CPX',
                b'DEL',
                b'DEL',
                b'DUP',
                b'DEL',
                b'DEL',
                b'DEL',
                b'DUP',
                b'DUP',
                b'DUP',
                b'INS',
            ],
        },
    ).to_parquet(path)


class WriteNewVariantsParquetTest(MockedReferenceDatasetsTestCase):
    @mock.patch(
        'loading_pipeline.lib.tasks.sv.single_sample_vcf.random',
    )
    def test_sv_write_new_variants_parquet_test(
        self,
        mock_random: Mock,
    ) -> None:
        mock_random.randint.side_effect = range(1, 100)
        _write_existing_variants_parquet_fixture()
        copy_project_pedigree_to_mocked_dir(
            TEST_PEDIGREE_5,
            ReferenceGenome.GRCh38,
            DatasetType.SV,
            SampleType.WGS,
            'R0115_test_project2',
        )
        worker = luigi.worker.Worker()
        task = WriteNewSvVariantsParquetTask(
            reference_genome=ReferenceGenome.GRCh38,
            dataset_type=DatasetType.SV,
            sample_type=SampleType.WGS,
            callset_path=TEST_SV_VCF,
            project_guids=[
                'R0115_test_project2',
            ],
            validations_to_skip=[ALL_VALIDATIONS],
            run_id=TEST_RUN_ID,
            attempt_id=1,
            skip_expect_tdr_metrics=True,
        )
        worker.add(task)
        worker.run()
        self.assertTrue(task.output().exists())
        self.assertTrue(task.complete())
        df = pd.read_parquet(
            new_variants_parquet_path(
                ReferenceGenome.GRCh38,
                DatasetType.SV,
                TEST_RUN_ID,
            ),
        )
        self.assertEqual(
            list(df.columns),
            [
                'key',
                'variantId',
                'svType',
                'populations',
                'predictions',
                'sortedGeneConsequences',
                'svDetail',
            ],
        )
        export_json = convert_ndarray_to_list(df.head(3).to_dict('records'))
        self.assertEqual(
            export_json,
            [
                {
                    'key': 727,
                    'variantId': 'DRAGEN:LOSS:chr1:413969-451000-3',
                    'svType': 'DEL',
                    'svDetail': '{}',
                    'predictions': {'strvctvre': 0.103},
                    'populations': {'gnomad_svs': None},
                    'sortedGeneConsequences': [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'NEAREST_TSS',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                },
                {
                    'key': 728,
                    'variantId': 'DRAGEN:INS:241:0:0:0:0:0-1',
                    'svType': 'INS',
                    'svDetail': '{}',
                    'predictions': {'strvctvre': None},
                    'populations': {
                        'gnomad_svs': {
                            'ac': 4.0,
                            'af': 0.000032,
                            'an': 125000.0,
                            'het': 4.0,
                            'hom': 63042.0,
                            'id': 'gnomAD-SV_v3_BND_chr1_0001f5b7',
                        },
                    },
                    'sortedGeneConsequences': [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'NEAREST_TSS',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                },
                {
                    'key': 729,
                    'variantId': 'DRAGEN:BND:411:0:1:1:1:0:0-2',
                    'svType': 'CPX',
                    'svDetail': '{"cpxIntervals": [{"chrom": "1", "start": 6558897, "end": 6559316, "type": "DUP"}], "typeDetail": "dDUP"}',
                    'predictions': {'strvctvre': None},
                    'populations': {'gnomad_svs': None},
                    'sortedGeneConsequences': [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'INTRONIC',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                },
            ],
        )
