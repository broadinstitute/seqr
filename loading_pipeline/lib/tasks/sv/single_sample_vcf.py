import random
from typing import ClassVar

import luigi
import luigi.format
import pandas as pd

from loading_pipeline.lib.core import ReferenceGenome
from loading_pipeline.lib.misc.sv import sv_collapse
from loading_pipeline.lib.tasks.base.base_vcf import (
    BaseVCFTask,
)
from loading_pipeline.lib.tasks.files import LocalizableFileTask, LocalizableTarget

CONTIGS = list(ReferenceGenome.GRCh38.contig_recoding().values())

PAR1_END = 2781479
PAR2_START = 155701383

INFO_FIELDS = {
    'CIEND': ('2', 'Integer'),
    'CIPOS': ('2', 'Integer'),
    'END': ('1', 'Integer'),
    'SVLEN': ('1', 'Integer'),
    'SVTYPE': ('1', 'String'),
}
SV_INFO_FIELDS = {
    **INFO_FIELDS,
    'BND_DEPTH': ('1', 'Integer'),
    'JUNCTION_QUAL': ('1', 'Integer'),
    'CHR2': ('1', 'String'),
    'CPX_TYPE': ('1', 'String'),
    'END2': ('1', 'Integer'),
    'POS2': ('1', 'Integer'),
    'LEFT_SVINSLEN': ('1', 'Integer'),
    'RIGHT_SVINSLEN': ('1', 'Integer'),
}
FORMAT_FIELDS = {
    'GT': ('1', 'String'),
}
SV_FORMAT_FIELDS = {
    **FORMAT_FIELDS,
    'GQ': ('1', 'Integer'),
    'VF': ('R', 'Integer'),
    'PR': ('R', 'Integer'),
    'SR': ('R', 'Integer'),
}
CNV_FORMAT_FIELDS = {
    **FORMAT_FIELDS,
    'CN': ('1', 'Integer'),
}

SAME_SAMPLE_DEDUPLICATE_PARAMS = {
    svtype: {'pctsize': 0.9, 'pctovl': 0.8, 'refdist': 10, 'maxdist': 10}
    for svtype in ('DEL', 'DUP', 'INV', 'INS')
}
CNV_SV_DEDUPLICATE_PARAMS = {
    svtype: {'pctsize': 0.5, 'pctovl': 0.5} for svtype in ('DEL', 'DUP')
}


class SingleSampleVCFTask(BaseVCFTask):
    path_template = luigi.Parameter()
    output_dir = luigi.Parameter()
    sample_id = luigi.Parameter()
    is_male = luigi.BoolParameter()
    vcf_sample_id = luigi.OptionalParameter(default=None)

    OUTPUT_COMMAND_ARGS: ClassVar[list[str]] = ['sort']
    INFO_FIELDS: ClassVar[dict[str, tuple[str, str]]] = SV_INFO_FIELDS
    FORMAT_FIELDS: ClassVar[dict[str, tuple[str, str]]] = {
        **SV_FORMAT_FIELDS,
        **CNV_FORMAT_FIELDS,
    }

    def requires(self) -> list[luigi.Task]:
        sample_id = self.vcf_sample_id or self.sample_id
        output_filename = self.output_filename()
        rand_id = random.randint(10_000_000, 99_999_999)  # noqa: S311 # nosec
        return [
            SingleSampleSvVCFTask(
                pathname=self.path_template.replace('*', f'{sample_id}.sv'),
                output_filename=output_filename,
                sample_id=self.sample_id,
                vcf_sample_id=self.vcf_sample_id,
                rand_id=rand_id,
                is_male=self.is_male,
            ),
            SingleSampleCnvVCFTask(
                pathname=self.path_template.replace('*', f'{sample_id}.cnv'),
                output_filename=output_filename,
                sample_id=self.sample_id,
                vcf_sample_id=self.vcf_sample_id,
                rand_id=rand_id,
            ),
        ]

    def output_filename(self) -> str:
        file_id = (
            f'{self.vcf_sample_id}__{self.sample_id}'
            if self.vcf_sample_id
            else self.sample_id
        )
        return f'{self.output_dir}/{file_id}'

    def vcf_path(self) -> str:
        output_filename = self.output_filename()
        if self.is_male:
            output_filename = f'{output_filename}.male'
        return f'{output_filename}.norm.vcf.gz'

    def prepare_vcf_inputs(self) -> list[luigi.LocalTarget]:
        for targets in self.input():
            for target in targets:
                target.localize()
        sv_target, cnv_target = (targets[0] for targets in self.input())

        df = pd.concat(
            [
                self.import_vcf(sv_target).assign(is_cnv=False),
                self.import_vcf(cnv_target).assign(is_cnv=True),
            ],
            ignore_index=True,
        )
        df = sv_collapse(df, CNV_SV_DEDUPLICATE_PARAMS, one_call_per='is_cnv')
        df = df[~df['is_cnv'] | df['cluster_id'].isna()]

        header_rows = dict.fromkeys(
            [
                *BaseSingleSampleVCFTask._get_header_rows(sv_target),
                *BaseSingleSampleVCFTask._get_header_rows(cnv_target),
            ],
        )
        return [self.export_vcf(df, [self.sample_id], list(header_rows))]


