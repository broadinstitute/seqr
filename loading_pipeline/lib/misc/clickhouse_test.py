import os
from decimal import Decimal
from typing import ClassVar
from unittest.mock import patch

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from django.db import connections

from loading_pipeline.lib.core import DatasetType, ReferenceGenome
from loading_pipeline.lib.core.environment import Env
from loading_pipeline.lib.misc.clickhouse import (
    STAGING_CLICKHOUSE_DATABASE,
    ClickhouseReferenceDataset,
    ClickHouseTable,
    TableNameBuilder,
    create_staging_materialized_views,
    create_staging_tables,
    delete_existing_families_from_staging_entries,
    delete_family_guids,
    direct_insert_all_keys,
    exchange_tables,
    get_clickhouse_client,
    insert_new_entries,
    load_run_entries,
    load_run_variants,
    logged_query,
    normalize_partition,
    optimize_entries,
    rebuild_gt_stats,
    refresh_materialized_views,
    reload_dictionaries,
    replace_project_partitions,
    stage_existing_project_partitions,
)
from loading_pipeline.lib.paths import (
    new_entries_parquet_path,
    new_variant_details_parquet_path,
    new_variants_parquet_path,
    runs_path,
)
from loading_pipeline.lib.test.clickhouse_schema_testcase import (
    ClickhouseSchemaTestCase,
)
from loading_pipeline.lib.test.mocked_dataroot_testcase import MockedDatarootTestCase

TEST_RUN_ID = 'manual__2025-05-07T17-20-59.702114+00-00'

_FIVEUTR_ANNOTATION_TYPE = pa.struct(
    [
        ('AltStop', pa.string()),
        ('AltStopDistanceToCDS', pa.int32()),
        ('CapDistanceToStart', pa.int32()),
        ('DistanceToCDS', pa.int32()),
        ('DistanceToStop', pa.int32()),
        ('Evidence', pa.bool_()),
        ('FrameWithCDS', pa.string()),
        ('KozakContext', pa.string()),
        ('KozakStrength', pa.string()),
        ('StartDistanceToCDS', pa.int32()),
        ('alt_type', pa.string()),
        ('alt_type_length', pa.int32()),
        ('newSTOPDistanceToCDS', pa.int32()),
        ('ref_StartDistanceToCDS', pa.int32()),
        ('ref_type', pa.string()),
        ('ref_type_length', pa.int32()),
        ('type', pa.string()),
    ],
)
_UTRANNOTATOR_TYPE = pa.struct(
    [
        ('existingInframeOorfs', pa.int32()),
        ('existingOutofframeOorfs', pa.int32()),
        ('existingUorfs', pa.int32()),
        ('fiveutrAnnotation', _FIVEUTR_ANNOTATION_TYPE),
        ('fiveutrConsequence', pa.string()),
    ],
)
_TRANSCRIPT_TYPE = pa.struct(
    [
        ('alphamissense', pa.struct([('pathogenicity', pa.float64())])),
        ('aminoAcids', pa.string()),
        ('biotype', pa.string()),
        ('canonical', pa.int32()),
        ('codons', pa.string()),
        ('consequenceTerms', pa.list_(pa.string())),
        ('exon', pa.struct([('index', pa.int32()), ('total', pa.int32())])),
        ('geneId', pa.string()),
        ('hgvsc', pa.string()),
        ('hgvsp', pa.string()),
        ('intron', pa.struct([('index', pa.int32()), ('total', pa.int32())])),
        (
            'loftee',
            pa.struct(
                [('isLofNagnag', pa.bool_()), ('lofFilters', pa.list_(pa.string()))],
            ),
        ),
        ('majorConsequence', pa.string()),
        ('manePlusClinical', pa.string()),
        ('maneSelect', pa.string()),
        ('refseqTranscriptId', pa.string()),
        (
            'spliceregion',
            pa.struct([('extended_intronic_splice_region_variant', pa.bool_())]),
        ),
        ('transcriptId', pa.string()),
        ('transcriptRank', pa.int32()),
        ('utrannotator', _UTRANNOTATOR_TYPE),
    ],
)
_MOTIF_CONSEQUENCE_TYPE = pa.struct(
    [
        ('consequenceTerms', pa.list_(pa.string())),
        ('motifFeatureId', pa.string()),
    ],
)
_REGULATORY_CONSEQUENCE_TYPE = pa.struct(
    [
        ('biotype', pa.string()),
        ('consequenceTerms', pa.list_(pa.string())),
        ('regulatoryFeatureId', pa.string()),
    ],
)
VARIANT_DETAILS_SCHEMA = pa.schema(
    [
        ('key', pa.int64()),
        ('variantId', pa.string()),
        ('liftedOverChrom', pa.string()),
        ('liftedOverPos', pa.int64()),
        ('rsid', pa.string()),
        ('CAID', pa.string()),
        ('transcripts', pa.list_(_TRANSCRIPT_TYPE)),
        ('sortedMotifFeatureConsequences', pa.list_(_MOTIF_CONSEQUENCE_TYPE)),
        ('sortedRegulatoryFeatureConsequences', pa.list_(_REGULATORY_CONSEQUENCE_TYPE)),
    ],
)
_FULL_TRANSCRIPT = {
    'alphamissense': {'pathogenicity': 0.5},
    'aminoAcids': 'S/L',
    'biotype': 'protein_coding',
    'canonical': 1,
    'codons': 'tCg/tTg',
    'consequenceTerms': ['missense_variant'],
    'exon': {'index': 6, 'total': 14},
    'geneId': 'ENSG00000187634',
    'hgvsc': 'ENST00000616016.5:c.1049C>T',
    'hgvsp': 'ENSP00000478421.2:p.Ser350Leu',
    'intron': None,
    'loftee': {'isLofNagnag': False, 'lofFilters': []},
    'majorConsequence': 'missense_variant',
    'manePlusClinical': None,
    'maneSelect': 'NM_001385641.1',
    'refseqTranscriptId': 'NM_001385641.1',
    'spliceregion': {'extended_intronic_splice_region_variant': False},
    'transcriptId': 'ENST00000616016',
    'transcriptRank': 0,
    'utrannotator': {
        'existingInframeOorfs': None,
        'existingOutofframeOorfs': None,
        'existingUorfs': None,
        'fiveutrAnnotation': {
            'AltStop': None,
            'AltStopDistanceToCDS': None,
            'CapDistanceToStart': None,
            'DistanceToCDS': 41,
            'DistanceToStop': None,
            'Evidence': None,
            'FrameWithCDS': None,
            'KozakContext': 'CGCATGC',
            'KozakStrength': 'Weak',
            'StartDistanceToCDS': None,
            'alt_type': None,
            'alt_type_length': None,
            'newSTOPDistanceToCDS': None,
            'ref_StartDistanceToCDS': None,
            'ref_type': None,
            'ref_type_length': None,
            'type': 'OutOfFrame_oORF',
        },
        'fiveutrConsequence': None,
    },
}
_FULL_MOTIF_CONSEQUENCE = {
    'consequenceTerms': ['TFBS_ablation'],
    'motifFeatureId': 'ENSM00000123',
}
_FULL_REGULATORY_CONSEQUENCE = {
    'biotype': 'enhancer',
    'consequenceTerms': ['regulatory_region_ablation'],
    'regulatoryFeatureId': 'ENSR00000123',
}


