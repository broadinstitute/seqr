import gzip
import os
import re

from collections import defaultdict

from seqr.utils.middleware import ErrorsWarningsException
from seqr.utils.file_utils import file_iter, file_bytes_iter, does_file_exist, list_files, list_wildcard_match_files
from seqr.models import Dataset

BLOCK_SIZE = 65536

BASE_EXPECTED_FORMAT_FIELDS ={
    'GT': 'String'
}

ALL_EXPECTED_FORMAT_FIELDS ={
    'AD': 'Integer',
    'GQ': 'Integer',
    **BASE_EXPECTED_FORMAT_FIELDS,
}

DATA_TYPE_FORMAT_FIELDS = {
    f'{Dataset.DATASET_TYPE_SV_CALLS}__sv': {
        'GQ': 'Integer',
        'VF': 'Integer',
        'PR': 'Integer',
        'SR': 'Integer',
        **BASE_EXPECTED_FORMAT_FIELDS,
    },
    f'{Dataset.DATASET_TYPE_SV_CALLS}__cnv': {
        'CN': 'Integer',
        **BASE_EXPECTED_FORMAT_FIELDS,
    },
}

SV_INFO_FIELDS = {
    'CIEND': 'Integer',
    'CIPOS': 'Integer',
    'END': 'Integer',
    'SVLEN': 'Integer',
    'SVTYPE': 'String',
}
DATA_TYPE_INFO_FIELDS = {
    f'{Dataset.DATASET_TYPE_SV_CALLS}__sv': {
        'BND_DEPTH': 'Integer',
        'EVENT': 'String',
        'JUNCTION_QUAL': 'Integer',
        'MATEID': 'String',
        **SV_INFO_FIELDS,
    },
    f'{Dataset.DATASET_TYPE_SV_CALLS}__cnv': SV_INFO_FIELDS,
}

DATA_TYPE_FILE_EXTS = {
    Dataset.DATASET_TYPE_MITO_CALLS: ('.mt',),
}

REQUIRED_HEADERS = ['#CHROM', 'POS', 'ID', 'REF', 'ALT', 'QUAL', 'FILTER', 'INFO', 'FORMAT']

VCF_FILE_EXTENSIONS = ('.vcf', '.vcf.gz', '.vcf.bgz')
SV_FILE_TYPES = {'sv', 'cnv'}


def _validate_vcf_header(header):
    missing_headers = [h for h in REQUIRED_HEADERS if h not in header]
    if missing_headers:
        missing_fields = ', '.join(missing_headers)
        raise ErrorsWarningsException([f'Missing required VCF header field(s) {missing_fields}.'], [])


def _validate_meta_type(meta_type, meta, expected_fields, errors):
    format_meta = meta.get(meta_type, {})
    missing_meta = [m for m in expected_fields if not format_meta.get(m)]
    if missing_meta:
        missing_fields = ', '.join(missing_meta)
        errors.append(f'Missing required {meta_type} field(s) {missing_fields}')
    for sub_field, expected in expected_fields.items():
        value = format_meta.get(sub_field)
        if value and value != expected:
            errors.append(f'Incorrect meta Type for {meta_type}.{sub_field} - expected "{expected}", got "{value}"')


def _validate_vcf_meta(meta, genome_version, dataset_type):
    errors = []

    expected_info_fields = DATA_TYPE_INFO_FIELDS.get(dataset_type, {})
    _validate_meta_type('INFO', meta, expected_info_fields, errors)

    expected_format_fields = DATA_TYPE_FORMAT_FIELDS.get(dataset_type, ALL_EXPECTED_FORMAT_FIELDS)
    _validate_meta_type('FORMAT', meta, expected_format_fields, errors)

    if 'reference' in meta and len(meta['reference']) == 1:
        meta_version = next(iter(meta['reference'].keys()))
        if meta_version != genome_version:
            errors.append(
                f'Mismatched genome version - VCF metadata indicates GRCh{meta_version}, GRCH{genome_version} provided')

    if errors:
        raise ErrorsWarningsException(errors, [])


def _get_vcf_meta_info(line):
    for meta_regex in [
        r'##(?P<field>.*?)=<ID=(?P<id>[^,]*).*Type=(?P<type>[^,]*).*>$',
        r'##(?P<field>reference)=.*(?P<type>GRCh|grch)(?P<id>3(7|8)).*$',
    ]:
        r = re.search(meta_regex, line)
        if r:
            return r.groupdict()
    return None


def validate_vcf_and_get_samples(data_path, genome_version, path_name=None, dataset_type=None):
    vcf_filenames = _validate_valid_vcf_name(data_path, dataset_type, path_name)

    if vcf_filenames is None:
        return None

    samples = set()
    sample_file_types = defaultdict(set)
    for vcf_filename in vcf_filenames:
        vcf_samples, file_type = _validate_vcf_and_get_samples(
            vcf_filename, genome_version, dataset_type, data_path, path_name,
        )
        samples.update(vcf_samples)
        if file_type:
            for s in vcf_samples:
                sample_file_types[s].add(file_type)

    missing_file_samples = [s for s, file_types in sample_file_types.items() if file_types != SV_FILE_TYPES]
    if missing_file_samples:
        raise ErrorsWarningsException(
            [f'Samples do not have all required VCFs: {", ".join(missing_file_samples)}'], [],
        )

    return samples