class BaseSingleSampleVCFTask(BaseVCFTask):
    pathname = luigi.Parameter()
    output_filename = luigi.Parameter()
    sample_id = luigi.Parameter()
    vcf_sample_id = luigi.Parameter()
    rand_id = luigi.Parameter()

    OUTPUT_COMMAND_ARGS: ClassVar[list[str]] = ['sort']

    INFO_FIELDS: ClassVar[dict[str, tuple[str, str]]] = INFO_FIELDS
    FORMAT_FIELDS: ClassVar[dict[str, tuple[str, str]]] = FORMAT_FIELDS

    def requires(self) -> list[luigi.Task]:
        return [
            LocalizableFileTask(self.pathname),
            LocalizableFileTask(f'{self.pathname}.tbi'),
        ]

    def vcf_path(self) -> str:
        return f'{self.output_filename}.{self.output_suffix()}.vcf.gz'

    def prepare_vcf_inputs(self) -> list[luigi.LocalTarget]:
        for target in self.input():
            target.localize()

        target = self.input()[0]
        normalize_gt_params = self.normalize_gt_params()
        if normalize_gt_params:
            normalized_target = luigi.LocalTarget(is_tmp=True)
            self.run_bcftools(
                ['+setGT'],
                normalized_target,
                [target],
                plugin_options=[
                    '--',
                    '--target-gt',
                    'q',
                    '--new-gt',
                    f'c:{normalize_gt_params[0]}',
                    '--include',
                    normalize_gt_params[1],
                ],
            )
            target = normalized_target

        filtered_target = luigi.LocalTarget(is_tmp=True)
        self.run_bcftools(
            ['view', '--regions', ','.join(CONTIGS), '-i', 'GT="alt"'],
            filtered_target,
            [target],
            output_type='u',
        )

        vcf_target = luigi.LocalTarget(is_tmp=True)
        self.run_bcftools(
            [
                'annotate',
                '-x',
                ','.join([f'^FORMAT/{field}' for field in self.FORMAT_FIELDS]),
            ],
            vcf_target,
            [filtered_target],
            output_type='v',
        )

        df = self.import_vcf(vcf_target)
        df = self.process_vcf_df(df)

        header_rows = self._get_header_rows(self.input()[0])
        return [self.export_vcf(df, [self.sample_id], header_rows)]

    def normalize_gt_params(self) -> tuple[str, str] | None:
        return None

    def process_vcf_df(self, df: pd.DataFrame) -> pd.DataFrame:
        if 'SVLEN' in df:
            df['SVLEN'] = pd.to_numeric(df['SVLEN']).abs()
        df['ID'] = df['ID'] + f'-{self.rand_id}'
        if self.vcf_sample_id:
            df = df.rename(columns={self.vcf_sample_id: self.sample_id})
        return df

    @staticmethod
    def _get_header_rows(vcf_target: LocalizableTarget) -> list[str]:
        header_rows = []
        vcf_target.format = luigi.format.UTF8 >> luigi.format.Gzip
        with vcf_target.open() as f:
            for line in f:
                if not line.startswith('##'):
                    break
                if line.startswith('##FILTER=<'):
                    header_rows.append(line.rstrip('\n'))
                elif line.startswith('##contig=<'):
                    contig_id = (
                        line.removeprefix('##contig=<ID=').split(',')[0].split('>')[0]
                    )
                    if contig_id in CONTIGS:
                        header_rows.append(line.rstrip('\n'))

        return header_rows


