import os
from typing import ClassVar

import luigi
import luigi.util
import pandas as pd

from loading_pipeline.lib.misc.sv import sv_collapse
from loading_pipeline.lib.paths import runs_path
from loading_pipeline.lib.tasks.base.base_loading_run_params import BaseLoadingRunParams
from loading_pipeline.lib.tasks.base.base_vcf import BaseVCFTask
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
class WriteDeduplicatedSvVcfTask(BaseVCFTask):
    OUTPUT_COMMAND_ARGS: ClassVar[list[str]] = ['concat', '-a']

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
        existing_variants_df = self._load_existing_variants_df()
        df = pd.concat([sv_df, existing_variants_df], ignore_index=True)

        df['sample_id'] = df.apply(
            lambda row: next(
                sample
                for sample in [EXISTING_SAMPLE_ID, *samples]
                if '1' in row[sample].split(':')[row['FORMAT'].split(':').index('GT')]
            ),
            axis=1,
        )
        df = sv_collapse(df, TRUVARI_PARAMS, one_call_per='sample_id')
        df = df[df['cluster_id'].notna() | (df['sample_id'] != EXISTING_SAMPLE_ID)]

        return df

    def _load_existing_variants_df(self) -> pd.DataFrame:
        parquet = self.input()[1]
        parquet.format = luigi.format.Nop
        with parquet.open() as f:
            df = pd.read_parquet(f)

        df['SVTYPE'] = df['svType'].str.decode('utf-8')
        df['#CHROM'], df['POS'] = self._chrom_pos(df['xpos'])
        df['CHR2'], df['END'] = self._chrom_pos(df['xpos_end'])
        df['CHR2'] = df['CHR2'].mask(df['CHR2'] == df['#CHROM'])
        df['ID'] = df['variant_id']
        df['QUAL'] = 0
        df['FORMAT'] = 'GT'
        df[EXISTING_SAMPLE_ID] = '1/1'

        return df

    @staticmethod
    def _chrom_pos(xpos: pd.Series) -> tuple[pd.Series, pd.Series]:
        chrom = (xpos // 1_000_000_000).astype(str).replace({'23': 'X', '24': 'Y'})
        pos = xpos % 1_000_000_000
        return 'chr' + chrom, pos
