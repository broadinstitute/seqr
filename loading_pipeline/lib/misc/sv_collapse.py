import re
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from functools import cmp_to_key, total_ordering

import pysam

SV_ALT_MATCH = re.compile(r'\<(?P<SVTYPE>.*)\>')
SUB_CHUNK_THRESHOLD = 100


class SV(Enum):
    SNP = 0
    DEL = 1
    INS = 2
    DUP = 3
    INV = 4
    NON = 5
    BND = 6
    UNK = 7


class GT(Enum):
    REF = 0
    HET = 1
    HOM = 2
    NON = 3
    UNK = 4


def _get_svtype(svtype):
    try:
        return SV.__members__[svtype]
    except KeyError:
        return SV.UNK


def _get_gt(gt):
    if None in gt:
        return GT.NON
    if len(gt) != 2:  # noqa: PLR2004
        return GT.UNK
    if gt == (0, 0):
        return GT.REF
    if gt[0] != gt[1]:
        return GT.HET
    return GT.HOM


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
            return 1, 0
        size_a = max(size_a, 1)
        size_b = max(size_b, 1)
    return min(size_a, size_b) / float(max(size_a, size_b)), size_a - size_b


@dataclass
class CollapseParams:
    refdist: int
    pctsize: float
    pctovl: float
    sizemin: int
    sizemax: int
    bnddist: int
    dup_to_ins: bool
    gt: str
    consolidate: bool
    sorter: object


@total_ordering
class MatchResult:
    def __init__(self):
        self.base = None
        self.comp = None
        self.matid = None
        self.seqsim = None
        self.sizesim = None
        self.ovlpct = None
        self.sizediff = None
        self.st_dist = None
        self.ed_dist = None
        self.gt_match = None
        self.multi = None
        self.state = False
        self.score = None

    def _calc_score(self):
        if None not in [self.seqsim, self.sizesim, self.ovlpct]:
            self.score = (self.seqsim + self.sizesim + self.ovlpct) / 3.0 * 100

    def __lt__(self, other):
        def s_abs(value):
            return -abs(value) if value is not None else -float('inf')

        return (
            self.state,
            self.score if self.score is not None else 0,
            s_abs(self.st_dist),
            s_abs(self.ed_dist),
        ) < (
            other.state,
            other.score if other.score is not None else 0,
            s_abs(other.st_dist),
            s_abs(other.ed_dist),
        )

    def __eq__(self, other):
        return self.state == other.state and self.score == other.score