class ClickhouseTest(MockedDatarootTestCase, ClickhouseSchemaTestCase):
    fixtures: ClassVar = ['clickhouse_test']

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        #  Postgres dicts are not managed by django in this test suite and therefore cannot be loaded from fixtures
        with connections['clickhouse_write'].cursor() as cursor:
            cursor.execute(
                f'INSERT INTO {Env.CLICKHOUSE_DATABASE}.`seqrdb_gene_ids_src` VALUES',
                [
                    ('ENSG00000141510', 123),
                    ('ENSG00000012048', 12),
                    ('ENSG00000139618', 1),
                ],
            )
            cursor.execute(
                f'SYSTEM RELOAD DICTIONARY {Env.CLICKHOUSE_DATABASE}.`seqrdb_gene_ids`',
            )

    def setUp(self):
        super().setUp()
        sleep_patch = patch('time.sleep')
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

        base_path = runs_path(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
        )
        os.makedirs(os.path.join(base_path, TEST_RUN_ID), exist_ok=True)

        def write_test_parquet(df: pd.DataFrame, parquet_path: str, schema=None):
            if schema:
                table = pa.Table.from_pandas(df, schema=schema)
            else:
                table = pa.Table.from_pandas(df)
            os.makedirs(parquet_path)
            pq.write_table(
                table,
                os.path.join(
                    parquet_path,
                    'test.parquet',
                ),
            )

        # Variant Details Parquet
        df = pd.DataFrame(
            {
                'key': [1, 2, 3, 4],
                'variantId': [
                    '1-13-A-C',
                    '2-14-A-T',
                    'Y-19-A-C',
                    'M-12-C-G',
                ],
                'transcripts': [[_FULL_TRANSCRIPT], [], [], []],
                'liftedOverChrom': ['1', None, None, None],
                'liftedOverPos': [13, None, None, None],
                'rsid': ['rs123', None, None, None],
                'CAID': ['CA123456', None, None, None],
                'sortedMotifFeatureConsequences': [
                    [_FULL_MOTIF_CONSEQUENCE],
                    [],
                    [],
                    [],
                ],
                'sortedRegulatoryFeatureConsequences': [
                    [_FULL_REGULATORY_CONSEQUENCE],
                    [],
                    [],
                    [],
                ],
            },
        )
        write_test_parquet(
            df,
            new_variant_details_parquet_path(
                ReferenceGenome.GRCh38,
                DatasetType.SNV_INDEL,
                TEST_RUN_ID,
            ),
            VARIANT_DETAILS_SCHEMA,
        )

        # New Variants parquet.
        df = pd.DataFrame(
            {
                'key': [20, 11, 12, 13],
                'variantId': [
                    '1-3-A-C',
                    '2-4-A-T',
                    'Y-9-A-C',
                    'M-2-C-G',
                ],
            },
        )
        write_test_parquet(
            df,
            new_variants_parquet_path(
                ReferenceGenome.GRCh38,
                DatasetType.SNV_INDEL,
                TEST_RUN_ID,
            ),
        )

        # New Entries Parquet
        df = pd.DataFrame(
            {
                'project_guid': [
                    'project_d',
                    'project_d',
                    'project_d',
                ],
                'family_guid': [
                    'family_d1',
                    'family_d2',
                    'family_d3',
                ],
                'xpos': [
                    123456789,
                    123456789,
                    123456789,
                ],
                'sample_type': [
                    'WES',
                    'WES',
                    'WES',
                ],
                'variantId': [
                    '10-987654-G-A',
                    '3-133456789-A-G',
                    '4-133456789-C-T',
                ],
                'calls': [
                    [('sample_d1', 0), ('sample_d11', 2)],
                    [('sample_d2', 0)],
                    [('sample_d3', 1)],
                ],
                'sign': [
                    1,
                    1,
                    1,
                ],
            },
        )
        schema = pa.schema(
            [
                ('project_guid', pa.string()),
                ('family_guid', pa.string()),
                ('xpos', pa.int64()),
                ('sample_type', pa.string()),
                ('variantId', pa.string()),
                (
                    'calls',
                    pa.list_(
                        pa.struct([('sampleId', pa.string()), ('gt', pa.int64())]),
                    ),
                ),
                ('sign', pa.int64()),
            ],
        )
        write_test_parquet(
            df,
            new_entries_parquet_path(
                ReferenceGenome.GRCh38,
                DatasetType.SNV_INDEL,
                TEST_RUN_ID,
            ),
            schema,
        )

        # SV New Variants Parquet
        no_gnomad_svs = {'gnomad_svs': None}
        df = pd.DataFrame(
            {
                'key': [727, 728, 729, 730, 731],
                'variantId': [
                    'DRAGEN:LOSS:chr1:413969-451000-3',
                    'DRAGEN:INS:241:0:0:0:0:0-1',
                    'DRAGEN:BND:413:0:1:1:1:0:1-2',
                    'DRAGEN:BND:411:0:1:1:1:0:0-2',
                    'DRAGEN:BND:433:0:1:0:0:0:1-4',
                ],
                'svType': ['DEL', 'INS', 'INV', 'CPX', 'CTX'],
                'populations': [
                    no_gnomad_svs,
                    {
                        'gnomad_svs': {
                            'ac': 4.0,
                            'af': 0.000032,
                            'an': 125000.0,
                            'het': 4.0,
                            'hom': 63042.0,
                            'id': 'gnomAD-SV_v3_BND_chr1_0001f5b7',
                        },
                    },
                    no_gnomad_svs,
                    no_gnomad_svs,
                    no_gnomad_svs,
                ],
                'predictions': [
                    {'strvctvre': 0.103},
                    {'strvctvre': None},
                    {'strvctvre': None},
                    {'strvctvre': None},
                    {'strvctvre': None},
                ],
                'sortedGeneConsequences': [
                    [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'NEAREST_TSS',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                    [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'NEAREST_TSS',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                    [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'INV_SPAN',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                    [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'INTRONIC',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                    [
                        {
                            'geneId': 'ENSG00000173662',
                            'majorConsequence': 'LOF',
                            'transcriptId': 'ENST00000331433',
                        },
                    ],
                ],
                'svDetail': [
                    '{}',
                    '{}',
                    '{"flank": {"left": 6553995, "right": 6571024}}',
                    '{"cpxIntervals": [{"chrom": "1", "start": 6558897, "end": 6559316, "type": "DUP"}], "typeDetail": "dDUP"}',
                    '{"additionalBreakpoints": [{"chrom": "chr1", "pos": 6565013}, {"chrom": "chr9", "pos": 81330405}]}',
                ],
            },
        )
        write_test_parquet(
            df,
            new_variants_parquet_path(
                ReferenceGenome.GRCh38,
                DatasetType.SV,
                TEST_RUN_ID,
            ),
        )

        # SV New Entries Parquet
        df = pd.DataFrame(
            {
                'project_guid': ['R0115_test_project2'] * 5,
                'family_guid': ['family_2_1'] * 5,
                'sample_type': ['WGS'] * 5,
                'variantId': [
                    'DRAGEN:BND:413:0:1:1:1:0:1-2',
                    'DRAGEN:BND:433:0:1:0:0:0:1-4',
                    'DRAGEN:LOSS:chr1:413969-451000-3',
                    'DRAGEN:BND:411:0:1:1:1:0:0-2',
                    'DRAGEN:INS:241:0:0:0:0:0-1',
                ],
                'xpos': [1000180929, 1000789479, 2030118442, 1000257660, 1004228405],
                'xposEnd': [5000180929, 1224014481, 2030118625, 1000263666, 1004228405],
                'liftedOverChrom': ['1', '1', '2', None, '1'],
                'liftedOverPos': [10368, 724859, 30341308, None, 4288465],
                'liftedOverEnd': [181044, 224202183, 30341491, 233417, 4288465],
                'filters': [['MaxDepth'], [], [], [], []],
                'calls': [
                    [
                        {
                            'sampleId': 'RGP_164_1',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_2',
                            'gt': 1,
                            'cn': None,
                            'gq': 389,
                            'pos': 180929,
                            'end': 180929,
                            'qs': 389,
                            'vf': [55, 25],
                            'pr': 12,
                            'sr': 18,
                            'jq': 416,
                            'bd': 45,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_3',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_4',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                    ],
                    [
                        {
                            'sampleId': 'RGP_164_1',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_2',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_3',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_4',
                            'gt': 1,
                            'cn': None,
                            'gq': 158,
                            'pos': 789479,
                            'end': 224014481,
                            'qs': 688,
                            'vf': [57, 33],
                            'pr': 24,
                            'sr': 26,
                            'jq': None,
                            'bd': 47,
                            'cipos': [0, 5],
                            'ciend': None,
                        },
                    ],
                    [
                        {
                            'sampleId': 'RGP_164_1',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_2',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_3',
                            'gt': 1,
                            'cn': None,
                            'gq': 4,
                            'pos': 30118442,
                            'end': 30118625,
                            'qs': 301,
                            'vf': [74, 26],
                            'pr': 6,
                            'sr': 26,
                            'jq': None,
                            'bd': None,
                            'cipos': [0, 2],
                            'ciend': [0, 2],
                        },
                        {
                            'sampleId': 'RGP_164_4',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                    ],
                    [
                        {
                            'sampleId': 'RGP_164_1',
                            'gt': 1,
                            'cn': 3,
                            'gq': None,
                            'pos': 257660,
                            'end': 263660,
                            'qs': 293,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_2',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_3',
                            'gt': 1,
                            'cn': 3,
                            'gq': None,
                            'pos': 257667,
                            'end': 263666,
                            'qs': 260,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_4',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                    ],
                    [
                        {
                            'sampleId': 'RGP_164_1',
                            'gt': 1,
                            'cn': None,
                            'gq': 465,
                            'pos': 4228405,
                            'end': 4228405,
                            'qs': 548,
                            'vf': [43, 36],
                            'pr': 23,
                            'sr': 18,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_2',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_3',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                        {
                            'sampleId': 'RGP_164_4',
                            'gt': 0,
                            'cn': None,
                            'gq': None,
                            'pos': None,
                            'end': None,
                            'qs': None,
                            'vf': None,
                            'pr': None,
                            'sr': None,
                            'jq': None,
                            'bd': None,
                            'cipos': None,
                            'ciend': None,
                        },
                    ],
                ],
                'sign': [1] * 5,
            },
        )
        write_test_parquet(
            df,
            new_entries_parquet_path(
                ReferenceGenome.GRCh38,
                DatasetType.SV,
                TEST_RUN_ID,
            ),
        )

    def test_get_clickhouse_client(self):
        client = get_clickhouse_client()
        result = client.execute('SELECT 1')
        self.assertEqual(result[0][0], 1)

    def test_normalize_partition(self):
        self.assertEqual(normalize_partition('project_d'), ('project_d',))
        self.assertEqual(
            normalize_partition("('project_d', 0)"),
            ('project_d', 0),
        )

    def test_table_name_builder(self):
        table_name_builder = TableNameBuilder(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
        )
        self.assertEqual(
            table_name_builder.dst_table(
                ClickHouseTable.ENTRIES,
            ),
            f'{Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/entries`',
        )
        self.assertEqual(
            table_name_builder.src_table(
                ClickHouseTable.ENTRIES,
            ),
            f"file('{runs_path(ReferenceGenome.GRCh38, DatasetType.SNV_INDEL)}/manual__2025-05-07T17-20-59.702114+00-00/new_entries.parquet/*.parquet', 'Parquet')",
        )
        with patch('loading_pipeline.lib.paths.Env') as mock_env:
            mock_env.PIPELINE_DATA_DIR = 'gs://mock_bucket/v3.1'
            self.assertEqual(
                table_name_builder.src_table(
                    ClickHouseTable.ENTRIES,
                ),
                "gcs(pipeline_data_access, url='https://storage.googleapis.com/mock_bucket/v3.1/GRCh38/SNV_INDEL/runs/manual__2025-05-07T17-20-59.702114+00-00/new_entries.parquet/*.parquet')",
            )

    def test_direct_insert_all_keys(self):
        cursor = connections['clickhouse_write'].cursor()
        direct_insert_all_keys(
            ClickHouseTable.VARIANT_DETAILS,
            TableNameBuilder(
                ReferenceGenome.GRCh38,
                DatasetType.SNV_INDEL,
                TEST_RUN_ID,
            ),
        )
        cursor.execute(
            f'SELECT key, variantId FROM {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/variants/details`',  # nosec B608
        )
        ret = cursor.fetchall()
        self.assertEqual(
            ret,
            [
                (1, '1-13-A-C'),
                (2, '2-14-A-T'),
                (3, 'Y-19-A-C'),
                (4, 'M-12-C-G'),
                (7, '7-1234567-AGT-A'),
                (10, '10-987654-G-A'),
            ],
        )

        # ensure multiple calls are idempotent
        direct_insert_all_keys(
            ClickHouseTable.VARIANT_DETAILS,
            TableNameBuilder(
                ReferenceGenome.GRCh38,
                DatasetType.SNV_INDEL,
                TEST_RUN_ID,
            ),
        )
        cursor.execute(
            f'SELECT COUNT(*) FROM {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/variants/details`',  # nosec B608
        )
        ret = cursor.fetchone()
        self.assertEqual(ret[0], 6)

    @patch.object(
        ClickhouseReferenceDataset,
        'for_reference_genome_dataset_type',
        return_value=[ClickhouseReferenceDataset.CLINVAR],
    )
    def test_entries_insert_flow(self, mock_for_reference_genome_dataset_type):
        # Tests individual components of the atomic_insert_entries
        # to validate the state after each step.
        cursor = connections['clickhouse_write'].cursor()
        table_name_builder = TableNameBuilder(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
        )
        create_staging_tables(
            table_name_builder,
        )
        create_staging_materialized_views(
            table_name_builder,
        )
        stage_existing_project_partitions(
            table_name_builder,
            [
                'project_a',
                'project_b',
                'project_d',  # Partition does not exist already.
            ],
        )
        cursor.execute(
            f"""
            SELECT DISTINCT project_guid FROM {STAGING_CLICKHOUSE_DATABASE}.`{table_name_builder.run_id_hash}/GRCh38/SNV_INDEL/entries`
            """,  # nosec B608
        )
        staged_projects = cursor.fetchall()
        self.assertCountEqual(
            [p[0] for p in staged_projects],
            ['project_a', 'project_b'],
        )
        cursor.execute(
            f"""
            SELECT project_guid, key, sample_type, sum(het_samples), sum(hom_samples)
            FROM
            {STAGING_CLICKHOUSE_DATABASE}.`{table_name_builder.run_id_hash}/GRCh38/SNV_INDEL/project_gt_stats`
            FINAL
            GROUP BY project_guid, key, sample_type
            """,  # nosec B608
        )
        staged_project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            staged_project_gt_stats,
            [
                ('project_a', 10, 'WES', 0, 1),
                ('project_a', 1, 'WGS', 1, 0),
                ('project_a', 2, 'WGS', 0, 1),
                ('project_a', 3, 'WES', 0, 0),
                ('project_a', 4, 'WES', 1, 0),
                ('project_a', 4, 'WGS', 0, 1),
                ('project_b', 10, 'WES', 0, 0),
                ('project_b', 1, 'WES', 1, 0),
                ('project_b', 2, 'WES', 0, 0),
                ('project_b', 3, 'WES', 0, 1),
                ('project_b', 4, 'WES', 0, 1),
                # project_gt_stats stages all projects, not just
                # those requested for loading.
                ('project_c', 0, 'WES', 0, 0),
                ('project_c', 3, 'WES', 0, 0),
                ('project_c', 4, 'WES', 0, 1),
                ('project_c', 5, 'WES', 0, 1),
            ],
        )
        delete_existing_families_from_staging_entries(
            table_name_builder,
            ['family_a1', 'family_a5', 'family_a6'],
        )
        cursor.execute(
            f"""
            SELECT project_guid, key, sample_type, sum(het_samples), sum(hom_samples)
            FROM
            {STAGING_CLICKHOUSE_DATABASE}.`{table_name_builder.run_id_hash}/GRCh38/SNV_INDEL/project_gt_stats`
            FINAL
            GROUP BY project_guid, key, sample_type
            """,  # nosec B608
        )
        staged_project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            staged_project_gt_stats,
            [
                ('project_a', 1, 'WGS', 1, 0),
                ('project_a', 2, 'WGS', 0, 1),
                ('project_b', 10, 'WES', 0, 0),
                ('project_b', 1, 'WES', 1, 0),
                ('project_b', 2, 'WES', 0, 0),
                ('project_b', 3, 'WES', 0, 1),
                ('project_b', 4, 'WES', 0, 1),
                ('project_c', 0, 'WES', 0, 0),
                ('project_c', 3, 'WES', 0, 0),
                ('project_c', 4, 'WES', 0, 1),
                ('project_c', 5, 'WES', 0, 1),
            ],
        )
        insert_new_entries(table_name_builder)
        optimize_entries(
            table_name_builder,
            ['project_a', 'project_b', 'project_c'],
        )
        cursor.execute(
            f"""
            SELECT project_guid, key, sample_type, sum(het_samples), sum(hom_samples)
            FROM
            {STAGING_CLICKHOUSE_DATABASE}.`{table_name_builder.run_id_hash}/GRCh38/SNV_INDEL/project_gt_stats`
            FINAL
            GROUP BY project_guid, key, sample_type
            """,  # nosec B608
        )
        staged_project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            staged_project_gt_stats,
            [
                ('project_a', 1, 'WGS', 1, 0),
                ('project_a', 2, 'WGS', 0, 1),
                ('project_b', 10, 'WES', 0, 0),
                ('project_b', 1, 'WES', 1, 0),
                ('project_b', 2, 'WES', 0, 0),
                ('project_b', 3, 'WES', 0, 1),
                ('project_b', 4, 'WES', 0, 1),
                ('project_c', 0, 'WES', 0, 0),
                ('project_c', 3, 'WES', 0, 0),
                ('project_c', 4, 'WES', 0, 1),
                ('project_c', 5, 'WES', 0, 1),
                ('project_d', 10, 'WES', 0, 1),
                ('project_d', 3, 'WES', 0, 0),
                ('project_d', 4, 'WES', 1, 0),
            ],
        )
        refresh_materialized_views(
            table_name_builder,
            staging=True,
        )
        replace_project_partitions(
            table_name_builder,
            ['project_a', 'project_d'],
        )
        cursor.execute(
            f"""
            SELECT COLUMNS('.*') EXCEPT(is_annotated_in_any_gene, is_gnomad_gt_5_percent)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/entries`
            """,  # nosec B608
        )
        new_entries = cursor.fetchall()
        self.assertCountEqual(
            new_entries,
            [
                (
                    10,
                    'project_b',
                    'family_b1',
                    'WES',
                    123456789,
                    [],
                    [],
                    [('sample_b4', 'REF', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    1,
                    'project_b',
                    'family_b2',
                    'WES',
                    123456789,
                    [],
                    [],
                    [('sample_b5', 'HET', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    2,
                    'project_b',
                    'family_b2',
                    'WES',
                    123456789,
                    [],
                    [],
                    [('sample_b5', 'REF', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    3,
                    'project_b',
                    'family_b3',
                    'WES',
                    133456789,
                    [],
                    [],
                    [('sample_b6', 'HOM', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    4,
                    'project_b',
                    'family_b3',
                    'WES',
                    133456789,
                    [],
                    [],
                    [('sample_b6', 'HOM', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    1,
                    'project_a',
                    'family_a2',
                    'WGS',
                    123456789,
                    [],
                    [],
                    [('sample_a2', 'HET', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    2,
                    'project_a',
                    'family_a3',
                    'WGS',
                    133456789,
                    [],
                    [],
                    [('sample_a3', 'HOM', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    3,
                    'project_a',
                    'family_a4',
                    'WES',
                    133456789,
                    [],
                    [],
                    [('sample_a4', 'REF', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    10,
                    'project_d',
                    'family_d1',
                    'WES',
                    123456789,
                    [],
                    [],
                    [
                        ('sample_d1', 'REF', None, None, None),
                        ('sample_d11', 'HOM', None, None, None),
                    ],
                    1,
                    1,
                    0,
                ),
                (
                    3,
                    'project_d',
                    'family_d2',
                    'WES',
                    123456789,
                    [123, 12],
                    [],
                    [('sample_d2', 'REF', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    4,
                    'project_d',
                    'family_d3',
                    'WES',
                    123456789,
                    [1],
                    [],
                    [('sample_d3', 'HET', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    0,
                    'project_c',
                    'family_c1',
                    'WES',
                    123456789,
                    [1],
                    [],
                    [('sample_c7', 'REF', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    3,
                    'project_c',
                    'family_c2',
                    'WES',
                    123456789,
                    [1],
                    [],
                    [('sample_c8', 'REF', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    4,
                    'project_c',
                    'family_c3',
                    'WES',
                    133456789,
                    [1],
                    [],
                    [('sample_c9', 'HOM', None, None, None)],
                    1,
                    1,
                    0,
                ),
                (
                    5,
                    'project_c',
                    'family_c4',
                    'WES',
                    133456789,
                    [1],
                    [],
                    [('sample_c9', 'HOM', None, None, None)],
                    1,
                    1,
                    0,
                ),
            ],
        )
        cursor.execute(
            f"""
            SELECT *
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats_dict`
            """,  # nosec B608
        )
        existing_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            existing_gt_stats,
            [
                (1, 1, 0, 0, 0, 0, 0),
                (2, 0, 2, 0, 0, 1, 0),
                (3, 2, 0, 0, 1, 0, 0),
                (4, 5, 2, 0, 2, 1, 0),
                (5, 2, 0, 0, 1, 0, 0),
            ],
        )
        exchange_tables(
            table_name_builder,
            ClickHouseTable.atomic_entries_update_unpartitioned(),
        )
        cursor.execute(
            f"""
            SELECT *
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats_dict`
            """,  # nosec B608
        )
        new_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            new_gt_stats,
            [
                (1, 1, 0, 0, 0, 0, 0),
                (2, 0, 2, 0, 0, 1, 0),
                (3, 2, 0, 0, 1, 0, 0),
                (4, 5, 2, 0, 2, 1, 0),
                (5, 2, 0, 0, 1, 0, 0),
            ],
        )
        reload_dictionaries(
            table_name_builder,
        )
        cursor.execute(
            f"""
            SELECT *
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats_dict`
            """,  # nosec B608
        )
        new_gt_stats_post_reload = cursor.fetchall()
        self.assertEqual(
            new_gt_stats_post_reload,
            [
                (1, 1, 1, 0, 0, 0, 0),
                (2, 0, 2, 0, 0, 1, 0),
                (3, 2, 0, 0, 1, 0, 0),
                (4, 5, 0, 0, 2, 0, 0),
                (5, 2, 0, 0, 1, 0, 0),
                (10, 2, 0, 0, 1, 0, 0),
            ],
        )

    def test_load_run_entries_snv_indel(self):
        load_run_entries(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
            ['project_d'],
            ['family_d1', 'family_d2'],
        )
        cursor = connections['clickhouse_write'].cursor()
        cursor.execute(
            f"""
           SELECT project_guid, key, sample_type, sum(het_samples), sum(hom_samples)
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/project_gt_stats`
           WHERE project_guid = 'project_d'
           GROUP BY project_guid, key, sample_type
           """,  # nosec B608
        )
        project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            project_gt_stats,
            [
                ('project_d', 10, 'WES', 0, 1),
                ('project_d', 4, 'WES', 1, 0),
                ('project_d', 3, 'WES', 0, 0),
            ],
        )
        cursor.execute(
            f"""
           SELECT *
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats`
           """,  # nosec B608
        )
        gt_stats = cursor.fetchall()
        self.assertCountEqual(
            gt_stats,
            [
                (1, 1, 1, 0, 0, 0, 0),
                (2, 0, 2, 0, 0, 1, 0),
                (3, 2, 0, 0, 1, 0, 0),
                (4, 6, 2, 0, 2, 1, 0),
                (5, 2, 0, 0, 1, 0, 0),
                (10, 4, 0, 0, 2, 0, 0),
            ],
        )
        cursor.execute(
            f"""
           SELECT *
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats_dict`
           """,  # nosec B608
        )
        gt_stats_dict = cursor.fetchall()
        self.assertCountEqual(
            gt_stats_dict,
            [
                (1, 1, 1, 0, 0, 0, 0),
                (2, 0, 2, 0, 0, 1, 0),
                (3, 2, 0, 0, 1, 0, 0),
                (4, 6, 2, 0, 2, 1, 0),
                (5, 2, 0, 0, 1, 0, 0),
                (10, 4, 0, 0, 2, 0, 0),
            ],
        )

    @patch.object(
        ClickhouseReferenceDataset,
        'for_reference_genome_dataset_type',
        return_value=[ClickhouseReferenceDataset.CLINVAR],
    )
    def test_load_run_variants_snv_indel(self, mock_for_reference_genome_dataset_type):
        load_run_variants(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
        )
        cursor = connections['clickhouse_write'].cursor()
        cursor.execute(
            f"""
           SELECT *
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/variants_memory`
           WHERE key > 5
           """,  # nosec B608
        )
        variants_memory = cursor.fetchall()
        self.assertCountEqual(
            variants_memory,
            [
                (10, [], [], []),
                (11, [], [], []),
                (12, [], [], []),
                (13, [], [], []),
                (20, [], [], []),
            ],
        )
        cursor.execute(
            f"""
           SELECT *
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/variants_disk`
           WHERE key > 5
           """,  # nosec B608
        )
        variants_disk = cursor.fetchall()
        self.assertCountEqual(
            variants_disk,
            [
                (20, [], [], []),
                (11, [], [], []),
                (12, [], [], []),
                (13, [], [], []),
            ],
        )
        cursor.execute(
            f"""
                       SELECT key, variantId
                       FROM
                       {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/variants/details`
                       """,  # nosec B608
        )
        variants_details = cursor.fetchall()
        self.assertCountEqual(
            variants_details,
            [
                (1, '1-13-A-C'),
                (2, '2-14-A-T'),
                (3, 'Y-19-A-C'),
                (4, 'M-12-C-G'),
                (7, '7-1234567-AGT-A'),
                (10, '10-987654-G-A'),
            ],
        )

    def test_load_run_sv(self):
        load_run_variants(
            ReferenceGenome.GRCh38,
            DatasetType.SV,
            TEST_RUN_ID,
        )
        cursor = connections['clickhouse_write'].cursor()
        cursor.execute(
            f"""
           SELECT
               key,
               variantId,
               populations,
               predictions,
               sortedGeneConsequences,
               svType,
               svDetail
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SV/variants_memory`
           """,  # nosec B608
        )
        variants_memory = cursor.fetchall()
        no_gnomad_svs = ((0, Decimal(0), 0, 0, 0, ''),)
        expected_variants = [
            (
                727,
                'DRAGEN:LOSS:chr1:413969-451000-3',
                no_gnomad_svs,
                (Decimal('0.103'),),
                [('ENSG00000173662', 'NEAREST_TSS', 'ENST00000331433')],
                'DEL',
                '{}',
            ),
            (
                728,
                'DRAGEN:INS:241:0:0:0:0:0-1',
                (
                    (
                        4,
                        Decimal('0.000032'),
                        125000,
                        4,
                        63042,
                        'gnomAD-SV_v3_BND_chr1_0001f5b7',
                    ),
                ),
                (None,),
                [('ENSG00000173662', 'NEAREST_TSS', 'ENST00000331433')],
                'INS',
                '{}',
            ),
            (
                729,
                'DRAGEN:BND:413:0:1:1:1:0:1-2',
                no_gnomad_svs,
                (None,),
                [('ENSG00000173662', 'INV_SPAN', 'ENST00000331433')],
                'INV',
                '{"flank": {"left": 6553995, "right": 6571024}}',
            ),
            (
                730,
                'DRAGEN:BND:411:0:1:1:1:0:0-2',
                no_gnomad_svs,
                (None,),
                [('ENSG00000173662', 'INTRONIC', 'ENST00000331433')],
                'CPX',
                '{"cpxIntervals": [{"chrom": "1", "start": 6558897, "end": 6559316, "type": "DUP"}], "typeDetail": "dDUP"}',
            ),
            (
                731,
                'DRAGEN:BND:433:0:1:0:0:0:1-4',
                no_gnomad_svs,
                (None,),
                [('ENSG00000173662', 'LOF', 'ENST00000331433')],
                'CTX',
                '{"additionalBreakpoints": [{"chrom": "chr1", "pos": 6565013}, {"chrom": "chr9", "pos": 81330405}]}',
            ),
        ]
        self.assertCountEqual(variants_memory, expected_variants)
        cursor.execute(
            f"""
           SELECT
               key,
               variantId,
               populations,
               predictions,
               sortedGeneConsequences,
               svType,
               svDetail
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SV/variants_disk`
           """,  # nosec B608
        )
        variants_disk = cursor.fetchall()
        self.assertCountEqual(variants_disk, expected_variants)

        load_run_entries(
            ReferenceGenome.GRCh38,
            DatasetType.SV,
            TEST_RUN_ID,
            ['R0115_test_project2'],
            ['family_2_1'],
        )
        cursor.execute(
            f"""
           SELECT
               key,
               project_guid,
               family_guid,
               sample_type,
               xpos,
               xposEnd,
               liftedOverChrom,
               liftedOverPos,
               liftedOverEnd,
               filters,
               calls,
               geneId_ids,
               sign
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SV/entries`
           WHERE key = 727
           """,  # nosec B608
        )
        entries = cursor.fetchall()
        self.assertEqual(
            entries,
            [
                (
                    727,
                    'R0115_test_project2',
                    'family_2_1',
                    'WGS',
                    2030118442,
                    2030118625,
                    '2',
                    30341308,
                    30341491,
                    [],
                    [
                        (
                            'RGP_164_1',
                            'REF',
                            None,
                            None,
                            None,
                            [],
                            None,
                            None,
                            None,
                            None,
                            [],
                            [],
                            None,
                            None,
                        ),
                        (
                            'RGP_164_2',
                            'REF',
                            None,
                            None,
                            None,
                            [],
                            None,
                            None,
                            None,
                            None,
                            [],
                            [],
                            None,
                            None,
                        ),
                        (
                            'RGP_164_3',
                            'HET',
                            None,
                            4,
                            301,
                            [74, 26],
                            6,
                            26,
                            None,
                            None,
                            [0, 2],
                            [0, 2],
                            30118442,
                            30118625,
                        ),
                        (
                            'RGP_164_4',
                            'REF',
                            None,
                            None,
                            None,
                            [],
                            None,
                            None,
                            None,
                            None,
                            [],
                            [],
                            None,
                            None,
                        ),
                    ],
                    [],
                    1,
                ),
            ],
        )
        cursor.execute(
            f"""
           SELECT project_guid, key, sample_type, sum(het_samples), sum(hom_samples)
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SV/project_gt_stats`
           WHERE project_guid = 'R0115_test_project2'
           GROUP BY project_guid, key, sample_type
           """,  # nosec B608
        )
        project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            project_gt_stats,
            [
                ('R0115_test_project2', 727, 'WGS', 1, 0),
                ('R0115_test_project2', 728, 'WGS', 1, 0),
                ('R0115_test_project2', 729, 'WGS', 1, 0),
                ('R0115_test_project2', 730, 'WGS', 2, 0),
                ('R0115_test_project2', 731, 'WGS', 1, 0),
            ],
        )
        cursor.execute(
            f"""
           SELECT *
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SV/gt_stats`
           """,  # nosec B608
        )
        gt_stats = cursor.fetchall()
        expected_gt_stats = [
            (727, 0, 1, 0, 0, 0, 0),
            (728, 0, 1, 0, 0, 0, 0),
            (729, 0, 1, 0, 0, 0, 0),
            (730, 0, 2, 0, 0, 0, 0),
            (731, 0, 1, 0, 0, 0, 0),
        ]
        self.assertCountEqual(gt_stats, expected_gt_stats)
        cursor.execute(
            f"""
           SELECT *
           FROM
           {Env.CLICKHOUSE_DATABASE}.`GRCh38/SV/gt_stats_dict`
           """,  # nosec B608
        )
        gt_stats_dict = cursor.fetchall()
        self.assertCountEqual(gt_stats_dict, expected_gt_stats)

    def test_delete_families(self):
        table_name_builder = TableNameBuilder(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
        )
        cursor = connections['clickhouse_write'].cursor()
        cursor.execute(
            f"""
            SELECT project_guid, sum(het_samples), sum(hom_samples)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/project_gt_stats`
            FINAL
            GROUP BY project_guid
            """,  # nosec B608
        )
        project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            project_gt_stats,
            [('project_a', 2, 3), ('project_c', 0, 2), ('project_b', 1, 2)],
        )
        refresh_materialized_views(
            table_name_builder,
            staging=False,
        )
        cursor.execute(
            f"""
            SELECT sum(ac_wes)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats`
            """,  # nosec B608
        )
        gt_stats = cursor.fetchall()
        self.assertCountEqual(gt_stats, [(12,)])
        delete_family_guids(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
            'project_a',
            ['family_a1', 'family_a2'],
        )
        cursor.execute(
            f"""
            SELECT project_guid, sum(het_samples), sum(hom_samples)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/project_gt_stats`
            FINAL
            GROUP BY project_guid
            """,  # nosec B608
        )
        project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            project_gt_stats,
            [('project_a', 1, 2), ('project_c', 0, 2), ('project_b', 1, 2)],
        )
        cursor.execute(
            f"""
            SELECT sum(ac_wes)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats`
            """,  # nosec B608
        )
        gt_stats = cursor.fetchall()
        self.assertCountEqual(gt_stats, [(10,)])
        cursor.execute(
            f"""
            SELECT sum(ac_wes)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats_dict`
            """,  # nosec B608
        )
        gt_stats_dict = cursor.fetchall()
        self.assertCountEqual(gt_stats_dict, [(10,)])

    def test_rebuild_gt_stats(self):
        table_name_builder = TableNameBuilder(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
        )
        cursor = connections['clickhouse_write'].cursor()
        logged_query(  # DROP the partition from the non-staging entries to as a non-mv-impacting change.
            f"""
            ALTER TABLE {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/entries`
            DROP PARTITION (%(project_guid)s, %(partition_id)s)
            """,  # nosec B608
            {'project_guid': 'project_a', 'partition_id': 0},
        )
        cursor.execute(
            f"""
            SELECT project_guid, sum(het_samples), sum(hom_samples)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/project_gt_stats`
            WHERE project_guid IN ('project_a', 'project_b')
            GROUP BY project_guid
            """,  # nosec B608
        )
        project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            project_gt_stats,
            [('project_a', 2, 3), ('project_b', 1, 2)],
        )
        refresh_materialized_views(
            table_name_builder,
            staging=False,
        )
        cursor.execute(
            f"""
            SELECT sum(ac_wes), sum(ac_wgs)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats`
            """,  # nosec B608
        )
        gt_stats = cursor.fetchall()
        self.assertCountEqual(gt_stats, [(12, 5)])
        rebuild_gt_stats(
            ReferenceGenome.GRCh38,
            DatasetType.SNV_INDEL,
            TEST_RUN_ID,
            ['project_a', 'project_b'],
        )
        cursor.execute(
            f"""
            SELECT project_guid, sum(het_samples), sum(hom_samples)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/project_gt_stats`
            WHERE project_guid IN ('project_a', 'project_b')
            GROUP BY project_guid
            """,  # nosec B608
        )
        project_gt_stats = cursor.fetchall()
        self.assertCountEqual(
            project_gt_stats,
            [('project_b', 1, 2)],
        )
        cursor.execute(
            f"""
            SELECT sum(ac_wes), sum(ac_wgs)
            FROM
            {Env.CLICKHOUSE_DATABASE}.`GRCh38/SNV_INDEL/gt_stats`
            """,  # nosec B608
        )
        gt_stats = cursor.fetchall()
        self.assertCountEqual(gt_stats, [(9, 0)])