def _validate_vcf_and_get_samples(vcf_filename, genome_version, dataset_type, data_path, path_name):
    meta = defaultdict(dict)
    try:
        file_content = file_iter(vcf_filename) if vcf_filename.endswith('.vcf') else file_bytes_iter(vcf_filename, 0, BLOCK_SIZE)
        header_line = next(_get_vcf_header_line(file_content, meta))
    except FileNotFoundError:
        raise ErrorsWarningsException([f'Data file or path {path_name or data_path} is not found.'], [])
    except (StopIteration, gzip.BadGzipFile):
        raise ErrorsWarningsException(['No header found in the VCF file.'], [])
    except UnicodeDecodeError:
        raise ErrorsWarningsException([
            'Unable to read the VCF file. This often occurs when a file is improperly gzipped, or when the file extension does not align with the file type (i.e. a .gz file that is not actually gzipped)'
        ], [])
    header_cols = header_line.rstrip().split('\t')
    format_indices = [index for index, col in enumerate(header_cols) if col == 'FORMAT']
    format_index = format_indices[0] + 1 if format_indices else len(header_cols)
    header = header_cols[0:format_index]
    samples = set(header_cols[format_index:])

    _validate_vcf_header(header)
    if not samples:
        raise ErrorsWarningsException(['No samples found in the provided VCF.'], [])

    file_type = None
    if dataset_type == Dataset.DATASET_TYPE_SV_CALLS:
        if len(samples) > 1:
            raise ErrorsWarningsException([f'Multiple samples found in {vcf_filename}'], [])
        sample_id = next(iter(samples))
        file_type = next((ft for ft in SV_FILE_TYPES if data_path.replace('*', f'{sample_id}.{ft}') == vcf_filename), None)
        if not file_type:
            raise ErrorsWarningsException([f'VCF {vcf_filename} contains unexpected sample "{sample_id}"'])
        dataset_type = f'{dataset_type}__{file_type}'

    _validate_vcf_meta(meta, genome_version, dataset_type)

    return samples, file_type


def _get_vcf_header_line(vcf_file, meta):
    for line in vcf_file:
        line_str = line.decode() if isinstance(line, bytes) else line
        if line_str.startswith('#'):
            if line_str.startswith('#CHROM'):
                yield line_str
            else:
                meta_info = _get_vcf_meta_info(line_str)
                if meta_info:
                    meta[meta_info['field']].update({meta_info['id']: meta_info['type']})


def _validate_valid_vcf_name(data_path, dataset_type, path_name):
    allowed_exts = DATA_TYPE_FILE_EXTS.get(dataset_type)
    file_extensions = (allowed_exts or ()) + VCF_FILE_EXTENSIONS
    if dataset_type == Dataset.DATASET_TYPE_SV_CALLS:
        file_extensions = tuple(ext for ext in file_extensions if ext != '.vcf')
    if not data_path.endswith(file_extensions):
        raise ErrorsWarningsException([
            'Invalid VCF file format - file path must end with {}'.format(' or '.join(file_extensions))
        ])

    files_to_check = [data_path]
    if '*' in data_path:
        files_to_check = list_wildcard_match_files(data_path)
        if not files_to_check:
            raise ErrorsWarningsException([f'Data file or path {path_name or data_path} is not found.'])
        if dataset_type == Dataset.DATASET_TYPE_SV_CALLS:
            sv_file_extensions = tuple(f'.{file_type}{ext}' for ext in file_extensions for file_type in SV_FILE_TYPES)
            files_to_check = [f for f in files_to_check if f.endswith(sv_file_extensions)]
        else:
            files_to_check = files_to_check[:1]
    elif allowed_exts and data_path.endswith(allowed_exts):
        if not does_file_exist(data_path, is_folder=True):
            raise ErrorsWarningsException([f'Data file or path {data_path} is not found.'])
        files_to_check = None

    return files_to_check


def get_vcf_list(data_path, whole_bucket=False):
    file_list = list_files(data_path, whole_bucket=whole_bucket)
    if whole_bucket:
        data_path = f'gs://{data_path}'
    data_path_list = [path.replace(data_path, '') for path in file_list if path.endswith(VCF_FILE_EXTENSIONS)]
    return _merge_sharded_vcf(data_path_list)


def _merge_sharded_vcf(vcf_files):
    files_by_path = defaultdict(list)

    for vcf_file in vcf_files:
        subfolder_path, file = vcf_file.rsplit('/', 1)
        files_by_path[subfolder_path].append(file)

    # discover the sharded VCF files in each folder, replace the sharded VCF files with a single path with '*'
    for subfolder_path, files in files_by_path.items():
        if len(files) < 2:
            continue
        prefix = os.path.commonprefix(files)
        suffix_match = re.fullmatch(r'{}\d*(?P<suffix>\D.*)'.format(prefix), files[0])
        if not suffix_match:
            continue
        suffix = suffix_match.groupdict()['suffix']
        if all([re.fullmatch(r'{}\d+{}'.format(prefix, suffix), file) for file in files]):
            files_by_path[subfolder_path] = [f'{prefix}*{suffix}']

    return [f'{path}/{file}' for path, files in files_by_path.items() for file in files]