class VariantRecord:
    def __init__(self, record, params):
        self._record = record
        self._varsize = None
        self._vartype = None
        self.end = record.stop
        self.params = params

    def __getattr__(self, name):
        return getattr(self._record, name)

    def _get_record(self):
        return self._record

    def _boundaries(self, ins_inflate=False):
        start = self.start
        end = self.end
        if ins_inflate and self._var_type() == SV.INS:
            size = self._var_size()
            start -= size // 2
            end += size // 2
        return start, end

    def _is_bnd(self):
        return '[' in self._record.alts[0] or ']' in self._record.alts[0]

    def _is_monrefstar(self):
        return not self.alts or self.alts[0] in (None, '*')

    def _is_multi(self):
        return len(self.alts) > 1

    def _is_single_bnd(self):
        return '.' in (self.alts[0][0], self.alts[0][-1])

    def _is_symbolic(self):
        return self.alts[0][0] == '<'

    def _is_resolved(self):
        return (
            not self._is_monrefstar() and not self._is_symbolic() and not self._is_bnd()
        )

    def _filter_call(self):
        if self._is_monrefstar():
            return True
        if self._is_multi():
            msg = f'Cannot compare multi-allelic records. Please split\nline {self}'
            raise ValueError(msg)
        return self._is_single_bnd()

    def _filter_size(self):
        size = self._var_size()
        return (self.params.sizemax != -1 and size > self.params.sizemax) or (
            size < self.params.sizemin
        )

    def _var_type(self):
        if self._vartype is not None:
            return self._vartype
        try:
            if self.alleles_variant_types[1] == 'BND':
                self._vartype = SV.BND
                return self._vartype
        except (IndexError, AttributeError):
            pass
        if 'SVTYPE' in self.info:
            ret_type = self.info['SVTYPE']
            if isinstance(ret_type, list | tuple):
                ret_type = ret_type[0]
            self._vartype = _get_svtype(ret_type)
            return self._vartype
        if self._is_resolved():
            if len(self.ref) < len(self.alts[0]):
                ret_type = 'INS'
            elif len(self.ref) > len(self.alts[0]):
                ret_type = 'DEL'
            else:
                ret_type = 'SNP' if len(self.ref) == 1 else 'UNK'
            self._vartype = _get_svtype(ret_type)
            return self._vartype
        mat = SV_ALT_MATCH.match(self.alts[0]) if self.alts is not None else None
        if mat is not None:
            self._vartype = _get_svtype(mat.groupdict()['SVTYPE'].split(':')[0])
            return self._vartype
        self._vartype = SV.UNK
        return self._vartype

    def _var_size(self):
        if self._varsize is not None:
            return self._varsize
        if self._var_type() == SV.BND:
            self._varsize = 0
            return self._varsize
        if 'SVLEN' in self.info:
            size = self.info['SVLEN']
            if isinstance(size, list | tuple):
                size = size[0]
            try:
                size = abs(int(size))
                self._varsize = size
                return size
            except (TypeError, ValueError):
                pass
        if not self._is_resolved() and self.alts is not None and self.alts[0].count('<'):
            start, end = self._boundaries()
            size = end - start
        else:
            r_len = len(self.ref)
            a_len = len(self.alts[0])
            if r_len == a_len:
                size = 0 if r_len == 1 else r_len
            else:
                size = abs(r_len - a_len)
        self._varsize = size
        return size

    def _same_type(self, other):
        a_type = self._var_type()
        b_type = other._var_type()
        if self.params.dup_to_ins and a_type == SV.DUP:
            a_type = SV.INS
        if self.params.dup_to_ins and b_type == SV.DUP:
            b_type = SV.INS
        return a_type == b_type

    def _sizesim(self, other):
        return _sizesim(self._var_size(), other._var_size())

    def _recovl(self, other, ins_inflate=True):
        astart, aend = self._boundaries(ins_inflate)
        bstart, bend = other._boundaries(ins_inflate)
        return _reciprocal_overlap(astart, aend, bstart, bend)

    def _bnd_direction_strand(self):
        bnd = self.alts[0]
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

    def _bnd_position(self):
        match = re.search(r'[\[\]]([^\[\]:]+):(\d+)[\[\]]', self.alts[0])
        if not match:
            msg = f'Invalid BND ALT format: {self.alts[0]}'
            raise ValueError(msg)
        return match.group(1), int(match.group(2))

    def _bnd_match(self, other):
        def bounds(entry, pos, key):
            start = pos - self.params.bnddist
            end = pos + self.params.bnddist
            key = 'CI' + key
            idx = 0 if key == 'POS' else 1
            if key in entry.info:
                start -= abs(entry.info[key][idx])
                end += abs(entry.info[key][idx])
            return start, end

        ret = MatchResult()
        ret.base = self
        ret.comp = other
        if self.chrom != other.chrom:
            return ret
        ret.st_dist = self.pos - other.pos
        if not _overlaps(
            *bounds(self, self.pos, 'POS'),
            *bounds(other, other.pos, 'POS'),
        ):
            return ret
        b_pos2 = self._bnd_position()
        c_pos2 = other._bnd_position()
        if b_pos2[0] != c_pos2[0]:
            return ret
        ret.ed_dist = b_pos2[1] - c_pos2[1]
        if not _overlaps(
            *bounds(self, b_pos2[1], 'END'),
            *bounds(other, c_pos2[1], 'END'),
        ):
            return ret
        if self._bnd_direction_strand() != other._bnd_direction_strand():
            return ret
        if self.params.bnddist > 0:
            ret.score = max(
                0,
                (
                    1
                    - ((abs(ret.st_dist) + abs(ret.ed_dist)) / 2)
                    / (self.params.bnddist * 2)
                )
                * 100,
            )
        else:
            ret.score = int(ret.state) * 100
        ret.state = True
        return ret

    def _var_match(self, other):
        ret = MatchResult()
        ret.base = self
        ret.comp = other
        ret.state = True
        if not self._same_type(other):
            ret.state = False
            return ret
        bstart, bend = self._boundaries()
        cstart, cend = other._boundaries()
        if not _overlaps(
            bstart - self.params.refdist,
            bend + self.params.refdist,
            cstart,
            cend,
        ):
            ret.state = False
            return ret
        ret.sizesim, ret.sizediff = self._sizesim(other)
        if ret.sizesim < self.params.pctsize:
            ret.state = False
            return ret
        ret.ovlpct = self._recovl(other)
        if ret.ovlpct < self.params.pctovl:
            ret.state = False
            return ret
        ret.seqsim = 0
        ret.st_dist, ret.ed_dist = bstart - cstart, bend - cend
        ret._calc_score()
        return ret

    def _match(self, other):
        if not self._is_bnd() and not other._is_bnd():
            return self._var_match(other)
        if self._is_bnd() and other._is_bnd():
            return self._bnd_match(other)
        ret = MatchResult()
        ret.base = self
        ret.comp = other
        return ret


