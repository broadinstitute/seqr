import subprocess  # nosec B404

import numpy as np
import pandas as pd

LOF = 'LOF'
INT_EXON_DUP = 'INTRAGENIC_EXON_DUP'
COPY_GAIN = 'COPY_GAIN'
TSS_DUP = 'TSS_DUP'
DUP_PARTIAL = 'DUP_PARTIAL'
INTRONIC = 'INTRONIC'
PARTIAL_EXON_DUP = 'PARTIAL_EXON_DUP'
INV_SPAN = 'INV_SPAN'
UTR = 'UTR'
PROMOTER = 'PROMOTER'
BREAKEND_EXON = 'BREAKEND_EXONIC'
NEAREST_TSS = 'NEAREST_TSS'

SV_CONSEQUENCE_RANKS = [
    LOF,
    INT_EXON_DUP,
    PARTIAL_EXON_DUP,
    COPY_GAIN,
    DUP_PARTIAL,
    INV_SPAN,
    UTR,
    PROMOTER,
    TSS_DUP,
    BREAKEND_EXON,
    INTRONIC,
    NEAREST_TSS,
]

PROMOTER_WINDOW = 1000

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
SIZEMIN = 50
DEFAULT_REFDIST = 500
DEFAULT_PCTSIZE = 0.95
DEFAULT_PCTOVL = 0.0
BREAKEND_TYPES = ('BND', 'CPX', 'CTX')
MIN_INS_END_LENGTH = 20
MIN_INS_LENGTH_RATIO = 0.8


def run_command(cmd: list[str]):
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)  # noqa: S603 # nosec B603
    except subprocess.CalledProcessError as e:
        e.add_note(e.stderr)
        raise


def sv_collapse(df, type_params, keep='first', one_call_per=None):
    # Implementation of truvari collapse: https://github.com/acenglish/truvari
    # Changes from base implementation:
    #  - Only implements a subset of flags: refdist,  pctsize, pctovl, and a subset of keep options
    #  - Other flags use their defaults; the exceptions are --sizemax=-1, --no-consolidate=true
    #  - Outputs a single dataframe instead of a split file, without any of the truvari statistics
    #  - BNDs are not chunked by size and are chunked by mate chromosome
    #  - Adds breakend-based matching/collapsing for CPX and CTX variants
    #  - Adds collapsing for unsized INS
    #  - Adds one_call_per option and keeping best matches instead of first matches
    #  - Adds maxdist option: POS and END must each be within N bp of the base

    if 'SVLEN' not in df:
        df['SVLEN'] = None
    df['QUAL'] = df['QUAL'].astype(int)
    df['END'] = df['END'].astype(int)
    is_sizeless = df['SVTYPE'].isin(['BND', 'CTX'])
    is_sizeless |= (df['SVTYPE'] == 'INS') & df['SVLEN'].isna()
    df['SVLEN'] = df['SVLEN'].fillna(df['END'] - df['POS'] + 1).astype(int).abs()
    df['SVLEN'] = df['SVLEN'].mask(is_sizeless)
    if 'CHR2' in df:
        df['CHR2'] = df['CHR2'].fillna(df['#CHROM'])
    else:
        df['CHR2'] = df['#CHROM']
    if 'CPX_TYPE' not in df:
        df['CPX_TYPE'] = None
    if 'POS2' in df:
        df['POS2'] = pd.to_numeric(df['POS2'])
    if 'END2' in df:
        df['END2'] = pd.to_numeric(df['END2'])

    df['cluster_id'] = None
    df['kept'] = None
    next_cluster_id = 0
    to_cluster = df[
        df['SVTYPE'].isin(list(type_params))
        & (df['SVLEN'].isna() | (df['SVLEN'] >= SIZEMIN))
    ].sort_values('POS', kind='stable')
    for (svtype, *_), rows in to_cluster.groupby(
        ['SVTYPE', 'CPX_TYPE', '#CHROM', 'CHR2'],
        sort=False,
        dropna=False,
    ):
        collapse = _collapse_ins_group if svtype == 'INS' else _collapse_group
        match_and_score = (
            _bnd_match_and_score if svtype in BREAKEND_TYPES else _match_and_score
        )
        for group in _groups(rows, svtype, **type_params[svtype]):
            next_cluster_id = collapse(
                df,
                group,
                next_cluster_id,
                match_and_score,
                keep,
                one_call_per,
                **type_params[svtype],
            )
    return df


def _split_large_groups(rows, keys, lo, hi, name):
    large = rows.groupby(keys)['POS'].transform('size') >= SUB_CHUNK_THRESHOLD
    rows = rows.assign(lo=lo.where(large, 0), hi=hi.where(large, 0)).sort_values(
        [*keys, 'lo', 'hi'],
        kind='stable',
    )
    by = [rows[key] for key in keys]
    prev_hi = rows.groupby(by)['hi'].cummax().groupby(by).shift()
    rows[name] = (rows['lo'] >= prev_hi).groupby(by).cumsum().where(large, 0)
    return rows.drop(columns=['lo', 'hi'])