@luigi.util.inherits(BaseSingleSampleVCFTask)
class SingleSampleSvVCFTask(BaseSingleSampleVCFTask):
    is_male = luigi.BoolParameter()

    INFO_FIELDS: ClassVar[dict[str, tuple[str, str]]] = SV_INFO_FIELDS
    FORMAT_FIELDS: ClassVar[dict[str, tuple[str, str]]] = SV_FORMAT_FIELDS

    def output_suffix(self) -> str:
        suffix = 'sv_norm'
        if self.is_male:
            suffix = f'male.{suffix}'
        return suffix

    def normalize_gt_params(self) -> tuple[str, str] | None:
        if not self.is_male:
            return None

        include_expr = f'CHROM="chrY" || (CHROM="chrX" && ((POS>{PAR1_END} && POS<{PAR2_START}) || (POS<={PAR1_END} && INFO/END>{PAR1_END})))'
        return '1', include_expr

    def process_vcf_df(self, df: pd.DataFrame) -> pd.DataFrame:
        df.loc[df['SVTYPE'] == 'INS', 'END'] = df['POS']
        if 'LEFT_SVINSSEQ' in df:
            df['LEFT_SVINSLEN'] = df['LEFT_SVINSSEQ'].str.len()
        if 'RIGHT_SVINSSEQ' in df:
            df['RIGHT_SVINSLEN'] = df['RIGHT_SVINSSEQ'].str.len()
        df = self._resolve_breakends(df)
        df['REF'] = 'N'
        df['ALT'] = '<' + df['SVTYPE'] + '>'

        df = sv_collapse(df, SAME_SAMPLE_DEDUPLICATE_PARAMS, keep='maxqual')
        df = df[df['cluster_id'].isna() | df['kept']]

        return super().process_vcf_df(df)

    @classmethod
    def _resolve_breakends(cls, df: pd.DataFrame) -> pd.DataFrame:
        if 'MATEID' not in df:
            return df
        is_resolved_breakend = (df['SVTYPE'] == 'BND') & df['MATEID'].isin(df['ID'])
        breakends = df[is_resolved_breakend]
        mate = (
            breakends.assign(row=breakends.index)
            .set_index('ID')
            .reindex(breakends['MATEID'])
            .set_axis(breakends.index)
        )
        junctions = breakends[breakends.index < mate['row']].assign(
            CHR2=mate['#CHROM'],
            END=mate['POS'],
            CIEND=mate.get('CIPOS'),
        )

        if 'EVENT' not in junctions:
            junctions['EVENT'] = None

        event_rows = cls._event_calls(junctions)
        is_resolved = junctions['EVENT'].isin(event_rows['EVENT'])

        return pd.concat(
            [df[~is_resolved_breakend], junctions[~is_resolved], event_rows],
        )

    @staticmethod
    def _event_calls(junctions: pd.DataFrame) -> pd.DataFrame:
        tagged = junctions.dropna(subset='EVENT')
        starts_with_bracket = tagged['ALT'].str.startswith(('[', ']'))
        other = (
            tagged[starts_with_bracket]
            .set_index('EVENT')
            .reindex(tagged['EVENT'])
            .set_axis(tagged.index)
        )
        events = tagged[~starts_with_bracket]

        inverted = events['ALT'].str.endswith(']')
        same_contig = events['#CHROM'] == events['CHR2']
        is_inversion = same_contig & inverted
        cipos = events.get('CIPOS')
        events = events.assign(
            END2=other['END'],
            POS=events['POS'].where(~is_inversion, other['POS']),
            POS2=other['POS'].where(~is_inversion, events['POS']),
            CIPOS=None if cipos is None else cipos.where(~is_inversion, other['CIPOS']),
        )

        is_inv = is_inversion & (events['POS'] <= events['END'])
        events.loc[is_inv, 'SVTYPE'] = 'INV'
        events.loc[is_inv, 'SVLEN'] = events['END'] - events['POS']

        pos_overlaps = events['POS2'] <= events['POS']
        end_overlaps = (events['END2'] <= events['END']).where(
            inverted,
            events['END'] <= events['END2'],
        )
        events.loc[~same_contig & ~pos_overlaps & ~end_overlaps, 'SVTYPE'] = 'CTX'

        is_cpx = ~is_inversion & (pos_overlaps | end_overlaps)
        events.loc[is_cpx, 'SVTYPE'] = 'CPX'
        events['CPX_TYPE'] = None
        events.loc[is_cpx, 'CPX_TYPE'] = events['CPX_TYPE'].case_when(
            [
                (
                    pos_overlaps
                    & (events['END2'] > events['END'] + 1).where(
                        inverted,
                        events['END'] > events['END2'] + 1,
                    ),
                    'dDUP_iDEL__POS',
                ),
                (
                    pos_overlaps
                    & (
                        ~end_overlaps
                        | (
                            events['POS'] - events['POS2']
                            > (events['END'] - events['END2']).abs()
                        )
                    ),
                    'dDUP__POS',
                ),
                (
                    end_overlaps & (events['POS2'] > events['POS'] + 1),
                    'dDUP_iDEL__END',
                ),
                (end_overlaps, 'dDUP__END'),
            ],
        )
        events.loc[
            is_cpx & inverted & (events['CPX_TYPE'] != 'dDUP__POS'),
            'CPX_TYPE',
        ] += '_INVERTED'

        events.loc[is_cpx & pos_overlaps, 'SVLEN'] = events['POS'] - events['POS2']
        events.loc[is_cpx & ~pos_overlaps, 'SVLEN'] = (
            events['END'] - events['END2']
        ).abs()

        return events[events['SVTYPE'] != 'BND']


@luigi.util.inherits(BaseSingleSampleVCFTask)
class SingleSampleCnvVCFTask(BaseSingleSampleVCFTask):
    FORMAT_FIELDS: ClassVar[dict[str, tuple[str, str]]] = CNV_FORMAT_FIELDS

    def output_suffix(self) -> str:
        return 'cnv_norm'

    def normalize_gt_params(self) -> tuple[str, str] | None:
        return '0/1', 'GT="./1"'

    def process_vcf_df(self, df: pd.DataFrame) -> pd.DataFrame:
        df['SVTYPE'] = df['ALT'].str.strip('<>')
        df['QUAL'] = (df['QUAL'].astype(int) * 1000 / 150).round().astype(int)
        return super().process_vcf_df(df)
