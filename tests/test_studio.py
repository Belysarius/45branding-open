from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

from PIL import Image, ImageDraw

import branding45 as core
import branding_canvas as canvas
from branding_provider import BrandingProvider, load_material
from image_backends import ImageBackend
from provider import ProviderError, configured_endpoint
from studio import Studio


def encoded_shape(number):
    image = Image.new('RGBA', (70, 70))
    ImageDraw.Draw(image).polygon(((8, 57), (14 + number, 10), (61, 42)), fill='#7A1634')
    with BytesIO() as output:
        image.save(output, format='PNG')
        return b64encode(output.getvalue()).decode('ascii')


class ImageFixture:
    def __init__(self):
        self.calls = []

    def post(self, endpoint, payload, **options):
        self.calls.append((endpoint, payload))
        return {'format': 'png', 'image': encoded_shape(len(self.calls))}


class TextFixture:
    def __init__(self):
        self.calls = []
        self.directions = 0
        self.reviews = 0

    def post(self, endpoint, payload, **options):
        self.calls.append(payload)
        if 'tools' in payload:
            parts = [{'type': 'output_text', 'text': 'Citation fixture.', 'annotations': [
                {'type': 'url_citation', 'url': 'https://example.org/reference', 'title': 'Reference'}]}]
            return {'status': 'completed', 'output': [{'type': 'message', 'content': parts}]}
        operation = payload['text']['format']['name'].removeprefix('branding_')
        fields = payload['text']['format']['schema']['properties']
        output = {key: True if spec == canvas.BOOL else 9 if spec == canvas.SCORE else 'Fixture detail.'
                  for key, spec in fields.items()}
        if 'visible_lettering' in output:
            output['visible_lettering'] = ''
        if operation == 'design_intent':
            output['subjects'] = [dict(subject=f'Subject {i}', relationship='Fixture relationship.',
                                       construction=f'Construction {i}', misreading_risk='Fixture risk.')
                                  for i in range(3)]
        if operation == 'identity':
            self.directions += 1
            output |= {key: ['Fixture item.'] for key, spec in fields.items() if spec == core.STRING_LIST}
            output |= {'brand_name': 'Fixture', 'lettering': '', 'mark_type': 'icon', 'subject_index': 1,
                       'visual_mechanism': f'Direction {self.directions}', 'text_color': '#171717',
                       'background_color': '#FFFFFF', 'palette': [{'role': 'Ink', 'hex': '#171717'},
                                                                      {'role': 'Paper', 'hex': '#FFFFFF'}],
                       'alternatives': [{'construction': 'First alternative', 'tradeoff': 'A'},
                                        {'construction': 'Second alternative', 'tradeoff': 'B'}]}
        if operation == 'sketch_critique':
            self.reviews += 1
            if self.reviews == 1:
                output['confidence'] = 4
        if operation == 'guidelines':
            output |= {key: ['Fixture item.'] for key, spec in fields.items() if spec == core.STRING_LIST}
        return {'status': 'completed', 'output': [{'type': 'message', 'content': [
            {'type': 'output_text', 'text': json.dumps(output)}]}]}