def _groups(rows, svtype, refdist=DEFAULT_REFDIST, pctsize=DEFAULT_PCTSIZE, **_):
    end_field = 'POS' if svtype in BREAKEND_TYPES else 'END'
    prev_end = rows[end_field].cummax().shift()
    rows = rows.assign(chunk=(rows['POS'] > prev_end + refdist + 1).cumsum())

    signed_size = -rows['SVLEN'] if svtype == 'DEL' else rows['SVLEN']
    diff = float('inf') if svtype == 'INS' else rows['SVLEN'] * (1 - pctsize)
    rows = _split_large_groups(
        rows,
        ['chunk'],
        signed_size - diff,
        signed_size + diff,
        'size_group',
    )
    rows = _split_large_groups(
        rows,
        ['chunk', 'size_group'],
        rows['POS'] - refdist,
        rows[end_field] + refdist + 1,
        'dist_group',
    )
    for _, group in rows.groupby(['chunk', 'size_group', 'dist_group'], sort=False):
        yield group


def _sizesim(candidates, base_idx):
    base_size = max(candidates['SVLEN'].iat[base_idx], 1)
    sizes = candidates['SVLEN'].clip(lower=1)
    return sizes.clip(upper=base_size) / sizes.clip(lower=base_size)


def _bnd_within_window(positions, ci, base_idx):
    lo = positions - BND_DIST - ci
    hi = positions + BND_DIST + ci
    return lo.clip(lower=lo.iat[base_idx]) < hi.clip(upper=hi.iat[base_idx])


def _bnd_match_and_score(candidates, base_idx, **_):
    ci = candidates.reindex(columns=['CIPOS', 'CIEND']).astype('string')
    cipos = ci['CIPOS'].str.split(',').str[1].fillna(0).astype(float).abs()
    ciend = ci['CIEND'].str.split(',').str[1].fillna(0).astype(float).abs()
    is_match = _bnd_within_window(candidates['POS'], cipos, base_idx)
    is_match &= _bnd_within_window(candidates['END'], ciend, base_idx)
    if 'POS2' in candidates and candidates['POS2'].notna().any():
        is_match &= _bnd_within_window(candidates['POS2'], 0, base_idx)
        is_match &= _bnd_within_window(candidates['END2'], 0, base_idx)

    distance = (candidates['POS'] - candidates['POS'].iat[base_idx]).abs()
    distance += (candidates['END'] - candidates['END'].iat[base_idx]).abs()
    score = (1 - distance / (4 * BND_DIST)).clip(lower=0)

    return is_match, score


def _is_match(
    candidates,
    base_idx,
    recovl,
    refdist=DEFAULT_REFDIST,
    pctovl=DEFAULT_PCTOVL,
    maxdist=None,
):
    base = candidates.iloc[base_idx]
    is_match = (
        candidates['POS'].clip(lower=base['POS'] - refdist)
        < candidates['END'].clip(upper=base['END'] + refdist) + 1
    ) & (recovl >= pctovl)
    if maxdist is not None:
        is_match &= (candidates['POS'] - base['POS']).abs().le(maxdist) & (
            candidates['END'] - base['END']
        ).abs().le(maxdist)
    return is_match


def _match_and_score(
    candidates,
    base_idx,
    sizesim,
    get_coords=None,
    **params,
):
    start, end = (
        get_coords(candidates)
        if get_coords
        else (candidates['POS'], candidates['END'] + 1)
    )
    overlap = end.clip(upper=end.iat[base_idx])
    overlap -= start.clip(lower=start.iat[base_idx])
    longest = (end - start).clip(
        lower=end.iat[base_idx] - start.iat[base_idx],
    )
    recovl = (overlap / longest).where(overlap > 0, 0)
    is_match = _is_match(candidates, base_idx, recovl, **params)
    return is_match, sizesim + recovl


def _get_sort(keep):
    sort_columns = ['POS', 'SVLEN']
    ascending = [True, False]
    if keep == 'maxqual':
        sort_columns = ['QUAL', *sort_columns]
        ascending = [False, *ascending]
    return sort_columns, ascending


def _get_matches(
    candidates,
    base_idx,
    available,
    match_and_score,
    one_call_per,
    pctsize=DEFAULT_PCTSIZE,
    **params,
):
    sizesim = _sizesim(candidates, base_idx)
    is_match, score = match_and_score(
        candidates,
        base_idx,
        sizesim=sizesim,
        **params,
    )

    matches = []
    for checks in (
        range(base_idx - 1, -1, -1),
        range(base_idx + 1, len(candidates)),
    ):
        for check in checks:
            if not available.iat[check]:
                continue
            if sizesim.iat[check] < pctsize:
                break
            if is_match.iat[check]:
                matches.append(check)

    if one_call_per:
        ranked = candidates.iloc[matches]
        base = candidates.iloc[base_idx]
        ranked = ranked.assign(
            score=score.iloc[matches],
            start_distance=(ranked['POS'] - base['POS']).abs(),
            end_distance=(ranked['END'] - base['END']).abs(),
        ).sort_values(
            ['score', 'start_distance', 'end_distance'],
            ascending=[False, True, True],
            kind='stable',
        )
        is_best = ~ranked[one_call_per].duplicated()
        matches = ranked.index[is_best & ranked[one_call_per].ne(base[one_call_per])]

    return matches