@dataclass
class CollapsedCalls:
    entry: VariantRecord
    match_id: str
    matches: list = field(default_factory=list)
    gt_consolidate_count: int = 0
    genotype_mask: list = None

    def _annotate_entry(self, header):
        self.entry.translate(header)
        self.entry.info['NumCollapsed'] = len(self.matches)
        self.entry.info['NumConsolidated'] = self.gt_consolidate_count
        self.entry.info['CollapseId'] = self.match_id

    @staticmethod
    def _make_genotype_mask(entry, gtmode):
        if gtmode == 'off':
            return None
        return [1 in sample.allele_indices for sample in entry.samples.values()]

    def _gt_conflict(self, other, which_gt):
        if which_gt == 'off':
            return False
        o_mask = self._make_genotype_mask(other, which_gt)
        if any(a and b for a, b in zip(self.genotype_mask, o_mask, strict=True)):
            return True
        self.genotype_mask = [
            a or b for a, b in zip(self.genotype_mask, o_mask, strict=True)
        ]
        return False


class DoublePrio:
    SEC_ENTRY = 1
    SEC_PRIM = 2

    def __init__(self, elements):
        self.primary = elements
        self.secondary = sorted(
            [(s._var_size(), s, idx) for idx, s in enumerate(self.primary)],
            key=lambda x: x[0],
        )
        self.linked = [
            s_idx
            for _, s_idx in sorted(
                (sec[2], s_idx) for s_idx, sec in enumerate(self.secondary)
            )
        ]
        self.mask = [True] * len(self.primary)
        self._next_idx = 0

    def _get_next(self):
        while self._next_idx < len(self.mask):
            if self.mask[self._next_idx]:
                i = self._next_idx
                self.mask[i] = False
                self._next_idx += 1
                return i
            self._next_idx += 1
        return None

    def _get_matches(self, p_idx, dest_collapse, params):
        ret = []
        s_idx = self.linked[p_idx]
        base = self.primary[p_idx]

        def check_and_add_match(check):
            if not self.mask[self.secondary[check][self.SEC_PRIM]]:
                return True
            candidate = self.secondary[check][self.SEC_ENTRY]
            mat = base._match(candidate)
            mat.matid = dest_collapse.match_id
            if mat.state and dest_collapse._gt_conflict(candidate, params.gt):
                mat.state = False
            if mat.state:
                matched_to = self.secondary[check][self.SEC_PRIM]
                ret.append(matched_to)
                self.mask[matched_to] = False
                dest_collapse.matches.append(mat)
            elif base._sizesim(candidate)[0] < params.pctsize:
                return False
            return True

        check = s_idx - 1
        while check >= 0:
            if not check_and_add_match(check):
                break
            check -= 1
        check = s_idx + 1
        while check < len(self.secondary):
            if not check_and_add_match(check):
                break
            check += 1
        return ret


def _collapse_into_entry(entry, others):
    if not others:
        return entry, 0
    others.sort(reverse=True)
    replace_gts = [GT.REF, GT.NON, GT.UNK]
    n_consolidate = 0
    for sample in entry.samples:
        m_gt = _get_gt(entry.samples[sample]['GT'])
        if m_gt not in replace_gts:
            continue
        n_idx = None
        for pos, o_match in enumerate(others):
            o_gt = _get_gt(o_match.comp.samples[sample]['GT'])
            if o_gt not in replace_gts:
                n_idx = pos
                break
        if n_idx is not None:
            n_consolidate += 1
            o_entry = others[n_idx].comp
            for key in set(
                entry.samples[sample].keys() + o_entry.samples[sample].keys(),
            ):
                try:
                    entry.samples[sample][key] = o_entry.samples[sample][key]
                except (TypeError, KeyError):
                    pass
            entry.samples[sample].phased = o_entry.samples[sample].phased
    return entry, n_consolidate


