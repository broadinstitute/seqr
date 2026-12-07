import pandas as pd

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
SIZEMIN = 50
DEFAULT_REFDIST = 500
DEFAULT_PCTSIZE = 0.95
DEFAULT_PCTOVL = 0.0
BND_MATE = r'[\[\]](?P<chrom>[^\[\]:]+):(?P<pos>\d+)[\[\]]'


def _annotate(df):
    info = df.reindex(columns=['END', 'SVLEN']).astype('string')
    df['start'] = df['POS'] - 1
    end = pd.to_numeric(info['END'], errors='coerce')
    df['end'] = end.where(end >= df['POS'], df['start'] + df['REF'].str.len())
    df['end'] = df['end'].astype(int)
    svlen = info['SVLEN'].dropna().str.split(',').str[0].astype(int).abs()
    df['size'] = svlen.reindex(df.index).fillna(df['end'] - df['start'])
    df['size'] = df['size'].mask(df['SVTYPE'] == 'BND', 0).astype(int)


def _split_large_groups(rows, keys, lo, hi, name):
    large = rows.groupby(keys)['start'].transform('size') >= SUB_CHUNK_THRESHOLD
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
        & ((df['SVTYPE'] == 'BND') | (df['size'] >= SIZEMIN))
    ].groupby('SVTYPE', sort=False)


def _groups(rows, svtype, refdist=DEFAULT_REFDIST, pctsize=DEFAULT_PCTSIZE, **_):
    new_chrom = rows['#CHROM'].ne(rows['#CHROM'].shift())
    chrom_run = new_chrom.cumsum()
    prev_end = rows.groupby(chrom_run)['end'].cummax().groupby(chrom_run).shift()
    new_chunk = new_chrom | (rows['start'] > prev_end + refdist)
    rows = rows.assign(chunk=new_chunk.cumsum())

    signed_size = -rows['size'] if svtype == 'DEL' else rows['size']
    diff = rows['size'] * (1 - pctsize)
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
        rows['start'] - refdist,
        rows['end'] + refdist,
        'dist_group',
    )
    for _, group in rows.groupby(['chunk', 'size_group', 'dist_group'], sort=False):
        yield group


def _genotype_masks(candidates, samples):
    format_keys = candidates['FORMAT'].str.split(':')
    if not format_keys.map(lambda keys: 'GT' in keys).all():
        msg = 'FORMAT is missing GT'
        raise ValueError(msg)
    return pd.DataFrame(
        {
            sample: pd.Series(
                [
                    dict(zip(keys, values, strict=False))
                    for keys, values in zip(
                        format_keys,
                        candidates[sample].str.split(':'),
                        strict=True,
                    )
                ],
                index=candidates.index,
            )
            .str.get('GT')
            .str.contains(r'(?:^|[/|])1(?:$|[/|])', na=False)
            for sample in samples
        },
        index=candidates.index,
    )


def _bnd_is_match(candidates, base_idx):
    alt = candidates['ALT'].str.split(',').str[0]
    mate = alt.str.extract(BND_MATE)
    mate_chrom = mate['chrom']
    mate_pos = pd.to_numeric(mate['pos'])
    direction = pd.Series(None, index=candidates.index, dtype=object).case_when(
        [
            (alt.str.startswith('[') | alt.str.endswith('['), 'left'),
            (alt.str.startswith(']') | alt.str.endswith(']'), 'right'),
        ],
    )
    strand = pd.Series(None, index=candidates.index, dtype=object).case_when(
        [
            (~alt.str[0].isin(['[', ']']), 'direct'),
            (~alt.str[-1].isin(['[', ']']), 'complement'),
        ],
    )
    invalid = mate_chrom.isna() | direction.isna() | strand.isna()
    if invalid.any():
        msg = f'Invalid BND ALT format: {alt[invalid].iloc[0]}'
        raise ValueError(msg)
    ci = candidates.reindex(columns=['CIPOS', 'CIEND']).astype('string')
    cipos = ci['CIPOS'].str.split(',').str[1].astype(float).abs().fillna(0)
    ciend = ci['CIEND'].str.split(',').str[1].astype(float).abs().fillna(0)
    pos_lo = candidates['POS'] - BND_DIST - cipos
    pos_hi = candidates['POS'] + BND_DIST + cipos
    mate_lo = mate_pos - BND_DIST - ciend
    mate_hi = mate_pos + BND_DIST + ciend
    return (
        candidates['#CHROM'].eq(candidates['#CHROM'].iat[base_idx])
        & (
            pos_lo.clip(lower=pos_lo.iat[base_idx])
            < pos_hi.clip(upper=pos_hi.iat[base_idx])
        )
        & mate_chrom.eq(mate_chrom.iat[base_idx])
        & (
            mate_lo.clip(lower=mate_lo.iat[base_idx])
            < mate_hi.clip(upper=mate_hi.iat[base_idx])
        )
        & direction.eq(direction.iat[base_idx])
        & strand.eq(strand.iat[base_idx])
    )


