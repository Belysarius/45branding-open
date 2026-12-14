# .45branding Open

A self-hosted AI identity workspace. Start with a brief, follow research and saved sketches, compare revisions, and approve the exact logo before downloading its production kit.

The public edition comes with an empty design profile. **Bring your own skills, rules, reference material, and training examples.** Supply a reasoning model with vision and structured output. Pick an independent image model for sketching and final artwork. The app can use your approved examples as context. Fine-tuning and model weights are managed separately by your chosen model provider.

## Run the studio

Requires Python 3.11 or 3.12. The studio is a single-owner application bound to `127.0.0.1`.

```sh
python -m venv .venv
```

Activate `.venv` for your platform, then run:

```sh
python -m pip install -r requirements.txt
python studio.py --set-owner
python studio.py
```

Open [the local studio](http://127.0.0.1:8878/branding). Use `--port` or `--database` to choose another local instance. The owner password is prompted and hashed locally. Projects, sessions, attachments and approval records stay in the local instance. Each started job can send its brief and authorized context to the selected backends. Sign in to save a brief and configure model access before starting generation.

## Choose your backends

Set these in your shell before starting the studio. Keep tokens in environment variables or your host's secret manager.

| Setting | Purpose |
| --- | --- |
| `BRANDING_REASONING_MODEL` | Model for vision, brief interpretation, structured planning, critique and guidelines |
| `BRANDING_REASONING_ENDPOINT` | Full Responses-compatible URL. Defaults to `https://api.openai.com/v1/responses` |
| `BRANDING_REASONING_TOKEN` | Bearer token for that endpoint. `OPENAI_API_KEY` is recognized only at the default OpenAI URL |
| `BRANDING_WEB_SEARCH` | Set to `1` for a reasoning endpoint that supports the `web_search` tool. The request sends only the public topic |
| `BRANDING_IMAGE_BACKEND` | `bridge` by default, or `openai` for the direct OpenAI Images API |
| `BRANDING_IMAGE_ENDPOINT` | Full bridge URL such as `http://127.0.0.1:8189/render`. In `openai` mode set the images base URL or use its default |
| `BRANDING_IMAGE_TOKEN` | Optional bearer token dedicated to the chosen image endpoint |
| `BRANDING_IMAGE_MODEL` | Default for both image stages. Overrides are `BRANDING_SKETCH_MODEL` and `BRANDING_ARTWORK_MODEL` |
| `BRANDING_ARTWORK_FORMAT` | `png` by default. Use `svg` when the artwork backend supports native vectors |
| `BRANDING_MATERIAL_FILE` | Path to your private skills and examples JSON file |

The image bridge is independent of the reasoning provider. Use it with a local workflow or a hosted model such as a Diffusers, ComfyUI or FLUX deployment. A service with a different API needs a thin adapter implementing the contract below. The selected model or workflow must accept reference images for reference-guided generation and revisions.

### Image bridge contract

The studio sends `POST` to the operator-configured URL. The body contains `purpose` (`sketch` or `artwork`), `model`, `prompt`, `size` (currently `1024x1024`), `format` (`png` or `svg`), and `images` (zero or more inline raster data URLs). The grid and starting sketch can be included for the sketch stage. Forward the supplied inputs to the model or workflow you control.

Return `{"format":"png","image":"<base64-encoded image bytes>"}` or set `format` to `jpeg`, `webp`, or `svg` as appropriate. Sketches accept still raster results and are normalized to PNG. Artwork accepts a static, editable SVG or a raster image that the studio traces with VTracer. Inspect traced curves, lettering, and colors in the approval view. Use a flat, clean raster with transparent background for better tracing. The bridge returns inline bytes, so the studio requires no result URL fetches or temporary public uploads. Remote endpoints use HTTPS. Local HTTP endpoints use `127.0.0.1` or `::1`.

For OpenAI image models, select the direct `openai` backend and set a model ID that supports the input and output format you need. Sketches use the edits endpoint for visual references. Direct SVG output requires [the applicable model and project access](https://developers.openai.com/api/docs/guides/image-generation#generate-svg-output).

## Provide design knowledge

Copy `material.example.json` to a private path and set `BRANDING_MATERIAL_FILE` to that path. The `skills` object maps a workflow stage to your instruction text. The `training_examples` object maps a stage to up to six examples written as text. You can supply material for `reference_analysis`, `design_intent`, `identity`, `sketch`, `sketch_critique`, `brief_comparison`, `artwork`, and `guidelines`. The app loads only the relevant stage. Public search and the first visual reading use separate inputs and exclude the design profile. Add client images directly to their project and use the project memory API for approved preferences. Use material and assets you have permission to send to your chosen model providers.

## Workflow and exports

- Briefs include icon, monogram, wordmark, and combination choices, exact lettering, font roles, font files, client notes, and reference images. You can paste or drop references.
- The project shows public research, ideation, grid sketches, review scores and reasons, saved revisions, and fresh-direction restarts. With web search disabled, research is recorded as manual and the supplied project references are still available for analysis.
- Review the resulting SVG and approve the exact revision. The ZIP contains editable SVG, printable HTML brand book and guidelines, rationale, sketch files, research, and basic placement checks. Open the included JSX in Adobe Illustrator to export AI and EPS and verify them there.
- Project memory can be listed or edited via the authenticated `/api/branding/memory` endpoint. Use `GET ?id=PROJECT_ID` to list entries, or `POST` with `id`, `key`, and `value`. Set `value` to JSON `null` to remove a preference. Requests use the same local session and CSRF token as the studio UI.

See [security and verification](SECURITY.md), [asset licensing](licenses/README.md), and the [MIT license](LICENSE).
