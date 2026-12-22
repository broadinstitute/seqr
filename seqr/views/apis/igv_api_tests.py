import json
import mock
import responses

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls.base import reverse
from seqr.models import IgvSample
from seqr.utils import google_storage_utils
from seqr.views.apis.igv_api import fetch_igv_track, receive_igv_table_handler, update_individual_igv_sample, \
    receive_bulk_igv_table_handler
from seqr.views.utils.test_utils import AnvilAuthenticationTestCase, STORAGE_EMULATOR_ENV

STREAMING_READS_CONTENT = [b'CRAM\x03\x83', b'\\\t\xfb\xa3\xf7%\x01', b'[\xfc\xc9\t\xae']
PROJECT_GUID = 'R0001_1kg'
LOCAL_SAMPLE_GUID = 'S000145_na19675'
GS_SAMPLE_GUID = 'S000146_na20870'
OTHER_GS_SAMPLE_GUID = 'S000147_na20870'


@mock.patch('seqr.views.utils.permissions_utils.PM_USER_GROUP', 'project-managers')
@mock.patch.dict('os.environ', STORAGE_EMULATOR_ENV)
class IgvAPITest(AnvilAuthenticationTestCase):
    fixtures = ['users', 'social_auth', '1kg_project']

    @responses.activate
    @mock.patch('google.auth.default')
    def test_proxy_google_to_igv(self, mock_google_auth):
        self.addCleanup(google_storage_utils._get_gs_read_credentials.cache_clear)
        mock_credentials = mock.MagicMock(token='token1', valid=False)  # nosec B106
        mock_google_auth.return_value = (mock_credentials, 'test-project')

        exists_url = 'https://mock-storage.googleapis.com/storage/v1/b/readviz/o/NA20870.cram.bam.bai?fields=name&prettyPrint=false'
        track_url = 'https://storage.googleapis.com/readviz/NA20870.cram.bai'
        responses.add(responses.GET, exists_url, status=404)
        responses.add(responses.GET, track_url,
                      stream=True,
                      body=b'\n'.join(STREAMING_READS_CONTENT), status=206)

        url = reverse(fetch_igv_track, args=[GS_SAMPLE_GUID, 'gs://readviz/NA20870.cram.bam.bai'])
        self.check_require_login(url)
        response = self.client.get(url, HTTP_RANGE='bytes=100-200')
        self.assertEqual(response.status_code, 206)
        self.assertEqual(next(response.streaming_content), b'\n'.join(STREAMING_READS_CONTENT))
        self.assertEqual(responses.calls[1].request.headers.get('Range'), 'bytes=100-200')
        self.assertEqual(responses.calls[1].request.headers.get('Authorization'), 'Bearer token1')
        self.assertIsNone(responses.calls[1].request.headers.get('x-goog-user-project'))
        self.assertListEqual([call.request.url for call in responses.calls], [exists_url, track_url])
        mock_google_auth.assert_called_once_with(scopes=['https://www.googleapis.com/auth/devstorage.read_only'])
        mock_credentials.refresh.assert_called_once()

        responses.calls.reset()
        response = self.client.get(url + ' | some command')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(responses.calls), 0)

        response = self.client.get(url + '.$ext!')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(responses.calls), 0)

        url = reverse(fetch_igv_track, args=[GS_SAMPLE_GUID, 'gs://some/other/path.bam'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(responses.calls), 0)

        mock_credentials.refresh.reset_mock()
        mock_credentials.token = 'token3'  # nosec B105
        mock_credentials.valid = True
        sample = IgvSample.objects.get(guid=OTHER_GS_SAMPLE_GUID)
        sample.file_path = sample.file_path.replace('datasets-gcnv', 'fc-secure-datasets-gcnv')
        sample.individual_id = 4
        sample.save()
        anvil_project_track_url = 'https://storage.googleapis.com/fc-secure-datasets-gcnv/NA20870.bed.gz'
        responses.add(responses.GET, anvil_project_track_url,
                      stream=True,
                      body=b'\n'.join(STREAMING_READS_CONTENT), status=200)
        url = reverse(fetch_igv_track, args=[OTHER_GS_SAMPLE_GUID, 'gs://fc-secure-datasets-gcnv/NA20870.bed.gz'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

        self.login_collaborator()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertListEqual([call.request.url for call in responses.calls], [anvil_project_track_url])
        self.assertIsNone(responses.calls[0].request.headers.get('Range'))
        self.assertEqual(responses.calls[0].request.headers.get('Authorization'), 'Bearer token3')
        self.assertEqual(responses.calls[0].request.headers.get('x-goog-user-project'), 'anvil-datastorage')
        mock_google_auth.assert_called_once()
        mock_credentials.refresh.assert_not_called()
        responses.calls.reset()

        sample = IgvSample.objects.get(guid=GS_SAMPLE_GUID)
        sample.individual_id = 19
        sample.save()
        self.login_manager()
        url = reverse(fetch_igv_track, args=[GS_SAMPLE_GUID, 'gs://readviz/NA20870.cram'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(responses.calls), 0)

        sample.file_path = 'gs://test_bucket/NA21987.cram'
        sample.save()
        responses.add(responses.GET, 'https://storage.googleapis.com/test_bucket/NA21987.cram',
                      stream=True, body=b'\n'.join(STREAMING_READS_CONTENT), status=200)
        url = reverse(fetch_igv_track, args=[GS_SAMPLE_GUID, 'gs://test_bucket/NA21987.cram'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(next(response.streaming_content), b'\n'.join(STREAMING_READS_CONTENT))

    @mock.patch('seqr.utils.file_utils.os.path.isfile')
    @mock.patch('seqr.utils.file_utils.open')
    def test_proxy_local_to_igv(self, mock_open, mock_isfile):
        mock_isfile.side_effect = [False, True, False, True]
        mock_open.return_value.__enter__.return_value.read.return_value = b''.join(STREAMING_READS_CONTENT)
        mock_open.return_value.__enter__.return_value.__iter__.return_value = STREAMING_READS_CONTENT

        url = reverse(fetch_igv_track, args=[LOCAL_SAMPLE_GUID, '/readviz/NA19675.cram.bam.bai'])
        self.check_require_login(url)
        response = self.client.get(url, HTTP_RANGE='bytes=100-250')
        self.assertEqual(response.status_code, 206)
        self.assertListEqual([val for val in response.streaming_content], [b''.join(STREAMING_READS_CONTENT)])
        mock_open.assert_called_once_with('/readviz/NA19675.cram.bai', 'rb')
        mock_open.return_value.__enter__.return_value.seek.assert_called_once_with(100)
        mock_open.return_value.__enter__.return_value.read.assert_called_once_with(151)

        # test no byte range
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertListEqual([val for val in response.streaming_content], STREAMING_READS_CONTENT)
        mock_open.assert_called_with('/readviz/NA19675.cram.bai', 'rb')

        mock_open.reset_mock()
        url = reverse(fetch_igv_track, args=[LOCAL_SAMPLE_GUID, '/some/local/path.bam'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)
        mock_open.assert_not_called()

    @responses.activate
    def test_receive_alignment_table_handler(self):
        responses.add(
            responses.POST,
            'https://mock-storage.googleapis.com/upload/storage/v1/b/seqr-scratch-temp/o?uploadType=multipart',
            json={},
        )
        url = reverse(receive_igv_table_handler, args=[PROJECT_GUID])
        self.check_pm_login(url)

        # Send invalid requests
        f = SimpleUploadedFile('samples.csv', b"NA19675\nNA19679,gs://readviz/NA19679.bam")
        response = self.client.post(url, data={'f': f})
        self.assertEqual(response.status_code, 400)
        self.assertDictEqual(response.json(), {'errors': ['Must contain 2 or 3 columns: NA19675']})

        f = SimpleUploadedFile('samples.csv', b"NA19675, /readviz/NA19675.cram\nNA19679,gs://readviz/NA19679.bam")
        response = self.client.post(url, data={'f': f})
        self.assertEqual(response.status_code, 400)
        self.assertDictEqual(response.json(), {'errors': ['The following Individual IDs do not exist: NA19675']})

        # Send valid request
        f = SimpleUploadedFile('samples.csv', b"NA19675_1,/readviz/NA19675.cram\nNA19675_1,gs://readviz/batch_10.dcr.bed.gz,NA19675\nNA19679,gs://readviz/NA19679.bam")
        response = self.client.post(url, data={'f': f})
        self.assertEqual(response.status_code, 200)

        response_json = response.json()
        self.assertSetEqual(set(response_json.keys()), {'uploadedFileId', 'errors', 'warnings', 'info', 'updates'})
        self.assertListEqual(response_json['errors'], [])
        self.assertListEqual(response_json['warnings'], [])
        self.assertListEqual(
            response_json['info'], ['Parsed 3 rows in 2 individuals from samples.csv', 'No change detected for 1 rows'])
        self.assertListEqual(sorted(response_json['updates'], key=lambda o: o['individualGuid']), [
            {'individualGuid': 'I000001_na19675', 'individualId': 'NA19675_1', 'filePath': 'gs://readviz/batch_10.dcr.bed.gz', 'indexFilePath': None, 'sampleId': 'NA19675'},
            {'individualGuid': 'I000003_na19679', 'individualId': 'NA19679', 'filePath': 'gs://readviz/NA19679.bam', 'indexFilePath': None, 'sampleId': None},
        ])

        # test data manager access
        self.login_data_manager_user()
        response = self.client.post(url, data={'f': f})
        self.assertEqual(response.status_code, 200)

    @mock.patch('seqr.views.apis.igv_api.load_uploaded_file')
    def test_receive_bulk_alignment_table_handler(self, mock_load_uploaded_file):
        url = reverse(receive_bulk_igv_table_handler)
        self.check_pm_login(url)

        # Send invalid requests
        response = self.client.post(url, content_type='application/json', data=json.dumps({}))
        self.assertEqual(response.status_code, 400)
        self.assertDictEqual(response.json(), {'errors': ['No file uploaded']})

        uploaded_file_id = 'test_file_id'
        request_data = json.dumps({'mappingFile': {'uploadedFileId': uploaded_file_id}})
        pm_projects_rows = [
            ['1kg project nåme with uniçøde', 'NA19675_1', 'gs://readviz/batch_10.dcr.bed.gz', 'NA19675'],
            ['1kg project nåme with uniçøde', 'NA19675_1', 'gs://readviz/NA19675_1.bam', 'gs://readviz-index/NA19675_1.bai'],
            ['1kg project nåme with uniçøde', 'NA20870', 'gs://readviz/NA20870.cram'],
            ['Test Reprocessed Project', 'NA20885', 'gs://readviz/NA20885.cram'],
        ]
        rows = pm_projects_rows + [['Non-Analyst Project', 'NA21234', 'gs://readviz/NA21234.cram']]
        mock_load_uploaded_file.return_value = [['NA19675']] + rows
        response = self.client.post(url, content_type='application/json', data=request_data)
        self.assertEqual(response.status_code, 400)
        self.assertDictEqual(response.json(), {'errors': ['Must contain 3 or 4 columns: NA19675']})

        mock_load_uploaded_file.return_value = rows + [
            ['Non-project', 'NA19675_1', 'gs://readviz/NA19679.bam'],
            ['1kg project nåme with uniçøde', 'NA19675', 'gs://readviz/batch_10.dcr.bed.gz'],
        ]
        response = self.client.post(url, content_type='application/json', data=request_data)
        self.assertEqual(response.status_code, 400)
        self.assertDictEqual(response.json(), {'errors': [
            'The following Individuals do not exist: NA19675 (1kg project nåme with uniçøde), NA21234 (Non-Analyst Project), NA19675_1 (Non-project)']})

        # Send valid request
        mock_load_uploaded_file.return_value = pm_projects_rows
        response = self.client.post(url, content_type='application/json', data=request_data)
        self.assertEqual(response.status_code, 200)

        response_json = response.json()
        self.assertSetEqual(set(response_json.keys()), {'uploadedFileId', 'errors', 'warnings', 'info', 'updates'})
        self.assertListEqual(response_json['errors'], [])
        self.assertListEqual(response_json['warnings'], [])
        self.assertListEqual(response_json['info'], ['Parsed 4 rows in 3 individuals', 'No change detected for 1 rows'])
        updates = [
            {'individualGuid': 'I000001_na19675', 'individualId': 'NA19675_1', 'filePath': 'gs://readviz/batch_10.dcr.bed.gz', 'indexFilePath': None, 'sampleId': 'NA19675'},
            {'individualGuid': 'I000001_na19675', 'individualId': 'NA19675_1', 'filePath': 'gs://readviz/NA19675_1.bam',
             'indexFilePath': 'gs://readviz-index/NA19675_1.bai', 'sampleId': None},
            {'individualGuid': 'I000015_na20885', 'individualId': 'NA20885', 'filePath': 'gs://readviz/NA20885.cram', 'indexFilePath': None, 'sampleId': None},
        ]
        self.assertListEqual(sorted(response_json['updates'], key=lambda o: o['individualGuid']), updates)

        # test data manager access
        self.login_data_manager_user()
        rows[2].append('gs://readviz-index/NA20870.crai')
        mock_load_uploaded_file.return_value = rows
        response = self.client.post(url, content_type='application/json', data=request_data)
        self.assertEqual(response.status_code, 200)
        response_json = response.json()
        self.assertListEqual(response_json['info'], ['Parsed 5 rows in 4 individuals'])
        self.assertListEqual(sorted(response_json['updates'], key=lambda o: o['individualGuid']), updates[:2] + [
            {'individualGuid': 'I000007_na20870', 'individualId': 'NA20870', 'sampleId': None,
             'filePath': 'gs://readviz/NA20870.cram', 'indexFilePath': 'gs://readviz-index/NA20870.crai'},
            updates[2],
            {'individualGuid': 'I000018_na21234', 'individualId': 'NA21234', 'filePath': 'gs://readviz/NA21234.cram', 'indexFilePath': None, 'sampleId': None}
        ])


    @responses.activate
    @mock.patch('seqr.views.apis.igv_api.IGV_LOCAL_FILE_DIR', '/readviz')
    @mock.patch('seqr.utils.file_utils.os.path.isfile')
    def test_add_alignment_sample(self, mock_local_file_exists):
        url = reverse(update_individual_igv_sample, args=['I000001_na19675'])
        self.check_pm_login(url)

        # Send invalid requests
        response = self.client.post(url, content_type='application/json', data=json.dumps({}))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.reason_phrase, 'request must contain fields: filePath')

        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': 'invalid_path.txt', 'indexFilePath': None,
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase,
            'Invalid file extension for "invalid_path.txt" - valid extensions are bam, cram, bigWig, junctions.bed.gz, bed.gz')

        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/../etc/NA19675.cram', 'indexFilePath': None,
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase, 'Invalid file path "/readviz/../etc/NA19675.cram" - path traversal is not allowed')

        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz-index/NA19675.cram', 'indexFilePath': None,
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase,
            'Invalid file path "/readviz-index/NA19675.cram" - local files must be in the configured IGV file directory')

        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/NA19675.cram', 'indexFilePath': '/readviz-index/NA19675.cram.crai',
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase,
            'Invalid file path "/readviz-index/NA19675.cram.crai" - local files must be in the configured IGV file directory')

        with mock.patch('seqr.views.apis.igv_api.IGV_LOCAL_FILE_DIR', None):
            response = self.client.post(url, content_type='application/json', data=json.dumps({
                'filePath': '/readviz/NA19675.cram', 'indexFilePath': None,
            }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase, 'Invalid file path "/readviz/NA19675.cram" - local IGV files are not configured')
        mock_local_file_exists.assert_not_called()
        self.assertEqual(len(responses.calls), 0)

        mock_local_file_exists.return_value = False
        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/NA19675_new.cram', 'indexFilePath': None,
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.reason_phrase, 'Error accessing "/readviz/NA19675_new.cram"')

        new_cram_url = 'https://mock-storage.googleapis.com/storage/v1/b/readviz/o/NA19675_new.cram?fields=name&prettyPrint=false'
        responses.add(responses.GET, new_cram_url, status=404)
        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': 'gs://readviz/NA19675_new.cram', 'indexFilePath': None,
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.reason_phrase, 'Error accessing "gs://readviz/NA19675_new.cram"')
        self.assertListEqual([call.request.url for call in responses.calls], [new_cram_url])
        responses.calls.reset()

        mock_local_file_exists.return_value = True
        new_crai_url = 'https://mock-storage.googleapis.com/storage/v1/b/readviz/o/NA19675_new.crai?fields=name&prettyPrint=false'
        responses.add(responses.GET, new_crai_url, status=404)
        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/NA19675.new.cram', 'indexFilePath': 'gs://readviz/NA19675_new.crai',
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.reason_phrase, 'Error accessing "gs://readviz/NA19675_new.crai"')
        self.assertListEqual([call.request.url for call in responses.calls], [new_crai_url])
        responses.calls.reset()

        # Send valid request
        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/NA19675.new.cram', 'indexFilePath': '/readviz/index/NA19675.cram.crai',
        }))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), {'igvSamplesByGuid': {'S000145_na19675': {
            'projectGuid': PROJECT_GUID, 'individualGuid': 'I000001_na19675', 'sampleGuid': 'S000145_na19675',
            'familyGuid': 'F000001_1', 'filePath': '/readviz/NA19675.new.cram',
            'indexFilePath': '/readviz/index/NA19675.cram.crai', 'sampleId': None, 'sampleType': 'alignment'}}})
        mock_local_file_exists.assert_has_calls([
            mock.call('/readviz/NA19675.new.cram'), mock.call('/readviz/index/NA19675.cram.crai'),
        ])

        gcnv_url = 'https://mock-storage.googleapis.com/storage/v1/b/readviz/o/batch_10.dcr.bed.gz?fields=name&prettyPrint=false'
        responses.add(responses.GET, gcnv_url, json={})
        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': 'gs://readviz/batch_10.dcr.bed.gz', 'sampleId': 'NA19675', 'indexFilePath': None,
        }))
        self.assertEqual(response.status_code, 200)
        response_json = response.json()

        self.assertSetEqual(set(response_json.keys()), {'igvSamplesByGuid', 'individualsByGuid'})
        self.assertEqual(len(response_json['igvSamplesByGuid']), 1)
        sample_guid = next(iter(response_json['igvSamplesByGuid']))
        self.assertDictEqual(response_json['igvSamplesByGuid'][sample_guid], {
            'projectGuid': PROJECT_GUID, 'individualGuid': 'I000001_na19675', 'sampleGuid': sample_guid,
            'familyGuid': 'F000001_1',  'filePath': 'gs://readviz/batch_10.dcr.bed.gz', 'indexFilePath': None, 'sampleId': 'NA19675', 'sampleType': 'gcnv'})
        self.assertListEqual(list(response_json['individualsByGuid'].keys()), ['I000001_na19675'])
        self.assertSetEqual(
            set(response_json['individualsByGuid']['I000001_na19675']['igvSampleGuids']),
            {'S000145_na19675', sample_guid}
        )
        self.assertListEqual([call.request.url for call in responses.calls], [gcnv_url])
        responses.calls.reset()

        junctions_url = 'https://mock-storage.googleapis.com/storage/v1/b/readviz/o/batch_10.junctions.bed.gz?fields=name&prettyPrint=false'
        responses.add(responses.GET, junctions_url, json={})
        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': 'gs://readviz/batch_10.junctions.bed.gz', 'sampleId': 'NA19675',
        }))
        self.assertEqual(response.status_code, 200)
        self.assertListEqual([call.request.url for call in responses.calls], [junctions_url])
        response_json = response.json()
        self.assertEqual(len(response_json['igvSamplesByGuid']), 1)
        junctions_sample_guid = next(iter(response_json['igvSamplesByGuid']))
        self.assertNotEqual(sample_guid, junctions_sample_guid)
        self.assertDictEqual(response_json['igvSamplesByGuid'][junctions_sample_guid], {
            'projectGuid': PROJECT_GUID, 'individualGuid': 'I000001_na19675', 'sampleGuid': junctions_sample_guid,
            'familyGuid': 'F000001_1',  'filePath': 'gs://readviz/batch_10.junctions.bed.gz', 'sampleId': 'NA19675',
            'indexFilePath': None, 'sampleType': 'spliceJunctions'})

        # test data manager access
        self.login_data_manager_user()
        response = self.client.post(url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/NA19675_new.cram',
        }))
        self.assertEqual(response.status_code, 200)

        # Test External AnVIL projects
        ext_anvil_edit_url = reverse(update_individual_igv_sample, args=['I000019_na21987'])
        self.login_collaborator()
        response = self.client.post(ext_anvil_edit_url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/NA21987.cram',
        }))
        self.assertEqual(response.status_code, 403)

        self.login_manager()
        responses.calls.reset()
        response = self.client.post(ext_anvil_edit_url, content_type='application/json', data=json.dumps({
            'filePath': '/readviz/NA21987.cram',
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase,
            'Invalid file path "/readviz/NA21987.cram" - AnVIL project files must be in the workspace bucket')

        response = self.client.post(ext_anvil_edit_url, content_type='application/json', data=json.dumps({
            'filePath': 'gs://test_bucket_other/NA21987.cram',
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase,
            'Invalid file path "gs://test_bucket_other/NA21987.cram" - AnVIL project files must be in the workspace bucket')

        response = self.client.post(ext_anvil_edit_url, content_type='application/json', data=json.dumps({
            'filePath': 'gs://test_bucket/%2e%2e/readviz/NA21987.cram',
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase,
            'Invalid file path "gs://test_bucket/%2e%2e/readviz/NA21987.cram" - path traversal is not allowed')

        response = self.client.post(ext_anvil_edit_url, content_type='application/json', data=json.dumps({
            'filePath': 'gs://test_bucket/NA21987.cram', 'indexFilePath': 'gs://readviz/NA21987.cram.crai',
        }))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.reason_phrase,
            'Invalid file path "gs://readviz/NA21987.cram.crai" - AnVIL project files must be in the workspace bucket')
        self.assertEqual(len(responses.calls), 0)

        workspace_bucket_url = 'https://mock-storage.googleapis.com/storage/v1/b/test_bucket/o/NA21987.cram?fields=name&prettyPrint=false'
        responses.add(responses.GET, workspace_bucket_url, json={})
        response = self.client.post(ext_anvil_edit_url, content_type='application/json', data=json.dumps({
            'filePath': 'gs://test_bucket/NA21987.cram',
        }))
        self.assertEqual(response.status_code, 200)