def _collapse_group(
    df,
    group,
    next_cluster_id,
    match_and_score,
    keep,
    *args,
    **kwargs,
):
    sort_columns, ascending = _get_sort(keep)
    candidates = group.sort_values(
        ['SVLEN', *sort_columns],
        ascending=[True, *ascending],
        kind='stable',
    ).reset_index(names='label')

    available = pd.Series(True, index=candidates.index)
    base_order = candidates.sort_values(
        sort_columns,
        ascending=ascending,
        kind='stable',
    )
    for base_idx in base_order.index:
        if not available.iat[base_idx]:
            continue
        matches = _get_matches(
            candidates,
            base_idx,
            available,
            match_and_score,
            *args,
            **kwargs,
        )

        available.iloc[[base_idx, *matches]] = False
        if len(matches):
            labels = candidates['label'].iloc[matches]
            base_label = candidates.iloc[base_idx]['label']
            df.loc[[base_label, *labels], 'cluster_id'] = next_cluster_id
            df.loc[base_label, 'kept'] = True
            next_cluster_id += 1
    return next_cluster_id


def _collapse_unsized_to_sized_ins(
    df,
    rows,
    next_cluster_id,
    one_call_per,
    refdist=DEFAULT_REFDIST,
    **_,
):
    kept = rows[rows['SVLEN'].notna() & (rows['cluster_id'].isna() | rows['kept'])]

    pairs = (
        rows[rows['SVLEN'].isna()]
        .reset_index(names='label')
        .merge(
            kept.reset_index(names='kept_label'),
            how='cross',
            suffixes=('', '_kept'),
        )
    )
    longest = pairs[['LEFT_SVINSLEN', 'RIGHT_SVINSLEN']].astype(float).max(axis=1)
    pairs = pairs.assign(
        score=(
            pairs['SVLEN_kept'].ge(MIN_INS_END_LENGTH) & longest.ge(MIN_INS_END_LENGTH)
        ).astype(int),
        distance=(pairs['POS'] - pairs['POS_kept']).abs(),
    )
    is_valid = pairs['distance'].le(refdist) & pairs['SVLEN_kept'].ge(
        MIN_INS_LENGTH_RATIO * longest.fillna(0),
    )
    if one_call_per:
        clustered = rows[rows['cluster_id'].notna()]
        in_cluster = pairs.set_index(['cluster_id_kept', one_call_per]).index.isin(
            clustered.set_index(['cluster_id', one_call_per]).index,
        )
        is_valid &= ~in_cluster & pairs[one_call_per].ne(pairs[f'{one_call_per}_kept'])

    pairs = pairs[is_valid].sort_values(
        ['score', 'distance', 'ID', 'ID_kept'],
        ascending=[False, True, False, False],
    )
    pairs = pairs.drop_duplicates('label')
    if one_call_per:
        pairs = pairs.drop_duplicates(['kept_label', one_call_per])

    new_clusters = pairs.loc[pairs['cluster_id_kept'].isna(), 'kept_label'].unique()
    df.loc[new_clusters, 'cluster_id'] = range(
        next_cluster_id,
        next_cluster_id + len(new_clusters),
    )
    kept_labels = pairs.set_index('label')['kept_label']
    df.loc[kept_labels.index, 'cluster_id'] = kept_labels.map(df['cluster_id'])
    df.loc[new_clusters, 'kept'] = True
    return next_cluster_id + len(new_clusters)


def _get_inflated_ins_coords(candidates):
    half_size = candidates['SVLEN'] // 2
    return candidates['POS'] - half_size, candidates['END'] + half_size + 1


def _unsized_ins_match_and_score(candidates, base_idx, refdist=DEFAULT_REFDIST, **_):
    is_match = (candidates['POS'] - candidates['POS'].iat[base_idx]).abs() <= refdist
    has_end = (
        candidates[['LEFT_SVINSLEN', 'RIGHT_SVINSLEN']].astype(float)
        >= MIN_INS_END_LENGTH
    )
    score = (has_end & has_end.iloc[base_idx]).any(axis=1).astype(int)
    return is_match, score


def _collapse_ins_group(
    df,
    group,
    next_cluster_id,
    match_and_score,
    keep,
    *args,
    **kwargs,
):
    next_cluster_id = _collapse_group(
        df,
        group[group['SVLEN'].notna()],
        next_cluster_id,
        match_and_score,
        keep,
        *args,
        get_coords=_get_inflated_ins_coords,
        **kwargs,
    )

    if group['SVLEN'].notna().all():
        return next_cluster_id

    df['LEFT_SVINSLEN'] = df['LEFT_SVINSLEN'].astype(float)
    df['RIGHT_SVINSLEN'] = df['RIGHT_SVINSLEN'].astype(float)
    next_cluster_id = _collapse_unsized_to_sized_ins(
        df,
        df.loc[group.index],
        next_cluster_id,
        *args,
        **kwargs,
    )

    return _collapse_group(
        df,
        group[group['SVLEN'].isna() & df.loc[group.index, 'cluster_id'].isna()],
        next_cluster_id,
        _unsized_ins_match_and_score,
        keep,
        *args,
        **kwargs,
    )