def _get_ac(gt):
    return sum(1 for allele in gt if allele == 1)


def _get_none(entry, key):
    cnt = entry.header.formats[key].number
    if cnt in [1, 'A', '.']:
        return None
    if cnt == 'R':
        return (None, None)
    return (None, None, None)


def _fmt_none(value):
    if isinstance(value, tuple | list):
        for i in value:
            if i is not None:
                return value
        return None
    return value


def _gt_aware_consolidate(entry, others):
    if not others:
        return entry, 0
    all_fmts = set(entry.samples[0].keys())
    for i in others:
        all_fmts.update(i.comp.samples[0].keys())
    all_fmts.remove('GT')
    all_fmts = sorted(all_fmts)
    n_consolidated = 0
    for sample in entry.samples:
        new_fmts = {'GT': 0}
        if None in entry.samples[sample]['GT']:
            o_gt = None
            i_phased = False
            i = 0
            while o_gt is None and i < len(others):
                m_fmt = others[i].comp.samples[sample]
                if None not in m_fmt['GT']:
                    i_phased = m_fmt.phased
                    o_gt = m_fmt['GT']
                i += 1
            if o_gt:
                entry.samples[sample]['GT'] = o_gt
                entry.samples[sample].phased = i_phased
        new_fmts['GT'] += _get_ac(entry.samples[sample]['GT'])
        for k in all_fmts:
            new_fmts[k] = (
                None
                if k not in entry.samples[sample].keys()
                else _fmt_none(entry.samples[sample][k])
            )
        for o in others:
            o_entry = o.comp
            n_c = _get_ac(o_entry.samples[sample]['GT'])
            n_consolidated += 1 if n_c != 0 else 0
            new_fmts['GT'] += n_c
            for k in all_fmts:
                rpl_val = (
                    None
                    if k not in o_entry.samples[sample]
                    else _fmt_none(o_entry.samples[sample][k])
                )
                if rpl_val and new_fmts[k] is None:
                    new_fmts[k] = rpl_val
        if new_fmts['GT'] == 0:
            new_fmts['GT'] = (0, 0)
        elif new_fmts['GT'] == 1:
            new_fmts['GT'] = (0, 1)
        else:
            new_fmts['GT'] = (1, 1)
        for key in all_fmts:
            val = new_fmts[key]
            if val is None:
                val = _get_none(entry, key)
            entry.samples[sample][key] = val
    return entry, n_consolidated


def _sort_length(b1, b2):
    s1 = b1._var_size()
    s2 = b2._var_size()
    if s1 < s2:
        return 1
    if s1 > s2:
        return -1
    if b1.ref < b2.ref:
        return 1
    if b1.ref > b2.ref:
        return -1
    return 0


def _sort_first(b1, b2):
    if b1.pos > b2.pos:
        return 1
    if b1.pos < b2.pos:
        return -1
    return _sort_length(b1, b2)


def _sort_maxqual(b1, b2):
    if b1.qual < b2.qual:
        return 1
    if b1.qual > b2.qual:
        return -1
    return _sort_first(b1, b2)


SORTS = {'first': cmp_to_key(_sort_first), 'maxqual': cmp_to_key(_sort_maxqual)}


def _collapse_chunk(chunk, params):
    chunk_dict, chunk_id = chunk
    prio = DoublePrio(sorted(chunk_dict['base'], key=params.sorter))
    call_id = -1
    ret = []
    while any(prio.mask):
        call_id += 1
        next_idx = prio._get_next()
        m_collap = CollapsedCalls(prio.primary[next_idx], f'{chunk_id}.{call_id}')
        m_collap.genotype_mask = m_collap._make_genotype_mask(m_collap.entry, params.gt)
        prio._get_matches(next_idx, m_collap, params)
        ret.append(m_collap)

    if params.consolidate:
        for val in ret:
            if params.gt != 'off':
                edited_entry, collapse_cnt = _gt_aware_consolidate(
                    val.entry,
                    val.matches,
                )
            else:
                edited_entry, collapse_cnt = _collapse_into_entry(
                    val.entry,
                    val.matches,
                )
            val.entry = edited_entry
            val.gt_consolidate_count = collapse_cnt

    ret.extend(CollapsedCalls(i, None) for i in chunk_dict['__filtered'])
    ret.sort(key=cmp_to_key(lambda x, y: x.entry.pos - y.entry.pos))
    return ret


