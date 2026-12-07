import re
from collections import defaultdict
from functools import cmp_to_key

import pandas as pd

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
DEFAULT_TYPE_PARAMS = {'refdist': 500, 'pctsize': 0.95, 'pctovl': 0.0}


def _overlaps(s1, e1, s2, e2):
    return max(s1, s2) < min(e1, e2)


def _reciprocal_overlap(astart, aend, bstart, bend):
    ovl_start = max(astart, bstart)
    ovl_end = min(aend, bend)
    if ovl_start < ovl_end:
        return float(ovl_end - ovl_start) / max(aend - astart, bend - bstart)
    return 0


def _sizesim(size_a, size_b):
    if size_a == 0 or size_b == 0:
        if size_a == size_b:
            return 1
        size_a = max(size_a, 1)
        size_b = max(size_b, 1)
    return min(size_a, size_b) / float(max(size_a, size_b))


def _abs_int(value):
    try:
        return abs(int(value))
    except ValueError:
        return None


def _ci_upper(value):
    return None if pd.isna(value) else abs(int(str(value).split(',')[1]))


def _genotype_mask(fmt, sample_values):
    gt_idx = fmt.split(':').index('GT')
    return [
        '1' in re.split(r'[/|]', value.split(':')[gt_idx]) for value in sample_values
    ]


def _records(df, type_params):
    samples = list(df.columns[df.columns.get_loc('FORMAT') + 1 :])
    records = []
    for index, row in df.iterrows():
        alt = None if row['ALT'] == '.' else row['ALT'].split(',')[0]
        svtype = row['SVTYPE']
        pos = int(row['POS'])
        start = pos - 1
        end = row.get('END')
        end = int(end) if pd.notna(end) and int(end) >= pos else start + len(row['REF'])
        is_bnd = alt is not None and ('[' in alt or ']' in alt)
        var_type = 'BND' if is_bnd else svtype
        if var_type == 'BND':
            size = 0
        else:
            svlen = row.get('SVLEN')
            size = None if pd.isna(svlen) else _abs_int(str(svlen).split(',')[0])
            if size is None:
                size = end - start
        qual = row['QUAL']
        records.append(
            {
                'index': index,
                'chrom': row['#CHROM'],
                'pos': pos,
                'start': start,
                'end': end,
                'ref': row['REF'],
                'alt': alt,
                'qual': None if pd.isna(qual) or qual == '.' else float(qual),
                'svtype': svtype,
                'var_type': var_type,
                'is_bnd': is_bnd,
                'size': size,
                'filtered': svtype not in type_params
                or alt in (None, '*')
                or '.' in (alt[0], alt[-1]),
                **type_params.get(svtype, {}),
                'cipos': _ci_upper(row.get('CIPOS')),
                'ciend': _ci_upper(row.get('CIEND')),
                'genotype_mask': _genotype_mask(
                    row['FORMAT'],
                    [row[sample] for sample in samples],
                ),
            },
        )
    return records


def _boundaries(rec, ins_inflate=False):
    start = rec['start']
    end = rec['end']
    if ins_inflate and rec['var_type'] == 'INS':
        start -= rec['size'] // 2
        end += rec['size'] // 2
    return start, end


def _bnd_direction_strand(rec):
    bnd = rec['alt']
    if bnd.startswith('[') or bnd.endswith('['):
        direction = 'left'
    elif bnd.startswith(']') or bnd.endswith(']'):
        direction = 'right'
    else:
        msg = f'Invalid BND ALT format: {bnd}'
        raise ValueError(msg)
    if bnd[0] not in '[]':
        strand = 'direct'
    elif bnd[-1] not in '[]':
        strand = 'complement'
    else:
        msg = f'Invalid BND ALT format: {bnd}'
        raise ValueError(msg)
    return direction, strand


def _bnd_position(rec):
    match = re.search(r'[\[\]]([^\[\]:]+):(\d+)[\[\]]', rec['alt'])
    if not match:
        msg = f'Invalid BND ALT format: {rec["alt"]}'
        raise ValueError(msg)
    return match.group(1), int(match.group(2))


