# IDM Bridge for Chrome and Edge

Load this directory as an unpacked Manifest V3 extension. The browser launches
`org.prism.idm` using Native Messaging. The host talks only to the desktop API
on `127.0.0.1:6801`. The extension has no pairing code, desktop secret or HTTP
fallback. The legacy desktop entry point does not start this API yet.

## Running the Phase 4 bridge

Install this checkout into the desktop Python environment to generate the
`prism-native-host` console launcher. Use its absolute path, including the
`.exe` suffix on Windows. During development, run the following from the repo
root in that environment. Keep the process open while using the extension.

```python
from pathlib import Path
from aiohttp import web
from core.manager import CoreManager
from ipc import PORT
from ipc.app import create_app

home = Path.home()
core = CoreManager(home / ".idm" / "prism.db")
web.run_app(create_app(core, home / "Downloads"), host="127.0.0.1", port=PORT,
            access_log=None, handler_cancellation=True)
```

The server creates a per-user secret at `~/.idm/ipc.token`. Both processes must
run as the same user. The native host only reads this file. Keep it private.

## Registering a host

1. In Chrome or Edge, enable developer mode on the extensions page, load this
   folder and copy the extension ID. Use only IDs of your installed builds.
2. Generate a native manifest with the Python helper below. Replace the example
   ID. Pass both IDs in the list if Chrome and Edge assigned different ones.
3. Register the manifest for your browser, then use **Settings → Check connection**.

```python
import json
import shutil
from pathlib import Path
from ipc.native_host import HOST_NAME, manifest

launcher = shutil.which("prism-native-host")
if not launcher:
    raise RuntimeError("Activate the environment containing prism-native-host")
ids = ["abcdefghijklmnopabcdefghijklmnop"]
target = Path.home() / ".idm" / (HOST_NAME + ".json")
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(manifest(Path(launcher).resolve(), ids), indent=2), encoding="utf-8")
```

On Windows, set the default string value of the appropriate registry key to
the absolute path of the generated JSON file.

- Chrome uses `HKCU\Software\Google\Chrome\NativeMessagingHosts\org.prism.idm`.
- Edge uses `HKCU\Software\Microsoft\Edge\NativeMessagingHosts\org.prism.idm`.

On Linux, copy `org.prism.idm.json` into the browser's user configuration
directory under `NativeMessagingHosts/`, for example
`~/.config/google-chrome/NativeMessagingHosts/` or
`~/.config/microsoft-edge/NativeMessagingHosts/`.

## Capture and privacy

- Use **Download with IDM** on a link or media item, or the inline **+ IDM**
  button. The popup lists jobs and offers commands appropriate to their state.
- Automatic capture pauses matching browser downloads and cancels them only
  after IDM returns a job ID. Failure resumes the browser download. A failed
  handoff is never queued for a second, unexpected download.
- **Download Page Links** submits up to 100 detected links and media URLs.
  Page scans and stream detection run in the isolated content script.
- Cookie forwarding is off by default. To opt in, enter exact origins under
  **General** and approve the browser permission. Only explicit, individual
  downloads with a matching page and target origin can receive cookies.
  Automatic capture, batch requests and HLS playlists omit them.
  Cross-origin referrers are reduced to the origin. HTTPS to HTTP omits them.
- A missing host or stopped desktop API is reported in the popup. Check the
  registered launcher, the allowed extension ID and the running desktop API.

## Native messages

Each request is a UTF-8 JSON object framed by a four-byte little-endian length.
The host accepts `health`, `list_downloads`, `add_download` and `command`.
For example, `{"action":"add_download","payload":{"url":"https://example.org/file.zip"}}`
queues a file. For commands include `id` and `command` in the payload, plus
`new_url` and optional `headers` when refreshing an expired URL.
Replies contain `ok` and either `data` or `error`.
