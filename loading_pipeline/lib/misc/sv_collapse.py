import re
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from functools import cmp_to_key

import edlib
import pysam

SUB_CHUNK_THRESHOLD = 100
BND_DIST = 100
MAX_ROLL_LENGTH = 500


class SV(Enum):
    DEL = 1
    INS = 2
    DUP = 3
    INV = 4
    BND = 6
    UNK = 7


def _get_svtype(svtype):
    try:
        return SV.__members__[svtype]
    except KeyError:
        return SV.UNK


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


def _seqsim(allele1, allele2):
    allele1 = allele1.upper()
    allele2 = allele2.upper()
    scr = edlib.align(allele1, allele2)
    totlen = len(allele1) + len(allele2)
    return (totlen - scr['editDistance']) / totlen


def _roll_seqsim(a_seq, b_seq):
    def smallest_rotation(s):
        doubled = s + s
        n = len(s)
        return min(doubled[i : i + n] for i in range(n))

    return _seqsim(smallest_rotation(a_seq), smallest_rotation(b_seq))


def _unroll_seqsim(seq_a, seq_b, p):
    f = p % len(seq_b)
    unrolled_b = seq_b[-f:] + seq_b[:-f]
    return _seqsim(seq_a, unrolled_b)


def _best_seqsim(a_seq, b_seq, st_dist):
    if len(a_seq) < MAX_ROLL_LENGTH and len(b_seq) < MAX_ROLL_LENGTH:
        rssm = _roll_seqsim(a_seq, b_seq)
    else:
        rssm = 0
    return max(
        rssm,
        _unroll_seqsim(a_seq, b_seq, st_dist),
        _unroll_seqsim(a_seq, b_seq, -st_dist),
        _unroll_seqsim(b_seq, a_seq, st_dist),
        _unroll_seqsim(b_seq, a_seq, -st_dist),
        _seqsim(a_seq, b_seq),
    )


@dataclass
class TypeParams:
    refdist: int = 500
    pctseq: float = 0.95
    pctsize: float = 0.95
    pctovl: float = 0.0


@dataclass
class CollapseParams:
    type_params: dict
    sizemin: int
    gt: str
    sorter: object


class MatchResult:
    def __init__(self, comp):
        self.comp = comp
        self.matid = None
        self.state = False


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

    def _svtype(self):
        svtype = self.info['SVTYPE']
        return svtype[0] if isinstance(svtype, list | tuple) else svtype

    def _type_params(self):
        return self.params.type_params[self._svtype()]

    def _boundaries(self, ins_inflate=False):
        start = self.start
        end = self.end
        if ins_inflate and self._var_type() == SV.INS:
            size = self._var_size()
            start -= size // 2
            end += size // 2
        return start, end

    def _distance(self, other):
        astart, aend = self._boundaries()
        bstart, bend = other._boundaries()
        return astart - bstart, aend - bend

    def _is_bnd(self):
        return '[' in self._record.alts[0] or ']' in self._record.alts[0]

    def _is_monrefstar(self):
        return not self.alts or self.alts[0] in (None, '*')

    def _is_single_bnd(self):
        return '.' in (self.alts[0][0], self.alts[0][-1])

    def _is_symbolic(self):
        return self.alts[0][0] == '<'

    def _is_resolved(self):
        return (
            not self._is_monrefstar() and not self._is_symbolic() and not self._is_bnd()
        )

    def _filter_call(self):
        if self._svtype() not in self.params.type_params:
            return True
        if self._is_monrefstar():
            return True
        return self._is_single_bnd()

    def _filter_size(self):
        return self._var_size() < self.params.sizemin

    def _var_type(self):
        if self._vartype is not None:
            return self._vartype
        try:
            if self.alleles_variant_types[1] == 'BND':
                self._vartype = SV.BND
                return self._vartype
        except (IndexError, AttributeError):
            pass
        self._vartype = _get_svtype(self._svtype())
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
            except ValueError:
                pass
        start, end = self._boundaries()
        self._varsize = end - start
        return self._varsize

    def _same_type(self, other):
        return self._svtype() == other._svtype()

    def _sizesim(self, other):
        return _sizesim(self._var_size(), other._var_size())

    def _recovl(self, other, ins_inflate=True):
        astart, aend = self._boundaries(ins_inflate)
        bstart, bend = other._boundaries(ins_inflate)
        return _reciprocal_overlap(astart, aend, bstart, bend)

    def _seqsim(self, other):
        if self.ref == other.ref and self.alts[0] == other.alts[0]:
            return 1.0
        a_seq = self.alts[0].upper()
        b_seq = other.alts[0].upper()
        st_dist, ed_dist = self._distance(other)
        if st_dist == 0 or ed_dist == 0:
            return _seqsim(a_seq, b_seq)
        return _best_seqsim(a_seq, b_seq, st_dist)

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
            start = pos - BND_DIST
            end = pos + BND_DIST
            key = 'CI' + key
            if key in entry.info:
                start -= abs(entry.info[key][1])
                end += abs(entry.info[key][1])
            return start, end

        ret = MatchResult(other)
        if self.chrom != other.chrom:
            return ret
        if not _overlaps(
            *bounds(self, self.pos, 'POS'),
            *bounds(other, other.pos, 'POS'),
        ):
            return ret
        b_pos2 = self._bnd_position()
        c_pos2 = other._bnd_position()
        if b_pos2[0] != c_pos2[0]:
            return ret
        if not _overlaps(
            *bounds(self, b_pos2[1], 'END'),
            *bounds(other, c_pos2[1], 'END'),
        ):
            return ret
        if self._bnd_direction_strand() != other._bnd_direction_strand():
            return ret
        ret.state = True
        return ret

    def _var_match(self, other):
        ret = MatchResult(other)
        if not self._same_type(other):
            return ret
        type_params = self._type_params()
        bstart, bend = self._boundaries()
        cstart, cend = other._boundaries()
        if not _overlaps(
            bstart - type_params.refdist,
            bend + type_params.refdist,
            cstart,
            cend,
        ):
            return ret
        if self._sizesim(other) < type_params.pctsize:
            return ret
        if self._recovl(other) < type_params.pctovl:
            return ret
        if (
            type_params.pctseq > 0
            and self._is_resolved()
            and other._is_resolved()
            and self._seqsim(other) < type_params.pctseq
        ):
            return ret
        ret.state = True
        return ret

    def _match(self, other):
        if self._is_bnd():
            return self._bnd_match(other)
        return self._var_match(other)


