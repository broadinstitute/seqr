import unittest

import pandas as pd

from loading_pipeline.lib.misc.sv import (
    BREAKEND_EXON,
    COPY_GAIN,
    DUP_PARTIAL,
    INT_EXON_DUP,
    INTRONIC,
    INV_SPAN,
    LOF,
    NEAREST_TSS,
    PARTIAL_EXON_DUP,
    PROMOTER,
    TSS_DUP,
    UTR,
    annotate_gene_consequences,
)

GENCODE_ROWS = [
    {
        'contig': 'chr1',
        'start': 100,
        'end': 1000,
        'strand': '+',
        'feature_type': 'transcript',
        'transcriptId': 'EMMA1-201',
        'geneId': 'EMMA1',
    },
    {
        'contig': 'chr1',
        'start': 300,
        'end': 400,
        'strand': '+',
        'feature_type': 'CDS',
        'transcriptId': 'EMMA1-201',
        'geneId': 'EMMA1',
    },
    {
        'contig': 'chr1',
        'start': 500,
        'end': 600,
        'strand': '+',
        'feature_type': 'CDS',
        'transcriptId': 'EMMA1-201',
        'geneId': 'EMMA1',
    },
    {
        'contig': 'chr1',
        'start': 100,
        'end': 200,
        'strand': '+',
        'feature_type': 'UTR',
        'transcriptId': 'EMMA1-201',
        'geneId': 'EMMA1',
    },
    {
        'contig': 'chr1',
        'start': 700,
        'end': 800,
        'strand': '+',
        'feature_type': 'UTR',
        'transcriptId': 'EMMA1-201',
        'geneId': 'EMMA1',
    },
    {
        'contig': 'chr1',
        'start': 900,
        'end': 1000,
        'strand': '+',
        'feature_type': 'UTR',
        'transcriptId': 'EMMA1-201',
        'geneId': 'EMMA1',
    },
    {
        'contig': 'chr1',
        'start': 2100,
        'end': 3000,
        'strand': '-',
        'feature_type': 'transcript',
        'transcriptId': 'EMMA2-201',
        'geneId': 'EMMA2',
    },
    {
        'contig': 'chr1',
        'start': 2500,
        'end': 2600,
        'strand': '-',
        'feature_type': 'CDS',
        'transcriptId': 'EMMA2-201',
        'geneId': 'EMMA2',
    },
    {
        'contig': 'chr1',
        'start': 2300,
        'end': 2400,
        'strand': '-',
        'feature_type': 'CDS',
        'transcriptId': 'EMMA2-201',
        'geneId': 'EMMA2',
    },
    {
        'contig': 'chr1',
        'start': 2900,
        'end': 3000,
        'strand': '-',
        'feature_type': 'UTR',
        'transcriptId': 'EMMA2-201',
        'geneId': 'EMMA2',
    },
    {
        'contig': 'chr1',
        'start': 2700,
        'end': 2800,
        'strand': '-',
        'feature_type': 'UTR',
        'transcriptId': 'EMMA2-201',
        'geneId': 'EMMA2',
    },
    {
        'contig': 'chr1',
        'start': 2100,
        'end': 2200,
        'strand': '-',
        'feature_type': 'UTR',
        'transcriptId': 'EMMA2-201',
        'geneId': 'EMMA2',
    },
    {
        'contig': 'chr1',
        'start': 2100,
        'end': 3500,
        'strand': '-',
        'feature_type': 'transcript',
        'transcriptId': 'EMMA2-202',
        'geneId': 'EMMA2',
    },
    {
        'contig': 'chr3',
        'start': 15000,
        'end': 15100,
        'strand': '+',
        'feature_type': 'transcript',
        'transcriptId': 'TBX30-201',
        'geneId': 'TBX30',
    },
    {
        'contig': 'chr3',
        'start': 20000,
        'end': 20100,
        'strand': '+',
        'feature_type': 'transcript',
        'transcriptId': 'TBX31-201',
        'geneId': 'TBX31',
    },
]


def _consequence(major_consequence, gene='EMMA1', transcript='201'):
    return {
        'geneId': gene,
        'transcriptId': f'{gene}-{transcript}',
        'majorConsequence': major_consequence,
    }