def annotate_gene_consequences(
    df: pd.DataFrame,
    gencode_df: pd.DataFrame,
) -> pd.DataFrame:
    # Implementation of gatk's SVAnnotate: https://github.com/broadinstitute/gatk/blob/master/src/main/java/org/broadinstitute/hellbender/tools/walkers/sv/SVAnnotate.java
    # Changes from base implementation:
    #     - Returns consequences on a per transcript basis instead of per gene
    #     - Returns gene ID instead of gene symbol
    #     - Does not annotate the consequences that are later dropped by seqr:
    #       PARTIAL_DISPERSED_DUP, NONCODING_SPAN, NONCODING_BREAKPOINT, and INTERGENIC
    #     - Skips annotations for unsupported SVTYPE of CNV
    #     - Only handle cases for the possible constructed CPX_TYPEs: dDUP and dDUP_iDEL

    transcripts, features = _load_annotations(gencode_df)
    segments = _segments(df)
    transcript_consequences = _transcript_consequences(segments, transcripts, features)

    regulatory_segments = segments[
        ~((segments['segment_type'] == 'DUP') & segments['complex_type'].notna())
    ]
    promoter_genes = _promoter_overlaps(regulatory_segments, transcripts).set_index(
        ['variant', 'geneId', 'transcriptId'],
    )
    transcript_genes = transcript_consequences.set_index(
        ['variant', 'geneId', 'transcriptId'],
    ).index
    promoter_consequences = (
        promoter_genes[~promoter_genes.index.isin(transcript_genes)]
        .index.to_frame(index=False)
        .drop_duplicates()
        .assign(majorConsequence=PROMOTER)
    )

    annotated_variants = pd.concat(
        [transcript_consequences['variant'], promoter_consequences['variant']],
    )
    nearest_tss_consequences = _nearest_tss_consequences(
        regulatory_segments[~regulatory_segments['variant'].isin(annotated_variants)],
        transcripts,
    )

    consequences = pd.concat(
        [transcript_consequences, promoter_consequences, nearest_tss_consequences],
    ).sort_values(
        'majorConsequence',
        key=lambda c: c.map(SV_CONSEQUENCE_RANKS.index),
        kind='stable',
    )
    return (
        consequences.assign(
            gene_consequence=consequences[
                ['geneId', 'transcriptId', 'majorConsequence']
            ].to_dict('records'),
        )
        .groupby('variant')['gene_consequence']
        .agg(list)
    )


def _load_annotations(gencode_df):
    is_transcript = gencode_df['feature_type'] == 'transcript'
    transcripts = (
        gencode_df[is_transcript]
        .drop_duplicates(['contig', 'start', 'end'], keep='last')
        .rename(columns={'gene_id': 'geneId'})
        .assign(
            tss=lambda df: df['start'].mask(df['strand'] == '-', df['end']),
        )[['contig', 'start', 'end', 'strand', 'geneId', 'tss', 'transcriptId']]
    )
    features = gencode_df[~is_transcript][
        ['transcriptId', 'feature_type', 'start', 'end']
    ]

    return transcripts, features


def _complex_segments(df):
    segments = (
        df['svDetail']
        .str['cpxIntervals']
        .explode()
        .rename_axis('variant')
        .reset_index(name='interval')
    )
    segments = segments.assign(
        segment_type=segments['interval'].str['type'],
        contig='chr' + segments['interval'].str['chrom'],
        start=segments['interval'].str['start'],
        end=segments['interval'].str['end'],
        complex_type=segments['variant'].map(df['svDetail'].str['typeDetail']),
    ).drop(columns='interval')
    dups = df[df['svDetail'].str['typeDetail'] == 'dDUP']
    dups['END'] = dups['END'].astype(int)
    dups['END2'] = dups['END2'].astype(int)
    dups['POS2'] = dups['POS2'].astype(int)
    dup_interval = dups['svDetail'].str['cpxIntervals'].str[0]
    copied_from_pos = (
        (dup_interval.str['chrom'] == dups['#CHROM'].str.removeprefix('chr'))
        & (dup_interval.str['start'] == dups['POS2'])
        & (dup_interval.str['end'] == dups['POS'])
    )
    insertion_sites = pd.DataFrame(
        {
            'variant': dups.index,
            'segment_type': 'INS',
            'contig': dups['#CHROM'].mask(copied_from_pos, dups['CHR2']),
            'start': dups['POS'].mask(
                copied_from_pos,
                dups[['END', 'END2']].min(axis=1),
            ),
            'end': (dups['POS'] + 1).mask(
                copied_from_pos,
                dups[['END', 'END2']].max(axis=1),
            ),
            'complex_type': 'dDUP',
        },
    )
    return pd.concat([segments, insertion_sites])


def _segments(df):
    sv_type = df['SVTYPE']
    primary = pd.DataFrame(
        {
            'variant': df.index,
            'segment_type': sv_type,
            'contig': df['#CHROM'],
            'start': df['POS'],
            'end': df['END']
            .astype(int)
            .case_when(
                [
                    (sv_type == 'INS', df['POS'] + 1),
                    (sv_type.isin(['BND', 'CTX']), df['POS']),
                ],
            ),
            'complex_type': None,
        },
    )
    primary_segments = primary[primary['segment_type'] != 'CPX']

    second_breakend = df[(sv_type == 'BND') & df['END'].notna()]
    second_breakend_segments = primary.loc[second_breakend.index].assign(
        contig=second_breakend['CHR2'],
        start=second_breakend['END'].astype(int),
        end=second_breakend['END'].astype(int),
    )

    translocations = df[sv_type == 'CTX']
    translocation_segments = [
        primary.loc[translocations.index].assign(
            contig=contig,
            start=position,
            end=position,
        )
        for contig, position in [
            (translocations['CHR2'], translocations['END2'].astype(int)),
            *[
                (bp.str['chrom'], bp.str['pos'])
                for _, bp in pd.DataFrame(
                    translocations['svDetail'].str['additionalBreakpoints'].tolist(),
                    index=translocations.index,
                ).items()
            ],
        ]
    ]

    complex_segments = _complex_segments(df[sv_type == 'CPX'])

    return pd.concat(
        [
            primary_segments,
            second_breakend_segments,
            *translocation_segments,
            complex_segments,
        ],
        ignore_index=True,
    )


