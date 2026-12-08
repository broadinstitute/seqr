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
from loading_pipeline.lib.tasks.sv.write_existing_variants_vcf import (
    WriteExistingVariantsVcfTask,
)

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
            self.clone(WriteExistingVariantsVcfTask),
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
        for target in self.input()[1]:  # TODO remove once switch to existing parquet instead of VCF
            target.localize()

        existing_header = luigi.LocalTarget(is_tmp=True)
        self.run_bcftools(['view', '-h'], existing_header, self.input()[1][:1])

        metadata_header = luigi.LocalTarget(is_tmp=True)
        self.run_bcftools(['view', '-h', '-G'], metadata_header, self.input()[0][:1])

        samples_header = luigi.LocalTarget(is_tmp=True)
        self.run_bcftools(['view', '-h'], samples_header, self.input()[0][:1])

        header_target = luigi.LocalTarget(is_tmp=True)
        self.run_bcftools(
            ['merge', '--print-header'],
            header_target,
            [metadata_header, existing_header, samples_header],
            output_type='v',
        )

        existing_merged_target = luigi.LocalTarget(is_tmp=True)
        self.run_bcftools(
            ['merge', '-m', 'id', '--use-header', header_target.path],
            existing_merged_target,
            [targets[0] for targets in self.input()],
        )

        df = self.import_vcf(existing_merged_target)
        header_line = self.find_vcf_header_line(header_target, '#CHROM')
        samples = set(header_line.split('FORMAT', 1)[-1].strip().split())

        df = sv_collapse(df, TRUVARI_PARAMS, samples=samples)
        df = df[df['cluster_id'].notna() | (df['sample_id'] != 'seqr_existing')]

        return df
