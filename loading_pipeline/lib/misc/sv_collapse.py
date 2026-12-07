import pandas as pd

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
DEFAULT_TYPE_PARAMS = {'refdist': 500, 'pctsize': 0.95, 'pctovl': 0.0}
BND_MATE = r'[\[\]](?P<chrom>[^\[\]:]+):(?P<pos>\d+)[\[\]]'
SORT_ORDERS = {
    'first': (['pos', 'size', 'ref'], [True, False, False]),
    'maxqual': (['qual', 'pos', 'size', 'ref'], [False, True, False, False]),
}


def _annotate(df, type_params, sizemin):
    info = df.reindex(columns=['END', 'SVLEN', 'CIPOS', 'CIEND']).astype('string')
    alt = df['ALT'].str.split(',').str[0].mask(df['ALT'] == '.')
    svtype = df['SVTYPE']
    pos = df['POS'].astype(int)
    start = pos - 1
    end = pd.to_numeric(info['END'], errors='coerce')
    end = end.where(end >= pos, start + df['REF'].str.len()).astype(int)
    is_bnd = alt.str.contains(r'[\[\]]', na=False)
    var_type = svtype.mask(is_bnd, 'BND')
    svlen = info['SVLEN'].dropna().str.split(',').str[0].astype(int).abs()
    size = (
        svlen.reindex(df.index)
        .fillna(end - start)
        .mask(var_type == 'BND', 0)
        .astype(int)
    )
    half_size = (size // 2).where(var_type == 'INS', 0)
    mate = alt.where(is_bnd).str.extract(BND_MATE)
    joins_left = alt.str.startswith('[', na=False) | alt.str.endswith('[', na=False)
    joins_right = alt.str.startswith(']', na=False) | alt.str.endswith(']', na=False)
    direction = pd.Series(None, index=df.index, dtype=object).case_when(
        [(joins_left, 'left'), (joins_right, 'right')],
    )
    strand = pd.Series(None, index=df.index, dtype=object).case_when(
        [
            (~alt.str[0].isin(['[', ']']), 'direct'),
            (~alt.str[-1].isin(['[', ']']), 'complement'),
        ],
    )
    invalid_bnd = is_bnd & (mate['chrom'].isna() | direction.isna() | strand.isna())
    if invalid_bnd.any():
        msg = f'Invalid BND ALT format: {alt[invalid_bnd].iloc[0]}'
        raise ValueError(msg)

    format_keys = df['FORMAT'].str.split(':')
    if not format_keys.map(lambda keys: 'GT' in keys).all():
        msg = 'FORMAT is missing GT'
        raise ValueError(msg)
    genotype_masks = pd.DataFrame(
        {
            sample: pd.Series(
                [
                    dict(zip(keys, values, strict=False))
                    for keys, values in zip(
                        format_keys,
                        df[sample].str.split(':'),
                        strict=True,
                    )
                ],
                index=df.index,
            )
            .str.get('GT')
            .str.contains(r'(?:^|[/|])1(?:$|[/|])', na=False)
            for sample in df.columns[df.columns.get_loc('FORMAT') + 1 :]
        },
        index=df.index,
    )
    filtered = (
        ~svtype.isin(list(type_params))
        | alt.isna()
        | alt.eq('*')
        | alt.str[0].eq('.')
        | alt.str[-1].eq('.')
        | (~is_bnd & (size < sizemin))
    )
    return pd.DataFrame(
        {
            'chrom': df['#CHROM'],
            'pos': pos,
            'start': start,
            'end': end,
            'inflated_start': start - half_size,
            'inflated_end': end + half_size,
            'ref': df['REF'],
            'qual': pd.to_numeric(df['QUAL'], errors='coerce'),
            'svtype': svtype,
            'var_type': var_type,
            'is_bnd': is_bnd,
            'size': size,
            'filtered': filtered,
            **{
                key: svtype.map({t: p[key] for t, p in type_params.items()})
                for key in DEFAULT_TYPE_PARAMS
            },
            'cipos': info['CIPOS'].str.split(',').str[1].astype(float).abs().fillna(0),
            'ciend': info['CIEND'].str.split(',').str[1].astype(float).abs().fillna(0),
            'mate_chrom': mate['chrom'],
            'mate_pos': pd.to_numeric(mate['pos']),
            'direction': direction,
            'strand': strand,
        },
        index=df.index,
    ), genotype_masks


def _chunks(rec, max_refdist):
    base = rec[~rec['filtered']]
    new_chrom = base['chrom'].ne(base['chrom'].shift())
    chrom_run = new_chrom.cumsum()
    prev_max_end = base.groupby(chrom_run)['end'].cummax().groupby(chrom_run).shift()
    chunk_id = (new_chrom | (base['start'] > prev_max_end + max_refdist)).cumsum()
    chunk_id = chunk_id.reindex(rec.index).ffill().bfill().fillna(1)
    for _, chunk in rec.groupby(chunk_id, sort=False):
        yield chunk[~chunk['filtered']], chunk[chunk['filtered']]


def _merged_groups(chunk, lo, hi):
    order = pd.DataFrame({'lo': lo, 'hi': hi}).sort_values(['lo', 'hi'], kind='stable')
    group = (order['lo'] >= order['hi'].cummax().shift()).cumsum()
    return [chunk.loc[idx.index] for _, idx in order.groupby(group, sort=False)]


def _tree_size_chunker(chunks):
    for base, filtered in chunks:
        if len(base) < SUB_CHUNK_THRESHOLD:
            yield base, filtered
            continue
        yield base.iloc[:0], filtered
        signed_size = base['size'].where(base['var_type'] != 'DEL', -base['size'])
        diff = base['size'] * (1 - base['pctsize'])
        for group in _merged_groups(base, signed_size - diff, signed_size + diff):
            yield group, filtered.iloc[:0]


def _tree_dist_chunker(chunks):
    chunk_count = 0
    for base, filtered in chunks:
        if len(base) < SUB_CHUNK_THRESHOLD:
            chunk_count += 1
            yield base, filtered, chunk_count
            continue
        yield base.iloc[:0], filtered, chunk_count
        lo = base['start'] - base['refdist']
        hi = base['end'] + base['refdist']
        for group in _merged_groups(base, lo, hi):
            chunk_count += 1
            yield group, filtered.iloc[:0], chunk_count


def _collapse_chunk(base, filtered, chunk_id, keep, gt, genotype_masks):
    columns, ascending = SORT_ORDERS[keep]
    primary = base.sort_values(columns, ascending=ascending, kind='stable')
    sec = primary.sort_values('size', kind='stable').reset_index(names='label')
    linked = pd.Series(sec.index, index=sec['label'])[primary.index]
    masks = genotype_masks.loc[sec['label']].reset_index(drop=True)
    available = pd.Series(True, index=sec.index)
    clusters = []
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
        if b['is_bnd']:
            pos_lo = sec['pos'] - BND_DIST - sec['cipos']
            pos_hi = sec['pos'] + BND_DIST + sec['cipos']
            mate_lo = sec['mate_pos'] - BND_DIST - sec['ciend']
            mate_hi = sec['mate_pos'] + BND_DIST + sec['ciend']
            is_match = (
                sec['is_bnd']
                & sec['chrom'].eq(b['chrom'])
                & (
                    pos_lo.clip(lower=pos_lo.iat[s])
                    < pos_hi.clip(upper=pos_hi.iat[s])
                )
                & sec['mate_chrom'].eq(b['mate_chrom'])
                & (
                    mate_lo.clip(lower=mate_lo.iat[s])
                    < mate_hi.clip(upper=mate_hi.iat[s])
                )
                & sec['direction'].eq(b['direction'])
                & sec['strand'].eq(b['strand'])
            )
        else:
            overlap = sec['inflated_end'].clip(upper=b['inflated_end']) - sec[
                'inflated_start'
            ].clip(lower=b['inflated_start'])
            longest = (sec['inflated_end'] - sec['inflated_start']).clip(
                lower=b['inflated_end'] - b['inflated_start'],
            )
            recovl = (overlap / longest).where(overlap > 0, 0)
            is_match = (
                ~sec['is_bnd']
                & sec['svtype'].eq(b['svtype'])
                & (
                    sec['start'].clip(lower=b['start'] - b['refdist'])
                    < sec['end'].clip(upper=b['end'] + b['refdist'])
                )
                & (sizesim >= b['pctsize'])
                & (recovl >= b['pctovl'])
            )

        cluster_mask = masks.iloc[s].copy()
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
                elif sizesim.iat[check] < b['pctsize']:
                    break
        match_id = f'{chunk_id}.{len(clusters)}'
        clusters.append((b['label'], b['pos'], match_id, matches))

    clusters.extend(
        (label, pos, None, [])
        for label, pos in zip(filtered.index, filtered['pos'], strict=True)
    )
    return sorted(clusters, key=lambda cluster: cluster[1])


def collapse(df, *, type_params, sizemin=50, keep='first', gt='off'):
    type_params = {
        svtype: {**DEFAULT_TYPE_PARAMS, **params}
        for svtype, params in type_params.items()
    }
    max_refdist = max(params['refdist'] for params in type_params.values())
    rec, genotype_masks = _annotate(df, type_params, sizemin)
    chunks = _tree_dist_chunker(_tree_size_chunker(_chunks(rec, max_refdist)))
    indices, collapse_ids, match_ids = [], [], []
    for base, filtered, chunk_id in chunks:
        for label, _, match_id, matches in _collapse_chunk(
            base,
            filtered,
            chunk_id,
            keep,
            gt,
            genotype_masks,
        ):
            indices.append(label)
            collapse_ids.append(match_id if matches else None)
            match_ids.append(None)
            for match in matches:
                indices.append(match)
                collapse_ids.append(None)
                match_ids.append(match_id)
    return df.loc[indices].assign(CollapseId=collapse_ids, MatchId=match_ids)