def _transcript_consequences(segments, transcripts, features):
    transcript_overlaps = segments.merge(
        transcripts,
        on='contig',
        suffixes=('', '_transcript'),
    )
    transcript_overlaps = transcript_overlaps[
        (transcript_overlaps['start'] <= transcript_overlaps['end_transcript'])
        & (transcript_overlaps['end'] >= transcript_overlaps['start_transcript'])
    ]

    feature_overlaps = (
        transcript_overlaps[['start', 'end', 'transcriptId']]
        .reset_index(names='transcript_overlap')
        .merge(features, on='transcriptId', suffixes=('', '_feature'))
    )
    feature_overlaps = feature_overlaps[
        (feature_overlaps['start'] <= feature_overlaps['end_feature'])
        & (feature_overlaps['end'] >= feature_overlaps['start_feature'])
    ]

    segment_type = transcript_overlaps['segment_type']
    transcript_overlaps = transcript_overlaps.assign(majorConsequence=INTRONIC)
    transcript_overlaps.loc[
        transcript_overlaps.index.isin(
            feature_overlaps.loc[
                feature_overlaps['feature_type'] == 'UTR',
                'transcript_overlap',
            ],
        ),
        'majorConsequence',
    ] = UTR
    transcript_overlaps.loc[
        transcript_overlaps.index.isin(
            feature_overlaps.loc[
                feature_overlaps['feature_type'] == 'CDS',
                'transcript_overlap',
            ],
        ),
        'majorConsequence',
    ] = LOF
    transcript_overlaps.loc[
        (segment_type == 'BND') & (transcript_overlaps['majorConsequence'] == LOF),
        'majorConsequence',
    ] = BREAKEND_EXON

    tss_in_segment = (transcript_overlaps['start'] <= transcript_overlaps['tss']) & (
        transcript_overlaps['tss'] <= transcript_overlaps['end']
    )
    transcript_overlaps.loc[
        segment_type.isin(['DEL', 'INV']) & tss_in_segment,
        'majorConsequence',
    ] = LOF

    spans_transcript = (
        transcript_overlaps['start'] <= transcript_overlaps['start_transcript']
    ) & (transcript_overlaps['end_transcript'] <= transcript_overlaps['end'])
    transcript_overlaps.loc[
        (segment_type == 'INV') & spans_transcript,
        'majorConsequence',
    ] = INV_SPAN

    transcript_overlaps.loc[segment_type == 'CTX', 'majorConsequence'] = LOF

    spanned = (feature_overlaps['start'] <= feature_overlaps['start_feature']) & (
        feature_overlaps['end_feature'] <= feature_overlaps['end']
    )
    spanned_features = feature_overlaps[spanned]
    partial_features = feature_overlaps[~spanned]
    start_breakpoints = partial_features[
        partial_features['start_feature'] <= partial_features['start']
    ]
    end_breakpoints = partial_features[
        partial_features['end'] <= partial_features['end_feature']
    ]
    cds_breakpoint = transcript_overlaps.index.isin(
        partial_features.loc[
            partial_features['feature_type'] == 'CDS',
            'transcript_overlap',
        ],
    )
    transcript_overlaps.loc[
        segment_type == 'DUP',
        'majorConsequence',
    ] = transcript_overlaps['majorConsequence'].case_when(
        [
            (spans_transcript, COPY_GAIN),
            (tss_in_segment, TSS_DUP),
            (
                (transcript_overlaps['start'] < transcript_overlaps['start_transcript'])
                | (transcript_overlaps['end'] > transcript_overlaps['end_transcript']),
                DUP_PARTIAL,
            ),
            (
                transcript_overlaps.index.isin(start_breakpoints['transcript_overlap'])
                & transcript_overlaps.index.isin(end_breakpoints['transcript_overlap'])
                & cds_breakpoint,
                LOF,
            ),
            (cds_breakpoint, PARTIAL_EXON_DUP),
            (
                transcript_overlaps.index.isin(
                    spanned_features.loc[
                        spanned_features['feature_type'] == 'CDS',
                        'transcript_overlap',
                    ],
                ),
                INT_EXON_DUP,
            ),
            (
                transcript_overlaps.index.isin(
                    feature_overlaps.loc[
                        feature_overlaps['feature_type'] == 'UTR',
                        'transcript_overlap',
                    ],
                ),
                UTR,
            ),
        ],
    )

    transcript_overlaps.loc[
        (segment_type == 'DUP')
        & transcript_overlaps['complex_type'].notna()
        & ~spans_transcript,
        'majorConsequence',
    ] = None

    return transcript_overlaps.dropna(subset=['majorConsequence'])[
        ['variant', 'majorConsequence', 'geneId', 'transcriptId']
    ].drop_duplicates()


