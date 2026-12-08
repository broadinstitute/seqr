import pandas as pd

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
SIZEMIN = 50
DEFAULT_REFDIST = 500
DEFAULT_PCTSIZE = 0.95
DEFAULT_PCTOVL = 0.0
BREAKEND_TYPES = ('BND', 'CPX', 'CTX')
MIN_INS_END_LENGTH = 20
MIN_INS_LENGTH_RATIO = 0.8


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


def _bnd_match_and_score(candidates, base_idx):
    ci = candidates.reindex(columns=['CIPOS', 'CIEND']).astype('string')
    cipos = ci['CIPOS'].str.split(',').str[1].astype(float).abs().fillna(0)
    ciend = ci['CIEND'].str.split(',').str[1].astype(float).abs().fillna(0)
    is_match = _bnd_within_window(candidates['POS'], cipos, base_idx)
    is_match &= _bnd_within_window(candidates['END'], ciend, base_idx)
    if 'POS2' in candidates and candidates['POS2'].notna().any():
        is_match &= _bnd_within_window(candidates['POS2'].astype(int), 0, base_idx)
        is_match &= _bnd_within_window(candidates['END2'].astype(int), 0, base_idx)

    distance = (candidates['POS'] - candidates['POS'].iat[base_idx]).abs()
    distance += (candidates['END'] - candidates['END'].iat[base_idx]).abs()
    score = (1 - distance / (4 * BND_DIST)).clip(lower=0)

    return is_match, score


def _match_and_score(candidates, base_idx, svtype, sizesim, refdist, pctovl):
    base = candidates.iloc[base_idx]
    half_size = candidates['SVLEN'] // 2 if svtype == 'INS' else 0
    inflated_start = candidates['POS'] - half_size
    inflated_end = candidates['END'] + half_size + 1
    overlap = inflated_end.clip(upper=inflated_end.iat[base_idx])
    overlap -= inflated_start.clip(lower=inflated_start.iat[base_idx])
    longest = (inflated_end - inflated_start).clip(
        lower=inflated_end.iat[base_idx] - inflated_start.iat[base_idx],
    )
    recovl = (overlap / longest).where(overlap > 0, 0)
    is_match = (
        (
            candidates['POS'].clip(lower=base['POS'] - refdist)
            < candidates['END'].clip(upper=base['END'] + refdist) + 1
        )
        & (recovl >= pctovl)
    )
    return is_match, sizesim + recovl


def _get_sort(keep):
    sort_columns = ['POS', 'SVLEN']
    ascending = [True, False]
    if keep == 'maxqual':
        sort_columns = ['QUAL', *sort_columns]
        ascending = [False, *ascending]
    return sort_columns, ascending