def _chunker(params, entries):
    chunk_count = 0
    cur_chrom = None
    cur_end = 0
    cur_chunk = defaultdict(list)
    for entry in entries:
        if entry._filter_call():
            cur_chunk['__filtered'].append(entry)
            continue
        if entry._is_bnd() and params.bnddist == -1:
            cur_chunk['__filtered'].append(entry)
            continue
        if not entry._is_bnd() and entry._filter_size():
            cur_chunk['__filtered'].append(entry)
            continue

        new_chrom = cur_chrom and entry.chrom != cur_chrom
        new_chunk = cur_end and cur_end + params.refdist < entry.start
        if new_chunk or new_chrom:
            chunk_count += 1
            yield cur_chunk, chunk_count
            cur_chrom = None
            cur_end = 0
            cur_chunk = defaultdict(list)

        cur_chrom = entry.chrom
        cur_end = max(entry.end, cur_end)
        cur_chunk['base'].append(entry)

    chunk_count += 1
    yield cur_chunk, chunk_count


class LinkedList:
    def __init__(self, data=None):
        self.head = None
        self.tail = None
        if data is not None:
            self._append(data)

    def _append(self, data):
        new_node = [data, None]
        if not self.head:
            self.head = new_node
            self.tail = new_node
            return
        self.tail[1] = new_node
        self.tail = new_node

    def _to_list(self):
        cur_node = self.head
        ret = []
        while cur_node:
            ret.append(cur_node[0])
            cur_node = cur_node[1]
        return ret

    def _concatenate(self, other):
        if not self.head:
            return other
        self.tail[1] = other.head
        self.tail = other.tail
        return self


def _merge_intervals(intervals):
    if not intervals:
        return []
    intervals.sort(key=lambda x: (x[0], x[1]))
    merged = []
    current_start, current_end, current_data = intervals[0]
    for next_start, next_end, next_data in intervals[1:]:
        if next_start < current_end:
            current_end = max(current_end, next_end)
            current_data._concatenate(next_data)
        else:
            merged.append((current_start, current_end, current_data))
            current_start, current_end, current_data = (
                next_start,
                next_end,
                next_data,
            )
    merged.append((current_start, current_end, current_data))
    return merged


def _tree_size_chunker(params, chunks):
    chunk_count = 0
    for chunk, _ in chunks:
        if len(chunk['base']) < SUB_CHUNK_THRESHOLD:
            chunk_count += 1
            yield chunk, chunk_count
            continue
        yield {'__filtered': chunk['__filtered'], 'base': []}, chunk_count
        to_add = []
        for entry in chunk['base']:
            sz = entry._var_size()
            diff = sz * (1 - params.pctsize)
            sz *= -1 if entry._var_type() == SV.DEL else 1
            to_add.append((sz - diff, sz + diff, LinkedList(entry)))
        for intv in _merge_intervals(to_add):
            chunk_count += 1
            yield {'base': intv[2]._to_list(), '__filtered': []}, chunk_count


def _tree_dist_chunker(params, chunks):
    chunk_count = 0
    for chunk, _ in chunks:
        if len(chunk['base']) < SUB_CHUNK_THRESHOLD:
            chunk_count += 1
            yield chunk, chunk_count
            continue
        yield {'__filtered': chunk['__filtered'], 'base': []}, chunk_count
        to_add = []
        for entry in chunk['base']:
            st, ed = entry._boundaries()
            to_add.append(
                (st - params.refdist, ed + params.refdist, LinkedList(entry)),
            )
        for intv in _merge_intervals(to_add):
            chunk_count += 1
            yield {'base': intv[2]._to_list(), '__filtered': []}, chunk_count


def _edit_kept_header(header):
    header = header.copy()
    header.add_line(
        '##INFO=<ID=NumCollapsed,Number=1,Type=Integer,'
        'Description="Number of calls collapsed into this call by truvari">',
    )
    header.add_line(
        '##INFO=<ID=CollapseId,Number=1,Type=String,'
        'Description="Truvari uid to help tie output.vcf and output.collapsed.vcf '
        'entries together">',
    )
    header.add_line(
        '##INFO=<ID=NumConsolidated,Number=1,Type=Integer,'
        'Description="Number of samples consolidated into this call by truvari">',
    )
    return header


