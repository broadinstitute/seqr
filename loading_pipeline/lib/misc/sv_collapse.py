import pandas as pd

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
SIZEMIN = 50
DEFAULT_REFDIST = 500
DEFAULT_PCTSIZE = 0.95
DEFAULT_PCTOVL = 0.0
BREAKEND_TYPES = ('BND', 'CPX', 'CTX')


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
    diff = rows['SVLEN'] * (1 - pctsize)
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
    if candidates['POS2'].notna().any():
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


def _collapse_group(
    df,
    group,
    svtype,
    keep,
    one_call_per_sample,
    next_cluster_id,
    refdist=DEFAULT_REFDIST,
    pctsize=DEFAULT_PCTSIZE,
    pctovl=DEFAULT_PCTOVL,
):
    sort_columns = ['POS', 'SVLEN', 'REF']
    ascending = [True, False, False]
    if keep == 'maxqual':
        group = group.assign(QUAL=group['QUAL'].astype(int))
        sort_columns = ['QUAL', *sort_columns]
        ascending = [False, *ascending]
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
                score=score,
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


def sv_collapse(df, *, type_params, keep='first', samples=None):
    df['END'] = df['END'].astype(int)
    df['SVLEN'] = df['SVLEN'].fillna(df['END'] - df['POS'] + 1).astype(int).abs()
    df['SVLEN'] = df['SVLEN'].mask(df['SVTYPE'].isin(['BND', 'CTX']))
    for column in ('CPX_TYPE', 'CHR2', 'POS2', 'END2'):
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
        for group in _groups(rows, svtype, **type_params[svtype]):
            next_cluster_id = _collapse_group(
                df,
                group,
                svtype,
                keep,
                one_call_per_sample,
                next_cluster_id,
                **type_params[svtype],
            )
    return df