def _promoter_overlaps(segments, transcripts):
    negative_strand = transcripts['strand'] == '-'
    promoters = transcripts.assign(
        start=(transcripts['tss'] - PROMOTER_WINDOW)
        .clip(lower=1)
        .mask(negative_strand, transcripts['tss'] + 1),
        end=(transcripts['tss'] - 1).mask(
            negative_strand,
            transcripts['tss'] + PROMOTER_WINDOW,
        ),
    ).drop_duplicates(['contig', 'start', 'end'], keep='last')
    promoter_overlaps = segments.merge(
        promoters,
        on='contig',
        suffixes=('', '_promoter'),
    )
    return promoter_overlaps[
        (promoter_overlaps['start'] <= promoter_overlaps['end_promoter'])
        & (promoter_overlaps['end'] >= promoter_overlaps['start_promoter'])
    ]


def _nearest_tss_consequences(segments, transcripts):
    is_merged = segments['complex_type'] == 'dDUP_iDEL'
    merged_segments = segments[is_merged].groupby('variant')
    segments = segments.assign(
        contig=segments['contig'].mask(
            is_merged,
            merged_segments['contig'].transform('first'),
        ),
        start=segments['start'].mask(
            is_merged,
            merged_segments['start'].transform('min'),
        ),
        end=segments['end'].mask(is_merged, merged_segments['end'].transform('max')),
    )

    tss = transcripts[['contig', 'tss', 'geneId', 'transcriptId']].drop_duplicates(
        ['contig', 'tss'],
        keep='last',
    )
    candidates = segments.reset_index(names='segment').merge(tss, on='contig')
    candidates['is_after'] = (candidates['tss'] > candidates['start']) | (
        (candidates['tss'] == candidates['start'])
        & (candidates['start'] == candidates['end'])
    )
    candidates['distance'] = candidates['start'] - candidates['tss'] - 1
    candidates.loc[candidates['is_after'], 'distance'] = (
        candidates['tss'] - candidates['end'] - 1
    )
    nearest_tss = candidates.sort_values(
        ['distance', 'is_after'],
        ascending=[True, False],
    ).drop_duplicates('segment')
    return (
        nearest_tss[['variant', 'geneId', 'transcriptId']]
        .drop_duplicates()
        .assign(majorConsequence=NEAREST_TSS)
    )


BREAKPOINT_SV_TYPES = ('INS', 'BND', 'CTX')
MIN_RECIPROCAL_OVERLAP = 0.5
MAX_INSERTION_DISTANCE = 100
MIN_INSERTION_RATIO = 0.1
MAX_INSERTION_RATIO = 10


def match_gnomad_af(variants_df, gnomad_df):
    # Implementation of gatk-sv's AnnotateExternalAFPerShard: https://github.com/broadinstitute/gatk-sv/blob/main/wdl/AnnotateExternalAFPerShard.wdl
    # Changes from base implementation:
    #     - INS / BND multi-candidate selector: replace R2's vestigial col-21 (MID_AF) sort with a deterministic
    #       content-based rule (smallest INS_dis, then |INS_ratio - 1| nearest 0, then lex-smallest ref_svid)
    #     - BND ratio filter dropped: DRAGEN BNDs lack SVLEN; INS_ratio is always None
    #     - CNV tie-break by lex-smallest ref_svid instead of R1's input-order pick

    variants_df['END'] = variants_df['END'].astype(int)
    variants_df['SVLEN'] = pd.to_numeric(variants_df['SVLEN'])
    variant_is_breakpoint = variants_df['SVTYPE'].isin(BREAKPOINT_SV_TYPES)
    gnomad_is_breakpoint = gnomad_df['SVTYPE'].isin(BREAKPOINT_SV_TYPES)

    matches = pd.concat(
        [
            _best_overlap_matches(
                variants_df[~variant_is_breakpoint],
                gnomad_df[~gnomad_is_breakpoint],
            ),
            _best_breakpoint_matches(
                variants_df[variant_is_breakpoint],
                gnomad_df[gnomad_is_breakpoint],
            ),
        ],
    )

    af_columns = [c for c in gnomad_df.columns if c not in variants_df.columns]
    return (
        matches.set_index('ID_variant')[['ID_gnomad', *af_columns]]
        .rename(columns={'ID_gnomad': 'id'})
        .to_dict('index')
    )


def _closest_pairs(variants_df, gnomad_df):
    pairs = variants_df.merge(
        gnomad_df,
        on=['#CHROM', 'SVTYPE'],
        suffixes=('_variant', '_gnomad'),
    )
    pairs['distance'] = (pairs['POS_gnomad'] - pairs['END_variant']).clip(
        lower=pairs['POS_variant'] - pairs['END_gnomad'],
    ) + 1
    pairs.loc[pairs['POS_variant'] == pairs['END_variant'], 'distance'] -= 1
    pairs.loc[pairs['POS_gnomad'] == pairs['END_gnomad'], 'distance'] -= 1
    pairs['distance'] = pairs['distance'].clip(lower=0)
    return pairs[
        pairs['distance'] == pairs.groupby('ID_variant')['distance'].transform('min')
    ]


