import pandas as pd

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
SIZEMIN = 50
BND_MATE = r'[\[\]](?P<chrom>[^\[\]:]+):(?P<pos>\d+)[\[\]]'
SORT_ORDERS = {
    'first': (['POS', 'size', 'REF'], [True, False, False]),
    'maxqual': (['QUAL', 'POS', 'size', 'REF'], [False, True, False, False]),
}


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
    # TODO if clustering is only run after symbolic ALT normalization, clean up alt checks
    alt = df['ALT'].str.split(',').str[0].mask(df['ALT'] == '.')
    return df[
        df['SVTYPE'].isin(list(type_params))
        & alt.notna()
        & alt.ne('*')
        & alt.str[0].ne('.')
        & alt.str[-1].ne('.')
        & ((df['SVTYPE'] == 'BND') | (df['size'] >= SIZEMIN))
    ].groupby('SVTYPE', sort=False)


def _groups(rows, refdist=500, pctsize=0.95, **_):
    new_chrom = rows['#CHROM'].ne(rows['#CHROM'].shift())
    chrom_run = new_chrom.cumsum()
    prev_end = rows.groupby(chrom_run)['end'].cummax().groupby(chrom_run).shift()
    new_chunk = new_chrom | (rows['start'] > prev_end + refdist)
    rows = rows.assign(chunk=new_chunk.cumsum())

    signed_size = rows['size'].where(rows['SVTYPE'] != 'DEL', -rows['size'])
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


def _genotype_masks(sec, samples):
    format_keys = sec['FORMAT'].str.split(':')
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
                        sec[sample].str.split(':'),
                        strict=True,
                    )
                ],
                index=sec.index,
            )
            .str.get('GT')
            .str.contains(r'(?:^|[/|])1(?:$|[/|])', na=False)
            for sample in samples
        },
        index=sec.index,
    )


def _bnd_fields(sec):
    alt = sec['ALT'].str.split(',').str[0]
    mate = alt.str.extract(BND_MATE)
    ci = sec.reindex(columns=['CIPOS', 'CIEND']).astype('string')
    fields = pd.DataFrame(
        {
            'mate_chrom': mate['chrom'],
            'mate_pos': pd.to_numeric(mate['pos']),
            'direction': pd.Series(None, index=sec.index, dtype=object).case_when(
                [
                    (alt.str.startswith('[') | alt.str.endswith('['), 'left'),
                    (alt.str.startswith(']') | alt.str.endswith(']'), 'right'),
                ],
            ),
            'strand': pd.Series(None, index=sec.index, dtype=object).case_when(
                [
                    (~alt.str[0].isin(['[', ']']), 'direct'),
                    (~alt.str[-1].isin(['[', ']']), 'complement'),
                ],
            ),
            'cipos': ci['CIPOS'].str.split(',').str[1].astype(float).abs().fillna(0),
            'ciend': ci['CIEND'].str.split(',').str[1].astype(float).abs().fillna(0),
        },
    )
    invalid = fields[['mate_chrom', 'direction', 'strand']].isna().any(axis=1)
    if invalid.any():
        msg = f'Invalid BND ALT format: {alt[invalid].iloc[0]}'
        raise ValueError(msg)
    return fields


def _collapse_group(  # noqa: PLR0913
    df,
    base,
    keep,
    gt,
    samples,
    next_cluster_id,
    refdist=500,
    pctsize=0.95,
    pctovl=0.0,
):
    columns, ascending = SORT_ORDERS[keep]
    primary = base.sort_values(
        columns,
        ascending=ascending,
        kind='stable',
        key=lambda col: (
            pd.to_numeric(col, errors='coerce') if col.name == 'QUAL' else col
        ),
    )
    sec = primary.sort_values('size', kind='stable').reset_index(names='label')
    linked = pd.Series(sec.index, index=sec['label'])[primary.index]
    is_bnd = sec['SVTYPE'] == 'BND'
    half_size = (sec['size'] // 2).where(sec['SVTYPE'] == 'INS', 0)
    inflated_start = sec['start'] - half_size
    inflated_end = sec['end'] + half_size
    bnd = _bnd_fields(sec[is_bnd]).reindex(sec.index)
    masks = _genotype_masks(sec, samples) if gt != 'off' else None
    available = pd.Series(True, index=sec.index)
    for s in linked:
        if not available.iat[s]:
            continue
        available.iat[s] = False
        b = sec.iloc[s]
        either_zero = (sec['size'] == 0) | (b['size'] == 0)
        sizes = pd.DataFrame(
            {
                'base': pd.Series(b['size'], index=sec.index).mask(
                    either_zero,
                    max(b['size'], 1),
                ),
                'candidate': sec['size'].mask(either_zero, sec['size'].clip(lower=1)),
            },
        )
        sizesim = sizes.min(axis=1) / sizes.max(axis=1)
        if is_bnd.iat[s]:
            pos_lo = sec['POS'] - BND_DIST - bnd['cipos']
            pos_hi = sec['POS'] + BND_DIST + bnd['cipos']
            mate_lo = bnd['mate_pos'] - BND_DIST - bnd['ciend']
            mate_hi = bnd['mate_pos'] + BND_DIST + bnd['ciend']
            is_match = (
                sec['#CHROM'].eq(b['#CHROM'])
                & (
                    pos_lo.clip(lower=pos_lo.iat[s])
                    < pos_hi.clip(upper=pos_hi.iat[s])
                )
                & bnd['mate_chrom'].eq(bnd['mate_chrom'].iat[s])
                & (
                    mate_lo.clip(lower=mate_lo.iat[s])
                    < mate_hi.clip(upper=mate_hi.iat[s])
                )
                & bnd['direction'].eq(bnd['direction'].iat[s])
                & bnd['strand'].eq(bnd['strand'].iat[s])
            )
        else:
            overlap = inflated_end.clip(upper=inflated_end.iat[s])
            overlap -= inflated_start.clip(lower=inflated_start.iat[s])
            longest = (inflated_end - inflated_start).clip(
                lower=inflated_end.iat[s] - inflated_start.iat[s],
            )
            recovl = (overlap / longest).where(overlap > 0, 0)
            is_match = (
                (
                    sec['start'].clip(lower=b['start'] - refdist)
                    < sec['end'].clip(upper=b['end'] + refdist)
                )
                & (sizesim >= pctsize)
                & (recovl >= pctovl)
            )

        cluster_mask = masks.iloc[s].copy() if masks is not None else None
        matches = []
        for checks in (range(s - 1, -1, -1), range(s + 1, len(sec))):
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
                    matches.append(sec['label'].iat[check])
                elif sizesim.iat[check] < pctsize:
                    break
        if matches:
            df.loc[[b['label'], *matches], 'cluster_id'] = next_cluster_id
            next_cluster_id += 1
    return next_cluster_id


def collapse(df, *, type_params, keep='first', gt='off'):
    samples = df.columns[df.columns.get_loc('FORMAT') + 1 :]
    _annotate(df)
    df['cluster_id'] = None
    next_cluster_id = 0
    for svtype, rows in _clustered_rows(df, type_params):
        for group in _groups(rows, **type_params[svtype]):
            next_cluster_id = _collapse_group(
                df,
                group,
                keep,
                gt,
                samples,
                next_cluster_id,
                **type_params[svtype],
            )
    df = df.drop(columns=['start', 'end', 'size'])
    return df