def _is_match(candidates, base_idx, svtype, refdist, pctsize, pctovl):  # noqa: PLR0913
    base = candidates.iloc[base_idx]
    half_size = candidates['size'] // 2 if svtype == 'INS' else 0
    inflated_start = candidates['start'] - half_size
    inflated_end = candidates['end'] + half_size
    base_size = max(base['size'], 1)
    candidate_sizes = candidates['size'].clip(lower=1)
    sizesim = candidate_sizes.clip(upper=base_size) / candidate_sizes.clip(
        lower=base_size,
    )
    overlap = inflated_end.clip(upper=inflated_end.iat[base_idx])
    overlap -= inflated_start.clip(lower=inflated_start.iat[base_idx])
    longest = (inflated_end - inflated_start).clip(
        lower=inflated_end.iat[base_idx] - inflated_start.iat[base_idx],
    )
    recovl = (overlap / longest).where(overlap > 0, 0)
    is_match = (
        (
            candidates['start'].clip(lower=base['start'] - refdist)
            < candidates['end'].clip(upper=base['end'] + refdist)
        )
        & (sizesim >= pctsize)
        & (recovl >= pctovl)
    )
    return is_match, sizesim


def _collapse_group(  # noqa: PLR0913
    df,
    group,
    svtype,
    keep,
    gt,
    samples,
    next_cluster_id,
    refdist=DEFAULT_REFDIST,
    pctsize=DEFAULT_PCTSIZE,
    pctovl=DEFAULT_PCTOVL,
):
    sort_columns = ['POS', 'size', 'REF']
    ascending = [True, False, False]
    if keep == 'maxqual':
        group = group.assign(QUAL=group['QUAL'].astype(int))
        sort_columns = ['QUAL', *sort_columns]
        ascending = [False, *ascending]
    candidates = group.sort_values(
        ['size', *sort_columns],
        ascending=[True, *ascending],
        kind='stable',
    ).reset_index(names='label')

    masks = _genotype_masks(candidates, samples) if gt != 'off' else None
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
        if svtype == 'BND':
            is_match = _bnd_is_match(candidates, base_idx)
            sizesim = None
        else:
            is_match, sizesim = _is_match(
                candidates,
                base_idx,
                svtype,
                refdist,
                pctsize,
                pctovl,
            )

        cluster_mask = masks.iloc[base_idx].copy() if masks is not None else None
        matches = []
        for checks in (
            range(base_idx - 1, -1, -1),
            range(base_idx + 1, len(candidates)),
        ):
            for check in checks:
                if not available.iat[check]:
                    continue
                matched = is_match.iat[check]
                if matched and gt != 'off':
                    if (cluster_mask & masks.iloc[check]).any():
                        matched = False
                    else:
                        cluster_mask |= masks.iloc[check]
                if matched:
                    available.iat[check] = False
                    matches.append(candidates['label'].iat[check])
                elif sizesim is not None and sizesim.iat[check] < pctsize:
                    break
        if matches:
            df.loc[[base['label'], *matches], 'cluster_id'] = next_cluster_id
            next_cluster_id += 1
    return next_cluster_id


def collapse(df, *, type_params, keep='first', gt='off'):
    samples = df.columns[df.columns.get_loc('FORMAT') + 1 :]
    _annotate(df)
    df['cluster_id'] = None
    next_cluster_id = 0
    for svtype, rows in _clustered_rows(df, type_params):
        for group in _groups(rows, svtype, **type_params[svtype]):
            next_cluster_id = _collapse_group(
                df,
                group,
                svtype,
                keep,
                gt,
                samples,
                next_cluster_id,
                **type_params[svtype],
            )
    df = df.drop(columns=['start', 'end', 'size'])
    return df