def _best_overlap_matches(variants_df, gnomad_df):
    pairs = _closest_pairs(
        variants_df.replace({'SVTYPE': {'CPX': 'INV'}}),
        gnomad_df.replace({'SVTYPE': {'CPX': 'INV'}}),
    )
    overlap = pairs['END_variant'].clip(upper=pairs['END_gnomad']) - pairs[
        'POS_variant'
    ].clip(lower=pairs['POS_gnomad'])
    svlen = pairs[['SVLEN_variant', 'SVLEN_gnomad']].max(axis=1, skipna=False)
    pairs = pairs.assign(reciprocal_overlap=(overlap / svlen).where(svlen > 0, 0.0))
    best = pairs.sort_values(
        ['reciprocal_overlap', 'ID_gnomad'],
        ascending=[False, True],
    ).drop_duplicates('ID_variant')
    return best[best['reciprocal_overlap'] > MIN_RECIPROCAL_OVERLAP]


def _best_breakpoint_matches(variants_df, gnomad_df):
    pairs = _closest_pairs(
        variants_df.replace({'SVTYPE': {'CTX': 'BND'}}).assign(
            END=variants_df['POS'] + 1,
        ),
        gnomad_df.replace({'SVTYPE': {'CTX': 'BND'}}),
    )
    has_svlen = (pairs['SVLEN_gnomad'] > 0) & (pairs['SVLEN_variant'] > 0)
    ins_ratio = (pairs['SVLEN_gnomad'] / pairs['SVLEN_variant']).where(has_svlen)
    pairs['ratio_dist'] = (ins_ratio - 1).abs().fillna(float('inf'))
    pairs['ins_dis'] = (pairs['POS_gnomad'] - pairs['POS_variant']).abs()
    survivors = pairs[
        (pairs['ins_dis'] < MAX_INSERTION_DISTANCE)
        & (
            (pairs['SVTYPE'] == 'BND')
            | ((ins_ratio > MIN_INSERTION_RATIO) & (ins_ratio < MAX_INSERTION_RATIO))
        )
    ]
    return survivors.sort_values(
        ['ins_dis', 'ratio_dist', 'ID_gnomad'],
    ).drop_duplicates('ID_variant')


MIN_STRVCTRE_LENGTH = 49
MAX_STRVCTRE_LENGTH = 3000000
MAX_PHYLOP_LENGTH = 1000000
MIN_CDS_FRACTION = 0.25
TOP_N = 400


def run_strvctvre(df, phylop_file):
    # Implementation of StrVCTVRE: https://github.com/andrewSharo/StrVCTVRE/blob/master/StrVCTVRE.py

    df = df[['#CHROM', 'POS', 'END', 'SVTYPE']]
    df['DEL'] = df['SVTYPE'] == 'DEL'
    df = df[df['DEL'] | (df['SVTYPE'] == 'DUP')]
    df['END'] = df['END'].astype(int)
    df['length'] = df['END'] - df['POS']
    df = df[df['length'] > MIN_STRVCTRE_LENGTH]

    exon_overlap = _bed_overlap(
        df,
        'loading_pipeline/var/strvctre/exons_Appris_featurized_transcript_Chr1-Y_loeuf.sorted.bed',
        ['gene', 'exonRank', 'skippable', 'exonsInGene', 'const', 'pLI', 'loeuf'],
    )
    df = df[df.index.isin(exon_overlap.index)]

    scores = dict.fromkeys(df.index, 1.0)

    df = df[df['length'] < MAX_STRVCTRE_LENGTH]
    if df.empty:
        return scores

    df = _add_exon_features(df, exon_overlap)
    df = _add_phylop_features(df, phylop_file)
    df = _add_tad_features(df)
    df = _add_cds_features(df)
    df = _add_usage_features(df)

    df['path'] = _predict_pathogenicity(df)
    scores.update(
        {
            variant: round(path, 3)
            for variant, path in zip(df.index, df['path'], strict=False)
        },
    )

    return scores


def _features_overlap(df, features, window=0):
    overlap = df[['#CHROM', 'POS', 'END']].join(
        features.set_index('feature_chrom'),
        on='#CHROM',
        how='inner',
    )
    return overlap[
        (overlap['POS'] - window < overlap['feature_end'])
        & (overlap['END'] + window > overlap['feature_start'])
    ]


def _bed_overlap(df, path, columns, window=0):
    features = pd.read_csv(
        path,
        sep='\t',
        names=['feature_chrom', 'feature_start', 'feature_end', *columns],
    )
    return _features_overlap(df, features, window)


def _add_aggregates(df, overlap, **features):
    aggregated = overlap.groupby(level=0).agg(
        **{name: (column, func) for name, (column, func, _) in features.items()},
    )
    fill_values = {
        name: default
        for name, (_, _, default) in features.items()
        if default is not None
    }
    return df.join(aggregated).fillna(fill_values)


def _predict_pathogenicity(df):
    model = np.load('loading_pipeline/var/strvctre/rfTrainedAllChromsPy3.npz')
    features = df[model['feature_names']].to_numpy(dtype=np.float32)
    nodes = np.tile(model['roots'], (len(features), 1))
    rows = np.arange(len(features))[:, None]
    for _ in range(int(model['max_depth'])):
        left = model['children_left'][nodes]
        go_left = features[rows, model['feature'][nodes]] <= model['threshold'][nodes]
        nodes = np.where(
            left == -1,
            nodes,
            np.where(go_left, left, model['children_right'][nodes]),
        )
    leaf_proba = model['proba'][nodes]
    total = np.zeros(len(features))
    for tree in range(leaf_proba.shape[1]):
        total += leaf_proba[:, tree]
    return total / leaf_proba.shape[1]