def _bnd_bounds(pos, ci):
    start = pos - BND_DIST
    end = pos + BND_DIST
    if ci is not None:
        start -= ci
        end += ci
    return start, end


def _bnd_match(base, other):
    if base['chrom'] != other['chrom']:
        return False
    if not _overlaps(
        *_bnd_bounds(base['pos'], base['cipos']),
        *_bnd_bounds(other['pos'], other['cipos']),
    ):
        return False
    b_pos2 = _bnd_position(base)
    c_pos2 = _bnd_position(other)
    if b_pos2[0] != c_pos2[0]:
        return False
    if not _overlaps(
        *_bnd_bounds(b_pos2[1], base['ciend']),
        *_bnd_bounds(c_pos2[1], other['ciend']),
    ):
        return False
    return _bnd_direction_strand(base) == _bnd_direction_strand(other)


def _var_match(base, other):
    if base['svtype'] != other['svtype']:
        return False
    bstart, bend = _boundaries(base)
    cstart, cend = _boundaries(other)
    if not _overlaps(
        bstart - base['refdist'],
        bend + base['refdist'],
        cstart,
        cend,
    ):
        return False
    if _sizesim(base['size'], other['size']) < base['pctsize']:
        return False
    astart, aend = _boundaries(base, ins_inflate=True)
    ostart, oend = _boundaries(other, ins_inflate=True)
    return _reciprocal_overlap(astart, aend, ostart, oend) >= base['pctovl']


def _match(base, other):
    if base['is_bnd']:
        return _bnd_match(base, other)
    return _var_match(base, other)


def _sort_length(b1, b2):
    if b1['size'] < b2['size']:
        return 1
    if b1['size'] > b2['size']:
        return -1
    if b1['ref'] < b2['ref']:
        return 1
    if b1['ref'] > b2['ref']:
        return -1
    return 0


def _sort_first(b1, b2):
    if b1['pos'] > b2['pos']:
        return 1
    if b1['pos'] < b2['pos']:
        return -1
    return _sort_length(b1, b2)


def _sort_maxqual(b1, b2):
    if b1['qual'] < b2['qual']:
        return 1
    if b1['qual'] > b2['qual']:
        return -1
    return _sort_first(b1, b2)


SORTS = {'first': cmp_to_key(_sort_first), 'maxqual': cmp_to_key(_sort_maxqual)}


def _collapse_chunk(chunk, chunk_id, sorter, gt):
    primary = sorted(chunk['base'], key=sorter)
    secondary = sorted(
        [(rec['size'], rec, idx) for idx, rec in enumerate(primary)],
        key=lambda x: x[0],
    )
    linked = [
        s_idx
        for _, s_idx in sorted((sec[2], s_idx) for s_idx, sec in enumerate(secondary))
    ]
    mask = [True] * len(primary)
    clusters = []
    for next_idx, base in enumerate(primary):
        if not mask[next_idx]:
            continue
        mask[next_idx] = False
        match_id = f'{chunk_id}.{len(clusters)}'
        matches = []
        genotype_mask = None if gt == 'off' else base['genotype_mask']

        def check_and_add_match(check, base=base, matches=matches):
            nonlocal genotype_mask
            _, candidate, primary_idx = secondary[check]
            if not mask[primary_idx]:
                return True
            is_match = _match(base, candidate)
            if is_match and gt != 'off':
                if any(
                    a and b
                    for a, b in zip(
                        genotype_mask,
                        candidate['genotype_mask'],
                        strict=True,
                    )
                ):
                    is_match = False
                else:
                    genotype_mask = [
                        a or b
                        for a, b in zip(
                            genotype_mask,
                            candidate['genotype_mask'],
                            strict=True,
                        )
                    ]
            if is_match:
                mask[primary_idx] = False
                matches.append(candidate)
            elif _sizesim(base['size'], candidate['size']) < base['pctsize']:
                return False
            return True

        check = linked[next_idx] - 1
        while check >= 0:
            if not check_and_add_match(check):
                break
            check -= 1
        check = linked[next_idx] + 1
        while check < len(secondary):
            if not check_and_add_match(check):
                break
            check += 1
        clusters.append((base, match_id, matches))

    clusters.extend((rec, None, []) for rec in chunk['__filtered'])
    clusters.sort(key=cmp_to_key(lambda x, y: x[0]['pos'] - y[0]['pos']))
    return clusters


