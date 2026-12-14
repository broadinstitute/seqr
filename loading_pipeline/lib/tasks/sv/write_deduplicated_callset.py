import json
import os

import luigi
import luigi.util
import pandas as pd

from loading_pipeline.lib.misc.sv import sv_collapse
from loading_pipeline.lib.paths import runs_path
from loading_pipeline.lib.tasks.base.base_loading_run_params import BaseLoadingRunParams
from loading_pipeline.lib.tasks.base.base_write_parquet_from_vcf import (
    BaseWriteParquetFromVcfTask,
)
from loading_pipeline.lib.tasks.sv.write_combined_vcf import (
    WriteCombinedSvVcf,
)
from loading_pipeline.lib.tasks.write_existing_variants_parquet import (
    WriteExistingVariantsParquetTask,
)

EXISTING_SAMPLE_ID = 'seqr_existing'
SIZED_EVENT_PARAMS = {'pctsize': 0.5, 'pctovl': 0.1, 'refdist': 20000}
UNSIZED_EVENT_PARAMS = {'refdist': 2000}
TRUVARI_PARAMS = {
    'DEL': SIZED_EVENT_PARAMS,
    'DUP': SIZED_EVENT_PARAMS,
    'INV': SIZED_EVENT_PARAMS,
    'INS': {'pctsize': 0.5, 'refdist': 100},
    'BND': UNSIZED_EVENT_PARAMS,
    'CTX': UNSIZED_EVENT_PARAMS,
    'CPX': {**UNSIZED_EVENT_PARAMS, 'pctsize': 0.5},
}


@luigi.util.inherits(BaseLoadingRunParams)
class WriteDeduplicatedSvParquetTask(BaseWriteParquetFromVcfTask):
    def complete(self) -> bool:
        if not super().complete():
            return False

        # Ensure input VCF has the correct samples for the current run
        return self.requires()[0].complete()

    def requires(self) -> list[luigi.Task]:
        return [
            self.clone(WriteCombinedSvVcf),
            self.clone(WriteExistingVariantsParquetTask),
        ]

    def output_dir(self) -> str:
        return os.path.join(
            runs_path(
                self.reference_genome,
                self.dataset_type,
            ),
            self.run_id,
            'deduplicated.parquet',
        )

    def create_data_frame(self) -> pd.DataFrame:
        sv_input = self.input()[0][0]
        header_line = self.find_vcf_header_line(sv_input, '#CHROM')
        samples = set(header_line.split('FORMAT', 1)[-1].strip().split())
        sv_df = self.import_vcf(sv_input)
        sv_df['sample_id'] = sv_df.apply(
            lambda row: next(
                sample
                for sample in samples
                if '1' in row[sample].split(':')[row['FORMAT'].split(':').index('GT')]
            ),
            axis=1,
        )

        existing_variants_df = self._load_existing_variants_df()
        df = pd.concat([sv_df, existing_variants_df], ignore_index=True)
        df = sv_collapse(df, TRUVARI_PARAMS, one_call_per='sample_id')

        df.attrs['max_key'] = (
            int(existing_variants_df['key_'].max()) if len(existing_variants_df) else 0
        )
        return df[df['cluster_id'].notna() | (df['sample_id'] != EXISTING_SAMPLE_ID)]

    def _load_existing_variants_df(self) -> pd.DataFrame:
        parquet = self.input()[1]
        parquet.format = luigi.format.Nop
        with parquet.open() as f:
            df = pd.read_parquet(f)

        df['sample_id'] = EXISTING_SAMPLE_ID
        df['QUAL'] = 0
        df['SVTYPE'] = df['svType'].str.decode('utf-8')
        df['ID'] = df['variant_id']
        df['#CHROM'], df['POS'] = self._chrom_pos(df['xpos'])
        df['CHR2'], df['END'] = self._chrom_pos(df['xpos_end'])
        has_cipos = df['cipos'].notna()
        df.loc[has_cipos, 'CIPOS'] = '0,' + df.loc[has_cipos, 'cipos'].astype(str)
        has_ciend = df['ciend'].notna()
        df.loc[has_ciend, 'CIEND'] = '0,' + df.loc[has_ciend, 'ciend'].astype(str)

        sv_detail = df.pop('svDetail').map(json.loads, na_action='ignore')
        df['SVLEN'] = sv_detail.str['svLen']
        df['LEFT_SVINSLEN'] = sv_detail.str['leftInsLen']
        df['RIGHT_SVINSLEN'] = sv_detail.str['rightInsLen']
        df['CPX_TYPE'] = sv_detail.str['typeDetail']
        is_cpx_or_ctx = df['SVTYPE'].isin(['CPX', 'CTX'])
        df.loc[is_cpx_or_ctx, 'END2'] = df.loc[is_cpx_or_ctx, 'END']
        self._assign_cpx_interval_positions(
            df,
            sv_detail[df['CPX_TYPE'].isin(['dDUP', 'dDUP_iDEL'])].str['cpxIntervals'],
        )
        breakpoints = sv_detail.str['additionalBreakpoints']
        df.loc[breakpoints.index, 'POS2'] = (
            breakpoints.str[0].str['pos'].fillna(df['POS2'])
        )
        df.loc[breakpoints.index, 'END'] = (
            breakpoints.str[1].str['pos'].fillna(df['END'])
        )

        return df

    @staticmethod
    def _assign_cpx_interval_positions(df, cpx_intervals):
        intervals = cpx_intervals.explode().dropna()
        starts = intervals.str['start']
        ends = intervals.str['end']
        is_unique = (
            ~pd.DataFrame(
                {'variant': intervals.index, 'start': starts, 'end': ends},
            )
            .duplicated()
            .to_numpy()
        )
        intervals = intervals[is_unique]
        starts = starts[is_unique]
        ends = ends[is_unique]
        pos = df.loc[intervals.index, 'POS']
        end2 = df.loc[intervals.index, 'END2']
        pos_dist = (starts - pos).abs().clip(upper=(ends - pos).abs())
        end2_dist = (starts - end2).abs().clip(upper=(ends - end2).abs())
        is_pos_side = (pos_dist < end2_dist) | (
            (pos_dist == end2_dist) & (intervals.str['type'] != 'DEL')
        )
        far_from_pos = starts.where((starts - pos).abs() > (ends - pos).abs(), ends)
        far_from_end2 = starts.where((starts - end2).abs() > (ends - end2).abs(), ends)
        df['POS2'] = far_from_pos[is_pos_side]
        df['END'] = far_from_end2[~is_pos_side].combine_first(df['END'])
        df.loc[intervals.index, 'POS2'] = df['POS2'].fillna(df['POS'])

    @staticmethod
    def _chrom_pos(xpos: pd.Series) -> tuple[pd.Series, pd.Series]:
        chrom = (xpos // 1_000_000_000).astype(str).replace({'23': 'X', '24': 'Y'})
        pos = xpos % 1_000_000_000
        return 'chr' + chrom, pos
