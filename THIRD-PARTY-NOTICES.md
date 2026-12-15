# Third-party notices

SmartMOM, Copyright (C) 2026 蜂元科技（郑州）有限责任公司 (HoneyMeta Technology (Zhengzhou) Co., Ltd.), is licensed under AGPL-3.0-or-later (see [LICENSE](LICENSE)). It builds on the open-source projects listed
below. Each component is licensed under its own terms; the license texts are included in the respective packages
(Python wheels, npm packages) and, for the Docker image, in the installed packages. This list covers direct
dependencies and the components bundled into the web UI; transitive dependencies are listed in the package metadata
(`pip show`, `web/package-lock.json`). `python tests/license_check.py` lists the installed Python packages with their
transitive dependencies and licenses, and fails on GPL, AGPL, unlisted LGPL and unknown licenses.

## Acknowledgement: ktg-mes

The way SmartMOM divides its features into modules, and the data structures of those modules, were designed with
reference to the module division of the open-source MES **ktg-mes** (https://gitee.com/kutangguo/ktg-mes).
SmartMOM's source code and user interface are written independently; no ktg-mes source code is included. We thank the ktg-mes authors. ktg-mes is distributed under the
MIT License:

```
The MIT License (MIT)

Copyright (c) 2018 ktg

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

## Python runtime dependencies

From `requirements.txt` and `replayer/requirements.txt`.

| Package | Used for | License |
|---|---|---|
| FastAPI | web framework | MIT |
| Starlette (via FastAPI) | ASGI toolkit, static files | BSD-3-Clause |
| Pydantic (via FastAPI) | request validation | MIT |
| Uvicorn (`uvicorn[standard]`) | ASGI server | BSD-3-Clause |
| SQLAlchemy | database access (SQLite, PostgreSQL) | MIT |
| psycopg 3 (`psycopg[binary]`) | PostgreSQL driver | LGPL-3.0-only; the binary wheel bundles libpq (PostgreSQL License) |
| NumPy | numerics | BSD-3-Clause |
| SciPy | statistics, linear programming (charge optimization, SPC, MSA) | BSD-3-Clause |
| amqtt | MQTT client and the replayer's embedded broker | MIT |
| asyncua (opcua-asyncio) | OPC UA client and the replayer's OPC UA server | LGPL-3.0-or-later |
| pymodbus | Modbus TCP client and the replayer's Modbus server | BSD-3-Clause |
| openpyxl | Excel import/export, point tables | MIT |
| python-docx | Word export | MIT |
| Pillow | image handling, images in label PDFs | MIT-CMU (HPND) |
| pypdfium2 | text layer of PDF attachments (AI assistant) | Apache-2.0 OR BSD-3-Clause; the wheel bundles PDFium (BSD-3-Clause, with third-party components under permissive licenses) |
| pdfplumber | table detection in PDF attachments | MIT |
| pdfminer.six (via pdfplumber) | PDF parsing for table detection | MIT |
| charset-normalizer, cryptography (via pdfminer.six) | text encoding detection; encrypted PDFs | MIT; Apache-2.0 OR BSD-3-Clause (the wheel bundles OpenSSL, Apache-2.0) |
| opencc-python-reimplemented (OpenCC dictionaries) | Traditional Chinese (zh-TW) UI text, converted from Simplified | Apache-2.0 |

psycopg and asyncua are used unmodified as separately installed libraries, as the LGPL permits. If you distribute
SmartMOM, including under a commercial license, keep them replaceable (as installed packages) and include their
license texts.

Label PDFs are written by SmartMOM itself (`smartmom/labelrender.py`) and use only the standard PDF fonts, which are
not embedded; no PDF library is involved.

The PDFium library in the pypdfium2 wheel contains further open-source components under permissive licenses; their
license texts are in the wheel (`pypdfium2-*.dist-info/licenses/BUILD_LICENSES/`). Two of them ask for an
acknowledgement in the documentation: portions of this software are copyright © The FreeType Project
(www.freetype.org), all rights reserved; this software is based in part on the work of the Independent JPEG Group.

## Web UI dependencies

From `web/package.json`; bundled into `web/dist` by the build.

| Package | Used for | License |
|---|---|---|
| Vue | UI framework | MIT |
| Vue Router | routing | MIT |
| Vue I18n | translations | MIT |
| Element Plus, @element-plus/icons-vue | UI components, icons | MIT |
| Day.js | date picker / relative time locales (vi, zh-TW, zh-CN) | MIT |
| Apache ECharts | charts | Apache-2.0 |
| three.js | 3D plant view | MIT |
| Vue Flow (`@vue-flow/core`, `background`, `controls`, `minimap`) | agent flow editor | MIT |
| ZXing (`web/public/vendor/`) | barcode and QR code scanning in the browser | Apache-2.0 |
| hls.js 1.5.20 (`web/public/vendor/`) | HLS camera streams in the IoT video channels (loaded on demand) | Apache-2.0 |
| mpegts.js 1.8.0 (`web/public/vendor/`) | HTTP-FLV camera streams in the IoT video channels (loaded on demand) | Apache-2.0 |

Build tools (not part of the shipped UI): Vite (MIT), @vitejs/plugin-vue (MIT), TypeScript (Apache-2.0).

Served by the Python package: Swagger UI 5.17.14 (`swagger-ui-dist`, `smartmom/static/swagger-ui-dist-5.17.14/`, Apache-2.0, with its
LICENSE and NOTICE) for the API documentation page `/api/docs`.

All of these are shipped with SmartMOM and loaded from the SmartMOM server itself: the system loads no scripts, styles or
fonts from a public CDN at run time (`python tests/offline_assets_check.py`). The vendored files keep their licence texts
next to them (`*-LICENSE.txt`, `LICENSE`, `NOTICE`).

## Docker images

| Image | Used for | License |
|---|---|---|
| `python:3.12-slim-trixie` | runtime base of the SmartMOM image (Debian packages under their own licenses; Python under the PSF License) | various |
| `node:22-bookworm-slim` | build stage for the web UI only, not part of the final image | various |
| `postgres:17` | database service in `docker-compose.yml` | PostgreSQL License |

Debian packages added to the runtime image: `postgresql-client` (PostgreSQL License), `tzdata` (public domain),
`tini` (MIT).

## Demo data and recordings

The demo plant "Northfield Castings", its products, customers, suppliers and people, and the replayer recording
`replayer/recordings/foundry-housing.jsonl.gz` are fictional. The recording was produced from a plant simulator.
They are part of SmartMOM and licensed under AGPL-3.0-or-later.