def _chunker(records, sizemin, max_refdist):
    cur_chrom = None
    cur_end = 0
    cur_chunk = defaultdict(list)
    for rec in records:
        if rec['filtered'] or (not rec['is_bnd'] and rec['size'] < sizemin):
            cur_chunk['__filtered'].append(rec)
            continue

        new_chrom = cur_chrom and rec['chrom'] != cur_chrom
        new_chunk = cur_end and cur_end + max_refdist < rec['start']
        if new_chunk or new_chrom:
            yield cur_chunk
            cur_end = 0
            cur_chunk = defaultdict(list)

        cur_chrom = rec['chrom']
        cur_end = max(rec['end'], cur_end)
        cur_chunk['base'].append(rec)

    yield cur_chunk


def _merge_intervals(intervals):
    if not intervals:
        return []
    intervals.sort(key=lambda x: (x[0], x[1]))
    merged = []
    current_start, current_end, current_data = intervals[0]
    for next_start, next_end, next_data in intervals[1:]:
        if next_start < current_end:
            current_end = max(current_end, next_end)
            current_data.extend(next_data)
        else:
            merged.append((current_start, current_end, current_data))
            current_start, current_end, current_data = (
                next_start,
                next_end,
                next_data,
            )
    merged.append((current_start, current_end, current_data))
    return merged


def _tree_size_chunker(chunks):
    for chunk in chunks:
        if len(chunk['base']) < SUB_CHUNK_THRESHOLD:
            yield chunk
            continue
        yield {'__filtered': chunk['__filtered'], 'base': []}
        to_add = []
        for rec in chunk['base']:
            sz = rec['size']
            diff = sz * (1 - rec['pctsize'])
            sz *= -1 if rec['var_type'] == 'DEL' else 1
            to_add.append((sz - diff, sz + diff, [rec]))
        for intv in _merge_intervals(to_add):
            yield {'base': intv[2], '__filtered': []}


def _tree_dist_chunker(chunks):
    chunk_count = 0
    for chunk in chunks:
        if len(chunk['base']) < SUB_CHUNK_THRESHOLD:
            chunk_count += 1
            yield chunk, chunk_count
            continue
        yield {'__filtered': chunk['__filtered'], 'base': []}, chunk_count
        to_add = []
        for rec in chunk['base']:
            st, ed = _boundaries(rec)
            to_add.append((st - rec['refdist'], ed + rec['refdist'], [rec]))
        for intv in _merge_intervals(to_add):
            chunk_count += 1
            yield {'base': intv[2], '__filtered': []}, chunk_count


def collapse(df, *, type_params, sizemin=50, keep='first', gt='off'):
    type_params = {
        svtype: {**DEFAULT_TYPE_PARAMS, **params}
        for svtype, params in type_params.items()
    }
    max_refdist = max(params['refdist'] for params in type_params.values())
    chunks = _tree_dist_chunker(
        _tree_size_chunker(_chunker(_records(df, type_params), sizemin, max_refdist)),
    )
    indices, collapse_ids, match_ids = [], [], []
    for chunk, chunk_id in chunks:
        for base, match_id, matches in _collapse_chunk(
            chunk,
            chunk_id,
            SORTS[keep],
            gt,
        ):
            indices.append(base['index'])
            collapse_ids.append(match_id if matches else None)
            match_ids.append(None)
            for match in matches:
                indices.append(match['index'])
                collapse_ids.append(None)
                match_ids.append(match_id)
    return df.loc[indices].assign(CollapseId=collapse_ids, MatchId=match_ids)