class AnnotateGeneConsequencesTest(unittest.TestCase):
    def _test_expected_consequences(
        self,
        expected,
        sv_type,
        input_overrides=None,
        **input_fields,
    ):
        df = pd.DataFrame.from_dict(
            {
                f'{sv_type}_{start}_{end}': {
                    'SVTYPE': sv_type,
                    '#CHROM': 'chr1',
                    'POS': start,
                    'END': end,
                    'svDetail': {},
                    'CHR2': None,
                    'POS2': None,
                    'END2': None,
                    'SVLEN': end - start,
                    **input_fields,
                    **(input_overrides or {}).get((start, end), {}),
                }
                for start, end in expected
            },
            orient='index',
        )
        consequences = annotate_gene_consequences(df, pd.DataFrame(GENCODE_ROWS))
        self.assertEqual(
            consequences.to_dict(),
            {
                f'{sv_type}_{start}_{end}': [
                    _consequence(*csqs) for csqs in expected_consequences
                ]
                for (start, end), expected_consequences in expected.items()
            },
        )

    def test_deletions(self):
        self._test_expected_consequences(
            {
                (350, 550): [(LOF,)],
                (320, 360): [(LOF,)],
                (550, 750): [(LOF,)],
                (450, 650): [(LOF,)],
                (250, 850): [(LOF,)],
                (150, 450): [(LOF,)],
                (250, 350): [(LOF,)],
                (350, 650): [(LOF,)],
                (150, 250): [(UTR,)],
                (650, 850): [(UTR,)],
                (150, 750): [(LOF,)],
                (220, 280): [(INTRONIC,)],
                (750, 950): [(UTR,)],
                (50, 150): [(LOF,)],
                (50, 250): [(LOF,)],
                (50, 550): [(LOF,)],
                (50, 450): [(LOF,)],
                (950, 1500): [(UTR,)],
                (650, 950): [(UTR,)],
                (50, 2000): [(LOF,)],
                (750, 790): [(UTR,)],
                (350, 1200): [(LOF,)],
                (450, 1300): [(LOF,)],
                (5000, 6000): [(NEAREST_TSS, 'EMMA2', '202')],
                (1500, 1600): [(NEAREST_TSS, 'EMMA2')],
                (10500, 11000): [(NEAREST_TSS, 'TBX30')],
            },
            'DEL',
            input_overrides={(10500, 11000): {'#CHROM': 'chr3', 'CHR2': 'chr1'}},
        )

        df = pd.DataFrame.from_dict(
            {
                'DEL_contig_without_tss': {
                    'SVTYPE': 'DEL',
                    '#CHROM': 'chr4',
                    'POS': 900,
                    'END': 4000,
                    'svDetail': {},
                    'CHR2': None,
                    'POS2': None,
                    'END2': None,
                    'SVLEN': 3100,
                },
            },
            orient='index',
        )
        consequences = annotate_gene_consequences(df, pd.DataFrame(GENCODE_ROWS))
        self.assertEqual(consequences.to_dict(), {})

    def test_duplications(self):
        self._test_expected_consequences(
            {
                (350, 550): [(LOF,)],
                (320, 360): [(LOF,)],
                (550, 750): [(LOF,)],
                (450, 650): [(INT_EXON_DUP,)],
                (250, 850): [(INT_EXON_DUP,)],
                (150, 450): [(INT_EXON_DUP,)],
                (250, 350): [(PARTIAL_EXON_DUP,)],
                (350, 650): [(PARTIAL_EXON_DUP,)],
                (150, 250): [(UTR,)],
                (650, 850): [(UTR,)],
                (150, 750): [(INT_EXON_DUP,)],
                (220, 280): [(INTRONIC,)],
                (750, 950): [(UTR,)],
                (50, 150): [(TSS_DUP,)],
                (50, 250): [(TSS_DUP,)],
                (50, 550): [(TSS_DUP,)],
                (950, 1500): [(DUP_PARTIAL,)],
                (650, 950): [(UTR,)],
                (50, 2000): [(COPY_GAIN,)],
                (750, 790): [(UTR,)],
                (350, 1200): [(DUP_PARTIAL,)],
                (450, 1300): [(DUP_PARTIAL,)],
                (2000, 2200): [(DUP_PARTIAL, 'EMMA2'), (DUP_PARTIAL, 'EMMA2', '202')],
                (3100, 3300): [(PROMOTER, 'EMMA2'), (INTRONIC, 'EMMA2', '202')],
                (2950, 3000): [(TSS_DUP, 'EMMA2'), (INTRONIC, 'EMMA2', '202')],
                (300, 400): [(INT_EXON_DUP,)],
                (300, 350): [(LOF,)],
            },
            'DUP',
        )

    def test_inversions(self):
        self._test_expected_consequences(
            {
                (350, 550): [(LOF,)],
                (320, 360): [(LOF,)],
                (550, 750): [(LOF,)],
                (450, 650): [(LOF,)],
                (250, 850): [(LOF,)],
                (150, 450): [(LOF,)],
                (250, 350): [(LOF,)],
                (350, 650): [(LOF,)],
                (150, 250): [(UTR,)],
                (650, 850): [(UTR,)],
                (150, 750): [(LOF,)],
                (220, 280): [(INTRONIC,)],
                (750, 950): [(UTR,)],
                (50, 150): [(LOF,)],
                (50, 250): [(LOF,)],
                (50, 550): [(LOF,)],
                (950, 1500): [(UTR,)],
                (650, 950): [(UTR,)],
                (50, 2000): [(INV_SPAN,)],
                (750, 790): [(UTR,)],
                (350, 1200): [(LOF,)],
                (450, 1300): [(LOF,)],
                (1100, 1700): [(NEAREST_TSS,)],
            },
            'INV',
        )

    def test_insertions(self):
        self._test_expected_consequences(
            {
                (150, 151): [(UTR,)],
                (250, 251): [(INTRONIC,)],
                (350, 351): [(LOF,)],
                (600, 601): [(LOF,)],
                (100, 101): [(UTR,)],
                (1300, 1800): [(NEAREST_TSS,)],
            },
            'INS',
            input_overrides={
                (1300, 1800): {'SVLEN': 42},
            },
        )

    def test_breakends(self):
        expected = {
            (150, 150): [(UTR,)],
            (250, 250): [(INTRONIC,)],
            (350, 350): [(BREAKEND_EXON,)],
            (99, 99): [(PROMOTER,)],
            (3001, 3001): [(PROMOTER, 'EMMA2'), (INTRONIC, 'EMMA2', '202')],
            (4000, 4000): [(PROMOTER, 'EMMA2'), (PROMOTER, 'EMMA2', '202')],
            (4001, 4001): [(PROMOTER, 'EMMA2', '202')],
            (600, 600): [(BREAKEND_EXON,)],
            (100, 100): [(UTR,)],
            (1500, 1500): [(BREAKEND_EXON, 'EMMA2'), (INTRONIC, 'EMMA2', '202')],
            (500, 500): [(INTRONIC,)],
            (30, 30): [(PROMOTER,), (PROMOTER, 'EMMA2'), (INTRONIC, 'EMMA2', '202')],
            (550, 550): [(BREAKEND_EXON,), (INTRONIC, 'TBX30')],
            (520, 520): [(BREAKEND_EXON,), (INTRONIC,)],
            (1400, 1400): [(NEAREST_TSS, 'EMMA2', '202'), (NEAREST_TSS,)],
            (1600, 1600): [(NEAREST_TSS, 'EMMA2')],
        }
        self._test_expected_consequences(
            expected,
            'BND',
            input_overrides={
                **{(pos, end): {'END': pos} for pos, end in list(expected)[:7]},
                (1500, 1500): {'END': 2500},
                (500, 500): {
                    '#CHROM': 'chr2',
                    'CHR2': 'chr1',
                    'END': 250,
                    'SVLEN': 1000,
                },
                (30, 30): {'END': 3030},
                (550, 550): {'CHR2': 'chr3', 'END': 15050},
                (520, 520): {'END': 250},
                (1400, 1400): {'END': 4600},
            },
            CHR2='chr1',
            SVLEN=-1,
        )

    def test_translocations(self):
        breakpoints = {
            **{
                (position, position + length): {
                    '#CHROM': 'chr1',
                    'POS2': position + 1,
                    'CHR2': 'chr2',
                    'END': position + length,
                    'END2': position + length + 3,
                }
                for position in [150, 250, 350, 600, 100]
                for length in [0, 1]
            },
            (99, 100): {
                '#CHROM': 'chr1',
                'POS2': 100,
                'CHR2': 'chr2',
                'END': 100,
                'END2': 103,
            },
            (1000, 1001): {
                '#CHROM': 'chr1',
                'POS2': 1001,
                'CHR2': 'chr2',
                'END': 1001,
                'END2': 1004,
            },
            (5000, 5000): {
                '#CHROM': 'chr2',
                'POS2': 5001,
                'CHR2': 'chr1',
                'END': 2103,
                'END2': 2100,
            },
            (6000, 6000): {
                '#CHROM': 'chr2',
                'POS2': 6001,
                'CHR2': 'chr1',
                'END': 2997,
                'END2': 3000,
            },
            (700, 700): {
                '#CHROM': 'chr1',
                'POS2': 701,
                'CHR2': 'chr3',
                'END': 15047,
                'END2': 15050,
            },
            (12000, 12000): {
                '#CHROM': 'chr3',
                'POS2': 12001,
                'CHR2': 'chr1',
                'END': 10003,
                'END2': 10000,
            },
        }
        self._test_expected_consequences(
            {
                **{
                    (position, position + length): [(LOF,)]
                    for position in [150, 250, 350, 600, 100]
                    for length in [0, 1]
                },
                (99, 100): [(LOF,)],
                (1000, 1001): [(LOF,)],
                (5000, 5000): [(LOF, 'EMMA2'), (LOF, 'EMMA2', '202')],
                (6000, 6000): [(LOF, 'EMMA2'), (LOF, 'EMMA2', '202')],
                (700, 700): [(LOF,), (LOF, 'TBX30')],
                (12000, 12000): [(NEAREST_TSS, 'TBX30'), (NEAREST_TSS, 'EMMA2', '202')],
            },
            'CTX',
            input_overrides={
                key: {
                    **fields,
                    'svDetail': {
                        'additionalBreakpoints': [
                            {'chrom': fields['#CHROM'], 'pos': fields['POS2']},
                            {'chrom': fields['CHR2'], 'pos': fields['END']},
                        ],
                    },
                }
                for key, fields in breakpoints.items()
            },
            SVLEN=-1,
        )

    def test_complex_variants(self):
        self._test_expected_consequences(
            {
                (1100, 450): [(NEAREST_TSS,)],
                (1101, 1102): [(NEAREST_TSS,)],
                (1200, 450): [(NEAREST_TSS,)],
                (10, 2000): [
                    (COPY_GAIN, 'EMMA2'),
                    (COPY_GAIN, 'EMMA2', '202'),
                    (PROMOTER,),
                ],
            },
            'CPX',
            input_overrides={
                (1100, 450): {
                    'svDetail': {
                        'typeDetail': 'dDUP',
                        'cpxIntervals': [
                            {'chrom': '1', 'start': 450, 'end': 1000, 'type': 'DUP'},
                        ],
                    },
                    'SVLEN': 550,
                    'CHR2': 'chr1',
                    'POS2': 1101,
                    'END2': 1000,
                },
                (1101, 1102): {
                    'svDetail': {
                        'typeDetail': 'dDUP_iDEL',
                        'cpxIntervals': [
                            {'chrom': '1', 'start': 10, 'end': 60, 'type': 'DUP'},
                            {'chrom': '1', 'start': 1100, 'end': 1700, 'type': 'DEL'},
                        ],
                    },
                    'SVLEN': 700,
                },
                (1200, 450): {
                    'svDetail': {
                        'typeDetail': 'dDUP',
                        'cpxIntervals': [
                            {'chrom': '1', 'start': 450, 'end': 1000, 'type': 'DUP'},
                        ],
                    },
                    'SVLEN': 550,
                    'CHR2': 'chr1',
                    'POS2': 1201,
                    'END2': 1000,
                },
                (10, 2000): {
                    'svDetail': {
                        'typeDetail': 'dDUP',
                        'cpxIntervals': [
                            {'chrom': '1', 'start': 2000, 'end': 3500, 'type': 'DUP'},
                        ],
                    },
                    'SVLEN': 1500,
                    'CHR2': 'chr1',
                    'POS2': 11,
                    'END2': 3500,
                },
            },
        )
