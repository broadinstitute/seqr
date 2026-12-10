import json

import luigi
import luigi.util
import pandas as pd

from loading_pipeline.lib.annotations.enums import (
    SV_TYPES,
)
from loading_pipeline.lib.misc.sv import (
    annotate_gene_consequences,
    match_gnomad_af,
    run_strvctvre,
)
from loading_pipeline.lib.paths import (
    new_variants_parquet_path,
)
from loading_pipeline.lib.reference_datasets.reference_dataset import ReferenceDataset
from loading_pipeline.lib.tasks.base.base_loading_run_params import (
    BaseLoadingRunParams,
)
from loading_pipeline.lib.tasks.base.base_write_parquet_from_vcf import (
    BaseWriteParquetFromVcfTask,
)
from loading_pipeline.lib.tasks.reference_data.updated_reference_dataset_parquet import (
    UpdatedReferenceDatasetParquetNoHailTask,
)
from loading_pipeline.lib.tasks.sv.write_deduplicated_callset import (
    WriteDeduplicatedSvParquetTask,
)


@luigi.util.inherits(BaseLoadingRunParams)
class WriteNewSvVariantsParquetTask(BaseWriteParquetFromVcfTask):
    attempt_id = luigi.IntParameter()

    def output_dir(self) -> str:
        return new_variants_parquet_path(
            self.reference_genome,
            self.dataset_type,
            self.run_id,
        )

    def requires(self) -> list[luigi.Task]:
        return [
            self.clone(WriteDeduplicatedSvParquetTask),
            self.clone(
                UpdatedReferenceDatasetParquetNoHailTask,
                reference_dataset=ReferenceDataset.gencode_transcripts,
                attempt_id=self.attempt_id,
            ),
            self.clone(
                UpdatedReferenceDatasetParquetNoHailTask,
                reference_dataset=ReferenceDataset.gnomad_svs,
                attempt_id=self.attempt_id,
            ),
            self.clone(
                UpdatedReferenceDatasetParquetNoHailTask,
                reference_dataset=ReferenceDataset.strvctre_phylop,
                attempt_id=self.attempt_id,
            ),
        ]

    def localize_inputs(self):
        pass

    def create_data_frame(self) -> pd.DataFrame:
        df = self._read_parquet(self.input()[0])
        original_columns = df.columns

        # Identify new variants.
        existing_cluster_ids = df.loc[
            df['sample_id'].eq('seqr_existing'),
            'cluster_id',
        ].dropna()
        df = df[df['cluster_id'].isna() | ~df['cluster_id'].isin(existing_cluster_ids)]

        # Annotate gene consequences
        invalid_sv_types = df['SVTYPE'][~df['SVTYPE'].isin(SV_TYPES)]
        if not invalid_sv_types.empty:
            msg = f'Unexpected enum value: {invalid_sv_types.iloc[0]}'
            raise ValueError(msg)

        df['svDetail'] = None
        is_insertion = df['SVTYPE'] == 'INS'
        is_sized = df['SVLEN'].notna()
        df.loc[is_insertion & is_sized, 'svDetail'] = df.loc[
            is_insertion & is_sized,
            'SVLEN',
        ].map(
            lambda svlen: {'svLen': int(svlen)},
        )
        if 'LEFT_SVINSLEN' in df:
            has_inslen = is_insertion & ~is_sized & df['LEFT_SVINSLEN'].notna()
            df.loc[has_inslen, 'svDetail'] = df.loc[has_inslen, 'LEFT_SVINSLEN'].map(
                lambda svlen: {'leftInsLen': int(svlen)},
            )
        if 'RIGHT_SVINSLEN' in df:
            has_inslen = is_insertion & ~is_sized & df['RIGHT_SVINSLEN'].notna()
            df.loc[has_inslen, 'svDetail'] = df[has_inslen].apply(
                lambda row: (row['svDetail'] or {})
                | {'rightInsLen': int(row['RIGHT_SVINSLEN'])},
                axis=1,
            )
        if 'CPX_TYPE' in df:
            is_cpx = df['CPX_TYPE'].notna()
            df.loc[is_cpx, 'svDetail'] = df[is_cpx].apply(
                lambda row: {
                    'cpxIntervals': self._cpx_intervals(row),
                    'typeDetail': row['CPX_TYPE'].split('__')[0],
                    'svLen': row['SVLEN'],
                },
                axis=1,
            )
        if 'POS2' in df:
            is_translocaton = df['SVTYPE'] == 'CTX'
            df.loc[is_translocaton, 'svDetail'] = df[is_translocaton].apply(
                lambda row: {
                    'additionalBreakpoints': [
                        {'chrom': row['#CHROM'], 'pos': int(row['POS2'])},
                        {'chrom': row['CHR2'], 'pos': int(row['END'])},
                    ],
                },
                axis=1,
            )

            is_inversion = df['SVTYPE'] == 'INV'
            df.loc[is_inversion, 'svDetail'] = df[is_inversion].apply(
                lambda row: {
                    'flank': {
                        'left': int(row['POS2']),
                        'right': int(row['END2']),
                    },
                },
                axis=1,
            )

        gencode_df = self._read_parquet(self.input()[1])
        consequences_by_variant = annotate_gene_consequences(df, gencode_df)
        df['sortedGeneConsequences'] = [
            consequences_by_variant.get(variant, []) for variant in df.index
        ]

        # Add gnomad frequency
        gnomad_df = self._read_parquet(self.input()[2])
        gnomad_lookup = match_gnomad_af(df, gnomad_df)
        df['populations'] = df['ID'].map(
            lambda vid: {'gnomad_svs': gnomad_lookup.get(vid)},
        )

        # Add StrVCTVRE
        with self._open_parquet(self.input()[3]) as f:
            strvctvre = run_strvctvre(df, f)
        df['predictions'] = df.index.map(lambda vid: {'strvctvre': strvctvre.get(vid)})

        # Add serial integer index
        max_key_line = self.find_vcf_header_line(self.input()[0][0], '##maxKey')
        curr_max_key = int(max_key_line.removeprefix('##maxKey=').strip())
        df['key'] = range(curr_max_key + 1, curr_max_key + 1 + len(df))

        df['svDetail'] = df['svDetail'].map(lambda detail: json.dumps(detail or {}))
        added_columns = df.columns.difference(original_columns)
        id_cols = ['key', 'ID']
        rename_cols = {'ID': 'variantId', 'SVTYPE': 'svType'}
        cols = sorted({*added_columns, *rename_cols} - set(id_cols))
        return df[[*id_cols, *cols]].rename(columns=rename_cols)

    @staticmethod
    def _open_parquet(input_target: luigi.Target):
        input_target.format = luigi.format.Nop
        return input_target.open()

    @classmethod
    def _read_parquet(cls, input_target: luigi.Target, **kwargs) -> pd.DataFrame:
        with cls._open_parquet(input_target) as f:
            return pd.read_parquet(f, **kwargs)

    @staticmethod
    def _cpx_intervals(row):
        chrom = row['#CHROM'].removeprefix('chr')
        chr2 = row['CHR2'].removeprefix('chr')
        pos2 = int(row['POS2'])
        end = int(row['END'])
        end2 = int(row['END2'])
        return {
            'dDUP__POS': [
                {'chrom': chrom, 'start': pos2, 'end': row['POS'], 'type': 'DUP'},
            ],
            'dDUP__END': [
                {'chrom': chr2, 'start': end, 'end': end2, 'type': 'DUP'},
            ],
            'dDUP__END_INVERTED': [
                {'chrom': chr2, 'start': end2, 'end': end, 'type': 'DUP'},
            ],
            'dDUP_iDEL__POS': [
                {'chrom': chrom, 'start': pos2, 'end': row['POS'], 'type': 'DUP'},
                {'chrom': chr2, 'start': end2, 'end': end, 'type': 'DEL'},
            ],
            'dDUP_iDEL__POS_INVERTED': [
                {'chrom': chrom, 'start': pos2, 'end': row['POS'], 'type': 'DUP'},
                {'chrom': chr2, 'start': end, 'end': end2, 'type': 'DEL'},
            ],
            'dDUP_iDEL__END': [
                {'chrom': chr2, 'start': end, 'end': end2, 'type': 'DUP'},
                {'chrom': chrom, 'start': row['POS'], 'end': pos2, 'type': 'DEL'},
            ],
            'dDUP_iDEL__END_INVERTED': [
                {'chrom': chr2, 'start': end2, 'end': end, 'type': 'DUP'},
                {'chrom': chrom, 'start': row['POS'], 'end': pos2, 'type': 'DEL'},
            ],
        }[row['CPX_TYPE']]
