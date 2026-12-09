import json

import luigi
import luigi.util
import pandas as pd
from pyliftover import LiftOver

from loading_pipeline.lib.core import ReferenceGenome
from loading_pipeline.lib.paths import (
    new_entries_parquet_path,
)
from loading_pipeline.lib.tasks.base.base_loading_run_params import (
    BaseLoadingRunParams,
)
from loading_pipeline.lib.tasks.base.base_write_parquet_from_vcf import (
    BaseWriteParquetFromVcfTask,
)
from loading_pipeline.lib.tasks.sv.write_deduplicated_callset import (
    WriteDeduplicatedSvParquetTask,
)
from loading_pipeline.lib.tasks.sv.write_metadata_for_run import (
    WriteMetadataForSvRunTask,
)

CONTIGS_37 = list(ReferenceGenome.GRCh37.contig_recoding().values())
INFO_ENTRY_FIELDS = {
    'sampleId': 'sample_id',
    'pos': 'POS',
    'end': 'END',
    'qs': 'QUAL',
    'cipos': 'CIPOS',
    'ciend': 'CIEND',
    'bd': 'BND_DEPTH',
    'jq': 'JUNCTION_QUAL',
}
OMIT_FILTERS = {
    'PASS',
    'cnvLength',
    'cnvQual',
    'MinQUAL',
    'SampleFT',
}


@luigi.util.inherits(BaseLoadingRunParams)
class WriteNewSvEntriesParquetTask(BaseWriteParquetFromVcfTask):
    def output_dir(self) -> str:
        return new_entries_parquet_path(
            self.reference_genome,
            self.dataset_type,
            self.run_id,
        )

    def requires(self) -> list[luigi.Task]:
        return [
            self.clone(WriteDeduplicatedSvParquetTask),
            self.clone(WriteMetadataForSvRunTask),
        ]

    def localize_inputs(self):
        pass

    def create_data_frame(self) -> pd.DataFrame:
        parquet = self.input()[0]
        parquet.format = luigi.format.Nop
        with parquet.open() as f:
            df = pd.read_parquet(f)

        existing_id_map = (
            df[df['sample_id'].eq('seqr_existing')]
            .set_index('cluster_id')['ID']
            .to_dict()
        )

        df = df[df['sample_id'].ne('seqr_existing')]
        if 'CHR2' in df:
            df['CHR2'] = df['CHR2'].fillna(df['#CHROM'])
        else:
            df['CHR2'] = df['#CHROM']
        if 'END2' in df:
            df['END'] = df['END2'].mask(df['SVTYPE'] == 'INV').fillna(df['END'])

        id_map = (
            df[df['cluster_id'].notna()].set_index('cluster_id')['ID'].to_dict()
            | existing_id_map
        )

        with self.input()[1].open() as f:
            metadata_json = json.load(f)
        sample_id_to_family_guid = {
            s: family_guid
            for family_guid, sample_ids in metadata_json['family_samples'].items()
            for s in sample_ids
        }
        family_guid_to_project_guid = {
            family_guid: project_guid
            for project_guid, family_guids in metadata_json['project_families'].items()
            for family_guid in family_guids
        }

        df['sample'] = df.apply(
            lambda row: dict(
                [
                    self._format_sample_field(*i)
                    for i in [
                        *[
                            (k, row.get(field))
                            for k, field in INFO_ENTRY_FIELDS.items()
                        ],
                        *zip(
                            row['FORMAT'].lower().split(':'),
                            row[row['sample_id']].split(':'),
                            strict=True,
                        ),
                    ]
                ],
            ),
            axis=1,
        )

        df['family_guid'] = df['sample_id'].map(sample_id_to_family_guid)
        df['sample_pos'] = df['sample'].str.get('pos')
        df['sample_end'] = df['sample'].str.get('end')
        df['variantId'] = df['cluster_id'].map(id_map).fillna(df['ID'])

        df = df.groupby(['variantId', 'family_guid'], as_index=False).agg(
            filters=(
                'FILTER',
                lambda values: sorted(
                    set().union(*values.str.split(';')) - OMIT_FILTERS,
                ),
            ),
            calls=('sample', list),
            chrom=('#CHROM', 'first'),
            end_chrom=('CHR2', 'first'),
            pos=('sample_pos', 'min'),
            end=('sample_end', 'max'),
        )
        df['project_guid'] = df['family_guid'].map(family_guid_to_project_guid)
        df['sign'] = 1
        df['sample_type'] = self.sample_type.value

        # Run liftover
        lo = LiftOver('loading_pipeline/var/liftover/grch38_to_grch37.over.chain.gz')
        df[['liftedOverChrom', 'liftedOverPos']] = self._liftover(
            lo,
            df['chrom'],
            df['pos'],
        )
        df['liftedOverEnd'] = [
            pos if chrom else None
            for chrom, pos in self._liftover(lo, df['end_chrom'], df['end'])
        ]
        df['xposEnd'] = self._xpos(df.pop('end_chrom'), df.pop('end'))
        df['xpos'] = self._xpos(df.pop('chrom'), df.pop('pos'))

        # Add ref calls for missing family members
        df['calls'] = df.apply(
            lambda row: sorted(
                row['calls']
                + [
                    {**dict.fromkeys(row['calls'][0]), 'sampleId': s, 'gt': 0}
                    for s in metadata_json['family_samples'][row['family_guid']]
                    if s not in {c['sampleId'] for c in row['calls']}
                ],
                key=lambda c: c['sampleId'],
            ),
            axis=1,
        )

        return df

    @staticmethod
    def _format_sample_field(field, value):
        if field == 'sampleId':
            return field, value
        if pd.isna(value):
            return field, None
        if field in ('vf', 'cipos', 'ciend'):
            return field, tuple(map(int, value.split(',')))
        if field == 'gt':
            return field, sum(map(int, value.split('/')))
        if field in ('pr', 'sr'):
            return field, int(value.split(',')[1])
        return field, int(value)

    @classmethod
    def _liftover(cls, lo, df_chrom, df_pos):
        return [
            cls._liftover_coords(lo, c, p)
            for c, p in zip(df_chrom, df_pos, strict=False)
        ]

    @staticmethod
    def _liftover_coords(lo, chrom, pos):
        result = lo.convert_coordinate(chrom, pos - 1)
        if result and result[0][0] not in CONTIGS_37:
            result = None
        return (result[0][0], result[0][1] + 1) if result else (None, None)

    @staticmethod
    def _xpos(chrom, pos):
        return (
            chrom.str.removeprefix('chr').replace({'X': '23', 'Y': '24'}).astype(int)
            * 1_000_000_000
            + pos
        )