def _edit_removed_header(header):
    header = header.copy()
    for line in [
        '##INFO=<ID=TruScore,Number=1,Type=Integer,'
        'Description="Truvari score for similarity of match">',
        '##INFO=<ID=PctSeqSimilarity,Number=1,Type=Float,'
        'Description="Pct sequence similarity between this variant and its closest '
        'match">',
        '##INFO=<ID=PctSizeSimilarity,Number=1,Type=Float,'
        'Description="Pct size similarity between this variant and its closest '
        'match">',
        '##INFO=<ID=PctRecOverlap,Number=1,Type=Float,'
        'Description="Percent reciprocal overlap percent of the two calls\' '
        'coordinates">',
        '##INFO=<ID=StartDistance,Number=1,Type=Integer,'
        'Description="Distance of the base call\'s end from comparison call\'s '
        'start">',
        '##INFO=<ID=EndDistance,Number=1,Type=Integer,'
        'Description="Distance of the base call\'s end from comparison call\'s '
        'end">',
        '##INFO=<ID=SizeDiff,Number=1,Type=Float,'
        'Description="Difference in size of base and comp calls">',
        '##INFO=<ID=GTMatch,Number=1,Type=Integer,'
        'Description="Base/Comparison genotypes AC difference">',
        '##INFO=<ID=MatchId,Number=.,Type=String,'
        'Description="Tuple of base and comparison call ids which were matched">',
        '##INFO=<ID=Multi,Number=0,Type=Flag,'
        'Description="Call is false due to non-multimatching">',
    ]:
        header.add_line(line)
    return header


def _annotate_removed_entry(entry, match, header):
    entry.translate(header)
    for attr, key, transform in [
        ('seqsim', 'PctSeqSimilarity', lambda x: round(x, 4)),
        ('sizesim', 'PctSizeSimilarity', lambda x: round(x, 4)),
        ('ovlpct', 'PctRecOverlap', lambda x: round(x, 4)),
        ('sizediff', 'SizeDiff', lambda x: x),
        ('st_dist', 'StartDistance', lambda x: x),
        ('ed_dist', 'EndDistance', lambda x: x),
        ('gt_match', 'GTMatch', lambda x: x),
        ('score', 'TruScore', int),
        ('matid', 'MatchId', lambda x: x),
    ]:
        value = getattr(match, attr)
        if value is not None:
            entry.info[key] = transform(value)
    entry.info['Multi'] = match.multi


def collapse(  # noqa: PLR0913
    input_vcf,
    kept_vcf,
    removed_vcf,
    *,
    refdist=500,
    pctsize=0.95,
    pctovl=0.0,
    sizemin=50,
    sizemax=50000,
    bnddist=100,
    dup_to_ins=False,
    keep='first',
    gt='off',
    consolidate=True,
):
    params = CollapseParams(
        refdist=refdist,
        pctsize=pctsize,
        pctovl=pctovl,
        sizemin=sizemin,
        sizemax=sizemax,
        bnddist=bnddist,
        dup_to_ins=dup_to_ins,
        gt=gt,
        consolidate=consolidate,
        sorter=SORTS[keep],
    )
    with pysam.VariantFile(input_vcf) as vcf_in:
        kept_header = _edit_kept_header(vcf_in.header)
        removed_header = _edit_removed_header(vcf_in.header)
        entries = (VariantRecord(record, params) for record in vcf_in)
        chunks = _tree_dist_chunker(
            params,
            _tree_size_chunker(params, _chunker(params, entries)),
        )
        with (
            pysam.VariantFile(kept_vcf, 'w', header=kept_header) as kept_out,
            pysam.VariantFile(removed_vcf, 'w', header=removed_header) as removed_out,
        ):
            for chunk in chunks:
                for collap in _collapse_chunk(chunk, params):
                    if not collap.matches:
                        collap.entry.translate(kept_header)
                        kept_out.write(collap.entry._get_record())
                        continue
                    collap._annotate_entry(kept_header)
                    kept_out.write(collap.entry._get_record())
                    for match in collap.matches:
                        _annotate_removed_entry(match.comp, match, removed_header)
                        removed_out.write(match.comp._get_record())