@dataclass
class CollapsedCalls:
    entry: VariantRecord
    match_id: str
    matches: list = field(default_factory=list)
    genotype_mask: list = None

    def _annotate_entry(self, header):
        self.entry.translate(header)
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
                self.mask[self.secondary[check][self.SEC_PRIM]] = False
                dest_collapse.matches.append(mat)
            elif base._sizesim(candidate) < base._type_params().pctsize:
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

    ret.extend(CollapsedCalls(i, None) for i in chunk_dict['__filtered'])
    ret.sort(key=cmp_to_key(lambda x, y: x.entry.pos - y.entry.pos))
    return ret


def _chunker(params, entries):
    max_refdist = max(p.refdist for p in params.type_params.values())
    cur_chrom = None
    cur_end = 0
    cur_chunk = defaultdict(list)
    for entry in entries:
        if entry._filter_call():
            cur_chunk['__filtered'].append(entry)
            continue
        if not entry._is_bnd() and entry._filter_size():
            cur_chunk['__filtered'].append(entry)
            continue

        new_chrom = cur_chrom and entry.chrom != cur_chrom
        new_chunk = cur_end and cur_end + max_refdist < entry.start
        if new_chunk or new_chrom:
            yield cur_chunk
            cur_end = 0
            cur_chunk = defaultdict(list)

        cur_chrom = entry.chrom
        cur_end = max(entry.end, cur_end)
        cur_chunk['base'].append(entry)

    yield cur_chunk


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


def _tree_size_chunker(chunks):
    for chunk in chunks:
        if len(chunk['base']) < SUB_CHUNK_THRESHOLD:
            yield chunk
            continue
        yield {'__filtered': chunk['__filtered'], 'base': []}
        to_add = []
        for entry in chunk['base']:
            sz = entry._var_size()
            diff = sz * (1 - entry._type_params().pctsize)
            sz *= -1 if entry._var_type() == SV.DEL else 1
            to_add.append((sz - diff, sz + diff, LinkedList(entry)))
        for intv in _merge_intervals(to_add):
            yield {'base': intv[2]._to_list(), '__filtered': []}


def _tree_dist_chunker(chunks):
    chunk_count = 0
    for chunk in chunks:
        if len(chunk['base']) < SUB_CHUNK_THRESHOLD:
            chunk_count += 1
            yield chunk, chunk_count
            continue
        yield {'__filtered': chunk['__filtered'], 'base': []}, chunk_count
        to_add = []
        for entry in chunk['base']:
            st, ed = entry._boundaries()
            refdist = entry._type_params().refdist
            to_add.append((st - refdist, ed + refdist, LinkedList(entry)))
        for intv in _merge_intervals(to_add):
            chunk_count += 1
            yield {'base': intv[2]._to_list(), '__filtered': []}, chunk_count


def _edit_header(header):
    header = header.copy()
    header.add_line(
        '##INFO=<ID=CollapseId,Number=1,Type=String,'
        'Description="Truvari uid to help tie output.vcf and output.collapsed.vcf '
        'entries together">',
    )
    header.add_line(
        '##INFO=<ID=MatchId,Number=.,Type=String,'
        'Description="Tuple of base and comparison call ids which were matched">',
    )
    return header


def _annotate_removed_entry(entry, match, header):
    entry.translate(header)
    entry.info['MatchId'] = match.matid


def collapse(
    input_vcf,
    output_vcf,
    *,
    type_params,
    sizemin=50,
    keep='first',
    gt='off',
):
    params = CollapseParams(
        type_params=type_params,
        sizemin=sizemin,
        gt=gt,
        sorter=SORTS[keep],
    )
    with pysam.VariantFile(input_vcf) as vcf_in:
        header = _edit_header(vcf_in.header)
        entries = (VariantRecord(record, params) for record in vcf_in)
        chunks = _tree_dist_chunker(_tree_size_chunker(_chunker(params, entries)))
        with pysam.VariantFile(output_vcf, 'w', header=header) as vcf_out:
            for chunk in chunks:
                for collap in _collapse_chunk(chunk, params):
                    if not collap.matches:
                        collap.entry.translate(header)
                        vcf_out.write(collap.entry._get_record())
                        continue
                    collap._annotate_entry(header)
                    vcf_out.write(collap.entry._get_record())
                    for match in collap.matches:
                        _annotate_removed_entry(match.comp, match, header)
                        vcf_out.write(match.comp._get_record())