def _collapse_group(
    df,
    group,
    next_cluster_id,
    svtype,
    keep,
    one_call_per_sample,
    unsized=False,
    refdist=DEFAULT_REFDIST,
    pctsize=DEFAULT_PCTSIZE,
    pctovl=DEFAULT_PCTOVL,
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
        base = candidates.iloc[base_idx]
        sizesim = _sizesim(candidates, base_idx)
        if svtype in BREAKEND_TYPES:
            is_match, score = _bnd_match_and_score(candidates, base_idx)
        elif unsized:
            is_match = (candidates['POS'] - candidates['POS'].iat[base_idx]).abs() <= refdist
            has_end = candidates[['LEFT_SVINSLEN', 'RIGHT_SVINSLEN']].astype(float) >= MIN_INS_END_LENGTH
            score = (has_end & has_end.iloc[base_idx]).any(axis=1).astype(int)
        else:
            is_match, score = _match_and_score(
                candidates,
                base_idx,
                svtype,
                sizesim,
                refdist,
                pctovl,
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

        if one_call_per_sample:
            ranked = candidates.iloc[matches]
            ranked = ranked.assign(
                score=score.iloc[matches],
                start_distance=(ranked['POS'] - base['POS']).abs(),
                end_distance=(ranked['END'] - base['END']).abs(),
            ).sort_values(
                ['score', 'start_distance', 'end_distance'],
                ascending=[False, True, True],
                kind='stable',
            )
            is_best = ~ranked['sample_id'].duplicated()
            matches = ranked.index[is_best & ranked['sample_id'].ne(base['sample_id'])]

        available.iloc[[base_idx, *matches]] = False
        if len(matches):
            labels = candidates['label'].iloc[matches]
            df.loc[[base['label'], *labels], 'cluster_id'] = next_cluster_id
            next_cluster_id += 1
    return next_cluster_id


def _collapse_unsized_to_sized_ins(
    df,
    rows,
    next_cluster_id,
    svtype,
    keep,
    one_call_per_sample,
    refdist=DEFAULT_REFDIST,
):
    sized = rows[rows['SVLEN'].notna()]
    sort_columns, ascending = _get_sort(keep)
    kept = sized.sort_values(sort_columns, ascending=ascending, kind='stable')
    kept = kept[kept['cluster_id'].isna() | ~kept['cluster_id'].duplicated()]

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
            pairs['SVLEN_kept'].ge(MIN_INS_END_LENGTH)
            & longest.ge(MIN_INS_END_LENGTH)
        ).astype(int),
        distance=(pairs['POS'] - pairs['POS_kept']).abs(),
    )
    is_valid = (
        pairs['distance'].le(refdist)
        & pairs['SVLEN_kept'].ge(MIN_INS_LENGTH_RATIO * longest.fillna(0))
    )
    if one_call_per_sample:
        clustered = rows[rows['cluster_id'].notna()]
        in_cluster = pairs.set_index(['cluster_id_kept', 'sample_id']).index.isin(
            clustered.set_index(['cluster_id', 'sample_id']).index,
        )
        is_valid &= ~in_cluster & pairs['sample_id'].ne(pairs['sample_id_kept'])

    pairs = pairs[is_valid].sort_values(
        ['score', 'distance', 'ID', 'ID_kept'],
        ascending=[False, True, False, False],
    )
    pairs = pairs.drop_duplicates('label')
    if one_call_per_sample:
        pairs = pairs.drop_duplicates(['kept_label', 'sample_id'])

    new_clusters = pairs.loc[pairs['cluster_id_kept'].isna(), 'kept_label'].unique()
    df.loc[new_clusters, 'cluster_id'] = range(
        next_cluster_id,
        next_cluster_id + len(new_clusters),
    )
    kept_labels = pairs.set_index('label')['kept_label']
    df.loc[kept_labels.index, 'cluster_id'] = kept_labels.map(df['cluster_id'])
    return next_cluster_id + len(new_clusters)


def _collapse_ins_group(
    df,
    group,
    next_cluster_id,
    *args,
    refdist=DEFAULT_REFDIST,
    **kwargs,
):
    next_cluster_id = _collapse_group(
        df,
        group[group['SVLEN'].notna()],
        next_cluster_id,
        *args,
        refdist=refdist,
        **kwargs,
    )

    next_cluster_id = _collapse_unsized_to_sized_ins(
        df,
        df.loc[group.index],
        next_cluster_id,
        *args,
        refdist=refdist,
    )

    return _collapse_group(
        df,
        group[group['SVLEN'].isna() & df.loc[group.index, 'cluster_id'].isna()],
        next_cluster_id,
        *args,
        unsized=True,
        refdist=refdist,
        **kwargs,
    )


def sv_collapse(df, *, type_params, keep='first', samples=None):
    is_sizeless = df['SVTYPE'].isin(['BND', 'CTX'])
    is_sizeless |= (df['SVTYPE'] == 'INS') & df['SVLEN'].isna()
    df['QUAL'] = df['QUAL'].astype(int)
    df['END'] = df['END'].astype(int)
    df['SVLEN'] = df['SVLEN'].fillna(df['END'] - df['POS'] + 1).astype(int).abs()
    df['SVLEN'] = df['SVLEN'].mask(is_sizeless)
    for column in ('CPX_TYPE', 'CHR2'):
        if column not in df:
            df[column] = None
    cpx = df[df['SVTYPE'] == 'CPX']
    if not cpx.empty:
        df.loc[cpx.index, 'SVLEN'] = (cpx['POS'] - cpx['POS2'].astype(int)).where(
            cpx['CPX_TYPE'].str.contains('__POS'),
            (cpx['END2'].astype(int) - cpx['END']).abs(),
        )

    one_call_per_sample = samples is not None
    if one_call_per_sample:
        df['sample_id'] = df.apply(
            lambda row: next(
                sample
                for sample in samples
                if '1' in row[sample].split(':')[row['FORMAT'].split(':').index('GT')]
            ),
            axis=1,
        )

    df['cluster_id'] = None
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
        for group in _groups(rows, svtype, **type_params[svtype]):
            next_cluster_id = collapse(
                df,
                group,
                next_cluster_id,
                svtype,
                keep,
                one_call_per_sample,
                **type_params[svtype],
            )
    return df