def _add_exon_features(df, exon_overlap):
    return _add_aggregates(
        df,
        exon_overlap,
        numExonsFinal=('feature_start', 'size', None),
        allSkippable=('skippable', 'all', None),
        lowestExonRank=('exonRank', 'min', None),
        lowestExonsInGene=('exonsInGene', 'min', None),
        anyConstExon=('const', 'max', None),
        pLIMax=('pLI', 'max', None),
        loeufMin=('loeuf', 'min', None),
    )


def _add_phylop_features(df, phylop_file):
    starts = df['POS'].astype(int).to_numpy()
    ends = df['END'].astype(int).to_numpy()
    cons = np.empty(len(df))
    for chrom, positions in df.groupby('#CHROM').indices.items():
        phylop = pd.read_parquet(
            phylop_file,
            filters=[('chrom', '==', chrom)],
            columns=['phylop'],
        )['phylop'].to_numpy()
        for i in positions:
            start, end = starts[i], ends[i]
            if end - start > MAX_PHYLOP_LENGTH:
                y = np.array([15.0])
            elif start >= end or end > len(phylop):
                y = np.array([0.5])
            else:
                y = np.nan_to_num(phylop[start:end].astype(np.float64))
            cons[i] = np.mean(y[np.argsort(y)[-TOP_N:]])
    df['phyloP'] = cons
    return df


def _add_tad_features(df):
    tad_overlap = _bed_overlap(
        df,
        'loading_pipeline/var/strvctre/rep12tadsMergedhg38.bed',
        ['strength'],
    )
    return _add_aggregates(df, tad_overlap, maxStrength=('strength', 'max', 0))


def _add_cds_features(df):
    cds_overlap = _bed_overlap(
        df,
        'loading_pipeline/var/strvctre/exons_CDS_Chr1-Y.sorted.bed',
        ['CDSLength', 'size', 'exonRank', 'strand', 'gene', 'cdsCount', 'pLI', 'loeuf'],
    )

    cds_overlap = cds_overlap.sort_values('exonRank')
    group_columns = [
        'POS',
        'END',
        'feature_start',
        'feature_end',
        'strand',
        'cdsCount',
        'size',
    ]
    variant_gene_groups = cds_overlap.groupby([cds_overlap.index, 'gene'])[
        group_columns
    ]
    first = variant_gene_groups.transform('first')
    last = variant_gene_groups.transform('last')
    overhang = (first['POS'] - first['feature_start']).where(
        first['strand'] == 1,
        first['feature_end'] - first['END'],
    )
    cds_overlap['early'] = first['cdsCount'] + overhang.clip(lower=0)

    plus_late = (last['END'] - last['feature_start']).where(
        last['END'] <= last['feature_end'],
        last['size'],
    )
    minus_late = (last['feature_end'] - last['POS']).where(
        last['POS'] >= last['feature_start'],
        last['size'],
    )
    cds_overlap['late'] = last['cdsCount'] + plus_late.where(
        last['strand'] == 1,
        minus_late,
    )

    cds_overlap['cdsFracStart'] = cds_overlap['early'] / cds_overlap['CDSLength']
    cds_overlap['cdsFracEnd'] = cds_overlap['late'] / cds_overlap['CDSLength']
    cds_overlap['cdsFrac'] = (cds_overlap['late'] - cds_overlap['early']) / cds_overlap[
        'CDSLength'
    ]

    covers_start_or_quarter = (cds_overlap['cdsFracStart'] == 0) | (
        cds_overlap['cdsFrac'] > MIN_CDS_FRACTION
    )
    cds_overlap['pLI25'] = cds_overlap['pLI'].where(covers_start_or_quarter)
    cds_overlap['loeuf25'] = cds_overlap['loeuf'].where(covers_start_or_quarter)

    return _add_aggregates(
        df,
        cds_overlap,
        cdsFracStartMin=('cdsFracStart', 'min', 2),
        cdsFracEndMax=('cdsFracEnd', 'max', -1),
        cdsFracMax=('cdsFrac', 'max', -1),
        pLI_max25_ID=('pLI25', 'max', -1),
        loeuf_min25_ID=('loeuf25', 'min', 3),
    )


def _add_usage_features(df):
    usage = pd.read_csv(
        'loading_pipeline/var/strvctre/summary_exon_usage_hg38.sorted.bed',
        sep='\t',
        names=['feature_chrom', 'feature_start', 'feature_end', 'avgUsage', 'avgExp'],
    )
    usage_overlap = _features_overlap(df, usage)
    if usage_overlap.empty:
        usage_overlap = _features_overlap(df, usage, window=1000)
    if usage_overlap.empty:
        return df.assign(topUsage=usage.avgUsage.median(), topExp=usage.avgExp.median())

    df = _add_aggregates(
        df,
        usage_overlap,
        topUsage=('avgUsage', lambda x: x.nlargest(TOP_N).mean(), None),
        topExp=('avgExp', lambda x: x.nlargest(TOP_N).mean(), None),
    )
    return df.fillna(
        {'topExp': df['topExp'].median(), 'topUsage': df['topUsage'].median()},
    )
