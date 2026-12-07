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


def _clustered_rows(df, type_params):
    # TODO if clustering only run after symbolic ALT norm, clean up
    alt = df['ALT'].str.split(',').str[0].mask(df['ALT'] == '.')
    return df[
        df['SVTYPE'].isin(list(type_params))
        & alt.notna()
        & alt.ne('*')
        & alt.str[0].ne('.')
        & alt.str[-1].ne('.')
        & (df['SVLEN'].isna() | (df['SVLEN'] >= SIZEMIN))
    ].sort_values('POS', kind='stable').groupby(
        ['SVTYPE', 'CPX_TYPE', '#CHROM', 'CHR2'],
        sort=False,
        dropna=False,
    )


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


def _bnd_is_match(candidates, base_idx, svtype):
    ci = candidates.reindex(columns=['CIPOS', 'CIEND']).astype('string')
    cipos = ci['CIPOS'].str.split(',').str[1].astype(float).abs().fillna(0)
    ciend = ci['CIEND'].str.split(',').str[1].astype(float).abs().fillna(0)
    pos_lo = candidates['POS'] - BND_DIST - cipos
    pos_hi = candidates['POS'] + BND_DIST + cipos
    mate_lo = candidates['END'] - BND_DIST - ciend
    mate_hi = candidates['END'] + BND_DIST + ciend
    is_match = (
        candidates['#CHROM'].eq(candidates['#CHROM'].iat[base_idx])
        & (
            pos_lo.clip(lower=pos_lo.iat[base_idx])
            < pos_hi.clip(upper=pos_hi.iat[base_idx])
        )
        & candidates['CHR2'].eq(candidates['CHR2'].iat[base_idx])
        & (
            mate_lo.clip(lower=mate_lo.iat[base_idx])
            < mate_hi.clip(upper=mate_hi.iat[base_idx])
        )
    )
    if svtype != 'BND':
        pos2 = candidates['POS2'].astype(int)
        end2 = candidates['END2'].astype(int)
        is_match &= ((pos2 - pos2.iat[base_idx]).abs() < 2 * BND_DIST) & (
            (end2 - end2.iat[base_idx]).abs() < 2 * BND_DIST
        )
    return is_match


def _is_match(candidates, base_idx, svtype, refdist, pctovl):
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
    return is_match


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
        available.iat[base_idx] = False
        base = candidates.iloc[base_idx]
        if svtype in BREAKEND_TYPES:
            is_match = _bnd_is_match(candidates, base_idx, svtype)
        else:
            is_match = _is_match(candidates, base_idx, svtype, refdist, pctovl)
        sizesim = _sizesim(candidates, base_idx)

        cluster_sample_ids = (
            {candidates['sample_id'].iat[base_idx]} if one_call_per_sample else None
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
                matched = is_match.iat[check]
                if matched and one_call_per_sample:
                    if candidates['sample_id'].iat[check] in cluster_sample_ids:
                        matched = False
                    else:
                        cluster_sample_ids.add(candidates['sample_id'].iat[check])
                if matched:
                    available.iat[check] = False
                    matches.append(candidates['label'].iat[check])
        if matches:
            df.loc[[base['label'], *matches], 'cluster_id'] = next_cluster_id
            next_cluster_id += 1
    return next_cluster_id


def sv_collapse(df, *, type_params, keep='first', one_call_per_sample=False):
    df['END'] = df['END'].astype(int)
    df['SVLEN'] = df['SVLEN'].fillna(df['END'] - df['POS'] + 1).astype(int).abs()
    df['SVLEN'] = df['SVLEN'].mask(df['SVTYPE'].isin(['BND', 'CTX']))
    for column in ('CPX_TYPE', 'CHR2'):
        if column not in df:
            df[column] = None
    cpx = df[df['SVTYPE'] == 'CPX']
    if not cpx.empty:
        df.loc[cpx.index, 'SVLEN'] = (cpx['POS'] - cpx['POS2'].astype(int)).where(
            cpx['CPX_TYPE'].str.contains('__POS'),
            (cpx['END2'].astype(int) - cpx['END']).abs(),
        )

    if one_call_per_sample:
        samples = df.columns[df.columns.get_loc('FORMAT') + 1:]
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
    for (svtype, *_), rows in _clustered_rows(df, type_params):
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
