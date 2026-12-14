"""Independent image generation for hosted or local models."""

from base64 import b64decode
from io import BytesIO
import os

from PIL import Image, UnidentifiedImageError

from provider import JsonEndpoint, ProviderError, configured_endpoint


RASTER_FORMATS = {'png': 'PNG', 'jpeg': 'JPEG', 'webp': 'WEBP'}
MAX_ART_BYTES = 3_500_000


def decode_image(encoded):
    try:
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_ART_BYTES + 2) // 3):
            raise ValueError
        data = b64decode(encoded, validate=True)
        if not data or len(data) > MAX_ART_BYTES:
            raise ValueError
        return data
    except ValueError:
        raise ProviderError('The image backend must return bounded inline base64 artwork.') from None


def raster_png(data, declared):
    try:
        with Image.open(BytesIO(data), formats=list(RASTER_FORMATS.values())) as image:
            if image.format != RASTER_FORMATS[declared] or max(image.size) > 2048 or getattr(image, 'is_animated', False):
                raise ValueError
            image.load()
            pixels = image.convert('RGBA')
        pixels.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        with BytesIO() as stream:
            pixels.save(stream, format='PNG', optimize=True)
            result = stream.getvalue()
        if len(result) > 2_000_000:
            raise ValueError
    except (KeyError, OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        raise ProviderError('Expected a still PNG, JPEG or WebP within the studio image limits.') from None
    return result


def trace_png(data):
    try:
        import vtracer
    except ImportError:
        raise ProviderError('Install the pinned VTracer dependency to export raster artwork as editable SVG.') from None
    with Image.open(BytesIO(data)) as image:
        width, height = image.size
    try:
        svg = vtracer.convert_raw_image_to_svg(data, img_format='png', colormode='color',
                                               hierarchical='cutout', mode='spline', filter_speckle=8)
    except Exception:
        raise ProviderError('Raster tracing failed. Try a clean, flat logo draft or use a vector backend.') from None
    # VTracer supplies dimensions, but its older SVG writer omits a viewBox.
    if '<svg ' in svg and 'viewBox=' not in svg.partition('<svg ')[2].partition('>')[0]:
        svg = svg.replace('<svg ', f'<svg viewBox="0 0 {width} {height}" ', 1)
    return svg.encode('utf-8')


class ImageBackend:
    def __init__(self, protocol, endpoint, sketch_model, artwork_model, *, token='', artwork_format='png',
                 transport=None):
        if protocol not in ('bridge', 'openai') or artwork_format not in ('png', 'svg'):
            raise ValueError('Choose bridge or openai and png or svg for the artwork output.')
        for value in (sketch_model, artwork_model):
            if not 1 <= len(value) <= 160 or any(ord(char) < 32 for char in value):
                raise ValueError('Configure an image model ID for both stages.')
        self.protocol = protocol
        self.endpoint = configured_endpoint(endpoint)
        self.sketch_model = sketch_model
        self.artwork_model = artwork_model
        self.artwork_format = artwork_format
        self.transport = transport or JsonEndpoint(token)

    def generate(self, purpose, prompt, references=()):
        if purpose not in ('sketch', 'artwork'):
            raise ValueError('Unknown image generation stage.')
        model, requested = ((self.sketch_model, 'png') if purpose == 'sketch'
                            else (self.artwork_model, self.artwork_format))
        if self.protocol == 'bridge':
            result = self.transport.post(self.endpoint, {'purpose': purpose, 'model': model, 'prompt': prompt,
                                         'format': requested, 'size': '1024x1024', 'images': list(references)}, timeout=150)
            encoded, returned = result.get('image'), result.get('format')
        else:
            payload = {'model': model, 'prompt': prompt, 'n': 1, 'size': '1024x1024', 'output_format': requested}
            route = 'generations'
            if references:
                route = 'edits'
                payload['images'] = [{'image_url': value} for value in references]
            result = self.transport.post(f'{self.endpoint.rstrip("/")}/{route}', payload, timeout=150)
            try:
                encoded = result['data'][0]['b64_json']
            except (KeyError, TypeError, IndexError):
                raise ProviderError('The image endpoint did not return inline base64 artwork.') from None
            returned = result.get('output_format', requested)
        data = decode_image(encoded)
        if purpose == 'artwork' and returned == 'svg':
            return data
        if not isinstance(returned, str) or returned not in RASTER_FORMATS:
            raise ProviderError('The backend returned an unsupported image format for this stage.')
        png = raster_png(data, returned)
        return png if purpose == 'sketch' else trace_png(png)


def configured_images(env=os.environ):
    protocol = env.get('BRANDING_IMAGE_BACKEND', 'bridge')
    endpoint = env.get('BRANDING_IMAGE_ENDPOINT')
    if protocol == 'openai':
        endpoint = endpoint or 'https://api.openai.com/v1/images'
        token = env.get('BRANDING_IMAGE_TOKEN') or (env.get('OPENAI_API_KEY', '') if
                                                    endpoint == 'https://api.openai.com/v1/images' else '')
    else:
        token = env.get('BRANDING_IMAGE_TOKEN', '')
    default_model = env.get('BRANDING_IMAGE_MODEL', '')
    sketch = env.get('BRANDING_SKETCH_MODEL') or default_model
    artwork = env.get('BRANDING_ARTWORK_MODEL') or default_model
    if not endpoint and not sketch and not artwork:
        return None
    if not endpoint:
        raise ValueError('Set BRANDING_IMAGE_ENDPOINT for your image backend.')
    return ImageBackend(protocol, endpoint, sketch, artwork, token=token,
                        artwork_format=env.get('BRANDING_ARTWORK_FORMAT', 'png'))
