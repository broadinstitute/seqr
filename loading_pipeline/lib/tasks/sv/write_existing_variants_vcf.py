from typing import ClassVar

import luigi
import luigi.format
import luigi.util
import pandas as pd

from loading_pipeline.lib.paths import existing_variants_parquet_path
from loading_pipeline.lib.tasks.base.base_loading_run_params import (
    BaseLoadingRunParams,
)
from loading_pipeline.lib.tasks.base.base_vcf import (
    BaseVCFTask,
)
from loading_pipeline.lib.tasks.write_existing_variants_parquet import (
    WriteExistingVariantsParquetTask,
)


@luigi.util.inherits(BaseLoadingRunParams)
class WriteExistingVariantsVcfTask(BaseVCFTask):
    OUTPUT_COMMAND_ARGS: ClassVar[list[str]] = ['view']

    INFO_FIELDS: ClassVar[dict[str, tuple[str, str]]] = {
        'CHR2': ('1', 'String'),
        'END': ('1', 'Integer'),
        'SVLEN': ('1', 'Integer'),
        'SVTYPE': ('1', 'String'),
    }

    FORMAT_FIELDS: ClassVar[dict[str, tuple[str, str]]] = {
        'GT': ('1', 'String'),
    }

    def vcf_path(self) -> str:
        return existing_variants_parquet_path(
            self.reference_genome,
            self.dataset_type,
            self.run_id,
        ).replace('.parquet', '.vcf.gz')

    def requires(self) -> list[luigi.Task]:
        return [self.clone(WriteExistingVariantsParquetTask)]

    def prepare_vcf_inputs(self) -> list[luigi.LocalTarget]:
        parquet = self.input()[0]
        parquet.format = luigi.format.Nop
        with parquet.open() as f:
            df = pd.read_parquet(f)

        df['SVTYPE'] = df['svType'].str.decode('utf-8')
        df['#CHROM'], df['POS'] = self._chrom_pos(df['xpos'])
        df['CHR2'], df['END'] = self._chrom_pos(df['xpos_end'])
        df['SVLEN'] = (df['END'] - df['POS']).astype(str)
        df['END'] = df['END'].astype(str)
        # TODO still used? other fields for export?
        df['CHR2'] = df['CHR2'].mask(df['CHR2'] == df['#CHROM'])
        df['ID'] = df['variant_id']
        df['REF'] = 'N'
        df['ALT'] = '<' + df['SVTYPE'] + '>'
        df['QUAL'] = '.'
        df['FILTER'] = '.'
        df['FORMAT'] = 'GT'
        df['seqr_existing'] = '1/1'
        df = df.sort_values(['#CHROM', 'POS'])

        max_key = df['key_'].max() if len(df) else 0
        vcf_target = self.export_vcf(df, ['seqr_existing'], [f'##maxKey={max_key}'])
        return [vcf_target]

    @staticmethod
    def _chrom_pos(xpos: pd.Series) -> tuple[pd.Series, pd.Series]:
        chrom = (xpos // 1_000_000_000).astype(str).replace({'23': 'X', '24': 'Y'})
        pos = xpos % 1_000_000_000
        return 'chr' + chrom, pos