class StudioTest(unittest.TestCase):
    def test_local_flow_and_export(self):
        image_transport, text_transport = ImageFixture(), TextFixture()
        images = ImageBackend('bridge', 'http://127.0.0.1:9999/image', 'local/sketch', 'local/final',
                              transport=image_transport)
        material = {'skills': {'sketch': 'Operator sketch skill.'},
                    'training_examples': {'identity': ['Operator example.']}}
        provider = BrandingProvider('reasoning-fixture', 'http://127.0.0.1:9998/responses', images,
                                    material=material, web_search=True, transport=text_transport)
        with TemporaryDirectory() as directory, Studio(0, Path(directory) / 'studio.sqlite3', provider) as studio:
            studio.auth.set_owner('owner', 'fixture-passphrase-123')
            thread = Thread(target=studio.serve_forever, daemon=True)
            thread.start()
            cookie, csrf = '', ''

            def call(path, body=None, *, expected=200, origin=None):
                headers = {'Cookie': cookie, 'X-Builder-Token': csrf}
                if body is not None:
                    headers |= {'Origin': origin or studio.origin, 'Content-Type': 'application/json'}
                req = Request(studio.origin + path, None if body is None else json.dumps(body).encode(), headers)
                try:
                    with urlopen(req, timeout=5) as response:
                        self.assertEqual(response.status, expected)
                        data = response.read()
                        if response.headers.get_content_type() == 'application/json':
                            data = json.loads(data)
                        return data, response.headers
                except HTTPError as error:
                    self.assertEqual(error.code, expected)
                    error.close()
                    return None, {}

            def finished(key):
                deadline = monotonic() + 10
                while monotonic() < deadline:
                    state, _ = call(f'/api/branding?id={key}')
                    if state['phase'] not in ('research', 'concepts'):
                        return state
                    sleep(0.03)
                self.fail('Branding worker did not finish.')

            try:
                call('/api/branding', expected=401)
                call('/api/login', {'username': 'owner', 'password': 'fixture-passphrase-123'},
                     expected=403, origin='https://unrelated.example')
                _, headers = call('/api/login', {'username': 'owner', 'password': 'fixture-passphrase-123'})
                cookie = headers['Set-Cookie'].split(';', 1)[0]
                state, _ = call('/api/state')
                self.assertNotIn('token', json.dumps(state).lower())
                csrf = state['csrf']
                self.assertIn(b'id="brief-form"', call('/branding')[0])
                call('/branding-case/01.webp', expected=404)
                key = call('/api/branding/create', {'name': 'Fixture', 'brief': 'Private fixture brief',
                           'topic': 'Public fixture topic', 'mark_type': 'icon', 'references': [encoded_shape(1), encoded_shape(2)],
                           'font_roles': {'logo': 'Nunito'}})[0]['id']
                call('/api/branding/memory', {'id': key, 'key': 'tone', 'value': 'Calm'})
                self.assertEqual(call(f'/api/branding/memory?id={key}')[0]['preferences'], {'tone': 'Calm'})
                with self.assertRaises(LookupError):
                    studio.branding.summary('other-owner', key)
                call('/api/branding/start', {'id': key})
                project = finished(key)
                self.assertEqual(project['phase'], 'review', project['error'])
                self.assertEqual(project['reference_count'], 2)
                self.assertTrue(any(sketch['critique']['confidence'] == 4 for sketch in project['sketches']))
                self.assertEqual(project['research']['sources'], {'https://example.org/reference': 'Reference'})
                self.assertEqual(text_transport.calls[0]['input'], 'Public fixture topic')
                self.assertNotIn('Private fixture brief', json.dumps(text_transport.calls[0]))
                cold_reads = [job for job in text_transport.calls
                              if job.get('text', {}).get('format', {}).get('name') == 'branding_cold_read']
                self.assertTrue(cold_reads)
                self.assertTrue(all(job['input'][0]['content'][0]['text'] == '{}' for job in cold_reads))
                self.assertFalse(any('Operator example.' in json.dumps(job) for job in cold_reads))
                self.assertTrue(any('Operator example.' in job['instructions'] for job in text_transport.calls))
                self.assertTrue(any('Operator sketch skill.' in payload['prompt'] for _, payload in image_transport.calls))
                first = project['concepts'][0]['revision']
                bundle_url = f'/api/branding/asset?id={key}&revision={first}&kind=bundle'
                call(bundle_url, expected=400)
                call('/api/branding/start', {'id': key, 'revise': first, 'feedback': 'Try a narrower cut.'})
                revised = finished(key)
                self.assertEqual(revised['phase'], 'review', revised['error'])
                last = revised['concepts'][-1]['revision']
                self.assertNotEqual(first, last)
                call('/api/branding/approve', {'id': key, 'revision': last})
                call(bundle_url, expected=400)
                bundle, _ = call(f'/api/branding/asset?id={key}&revision={last}&kind=bundle')
                with ZipFile(BytesIO(bundle)) as archive:
                    svg = archive.read('logo.svg')
                    root = ElementTree.fromstring(svg)
                    self.assertTrue(list(root.iter(core.SVG_NS + 'path')))
                    self.assertFalse(list(root.iter(core.SVG_NS + 'image')))
                    self.assertIn('brand-book.html', archive.namelist())
                    self.assertIn('save-in-illustrator.jsx', archive.namelist())
                    self.assertIn('sketches/sketch-02.png', archive.namelist())
                    self.assertEqual(json.loads(archive.read('receipt.json'))['model_stages']['artwork']['model'], 'local/final')
            finally:
                studio.shutdown()
                thread.join(timeout=5)

    def test_provider_boundaries(self):
        self.assertEqual(load_material(None), {'skills': {}, 'training_examples': {}})
        for endpoint in ('file:///etc/passwd', 'http://remote.example/', 'https://user:pass@remote.example/',
                         'https://remote.example/?secret=x'):
            with self.assertRaises(ValueError):
                configured_endpoint(endpoint)
        fixture = ImageFixture()
        image = ImageBackend('bridge', 'https://example.org/image', 'a/sketch', 'b/vector', transport=fixture)
        image.generate('sketch', 'Draw a sketch.', ('data:image/png;base64,example',))
        self.assertEqual(fixture.calls[0][1]['model'], 'a/sketch')
        self.assertEqual(fixture.calls[0][1]['images'], ['data:image/png;base64,example'])

        class UrlFixture:
            def post(self, *args, **values):
                return {'format': 'png', 'url': 'https://example.org/external.png'}

        image.transport = UrlFixture()
        with self.assertRaisesRegex(ProviderError, 'inline base64'):
            image.generate('artwork', 'Build an asset.')

    def test_optional_direct_image_api_uses_a_separate_edit_route(self):
        class DirectFixture:
            def post(self, endpoint, payload, **options):
                self.request = endpoint, payload
                return {'output_format': 'png', 'data': [{'b64_json': encoded_shape(0)}]}

        direct = DirectFixture()
        backend = ImageBackend('openai', 'https://api.openai.com/v1/images', 'selected-sketch', 'selected-art',
                               transport=direct)
        image = backend.generate('sketch', 'Draw this.', ('data:image/png;base64,example',))
        canvas.png_reference(image)
        endpoint, payload = direct.request
        self.assertTrue(endpoint.endswith('/images/edits'))
        self.assertEqual(payload['model'], 'selected-sketch')
        self.assertEqual(payload['images'], [{'image_url': 'data:image/png;base64,example'}])


if __name__ == '__main__':
    unittest.main()
