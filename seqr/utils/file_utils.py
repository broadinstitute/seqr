import glob
import gzip
import io
import os

from seqr.utils.google_storage_utils import is_google_bucket_file_path, does_gs_file_exist, does_gs_folder_exist, \
    google_bucket_file_stream, google_bucket_read_bytes, get_gs_files, get_gs_wildcard_match_files


def does_file_exist(file_path, is_folder=False):
    if is_google_bucket_file_path(file_path):
        exists_func = does_gs_folder_exist if is_folder else does_gs_file_exist
        return exists_func(file_path)
    return os.path.isfile(file_path)


def list_files(files_dir, whole_bucket=False):
    if whole_bucket or is_google_bucket_file_path(files_dir):
        return get_gs_files(files_dir, whole_bucket=whole_bucket)
    return _list_local_wildcard_files(f'{files_dir.rstrip("/")}/**', recursive=True)


def list_wildcard_match_files(wildcard_path):
    if is_google_bucket_file_path(wildcard_path):
        return get_gs_wildcard_match_files(wildcard_path)
    return _list_local_wildcard_files(wildcard_path)


def _list_local_wildcard_files(wildcard_path, **kwargs):
    return [file_path for file_path in glob.glob(wildcard_path, **kwargs) if os.path.isfile(file_path)]


def file_iter(file_path, raw_content=False, no_project=False):
    if not does_file_exist(file_path):
        raise FileNotFoundError(f'Could not access file {file_path}')
    is_gz = file_path.endswith('gz')
    mode = 'rb' if raw_content or is_gz else 'r'
    file_stream = google_bucket_file_stream(no_project) if is_google_bucket_file_path(file_path) else open
    with file_stream(file_path, mode) as f:
        if is_gz:
            f = gzip.open(f, 'r' if raw_content else 'rt')
        for line in f:
            yield line


def file_bytes_iter(file_path, first_byte, last_byte, raw_content=False):
    if not does_file_exist(file_path):
        raise FileNotFoundError(f'Could not access file {file_path}')
    if is_google_bucket_file_path(file_path):
        data = google_bucket_read_bytes(file_path, first_byte, last_byte)
    else:
        with open(file_path, 'rb') as f:
            f.seek(first_byte)
            data = f.read(last_byte - first_byte+1)

    if file_path.endswith('gz'):
        lines = gzip.open(io.BytesIO(data))
    else:
        lines = data.splitlines(keepends=True)
    try:
        for line in lines:
            if not raw_content:
                line = line.decode('utf-8')
            yield line
    except EOFError:
        return
