# Vaani backend API

This is the reference for building the Tauri/React desktop app (Phase 6) -- or any other local client --
against Vaani's backend service (`python -m vaani serve`, implemented in `vaani/server/`). It documents
every HTTP endpoint and every WebSocket event with example requests and responses. If you only need to
start the service, see the ["Backend / server" section of README.md](../README.md#backend--server); this
file is the API contract itself.

Everything here runs on the machine that started it. There is no cloud component: the only network
traffic this service makes is to `localhost` (Ollama, if the LLM clean-up or voice commands are
enabled). See `docs/DECISIONS.md` for the judgment calls made while building `vaani/server/` (5A-5D).

## 1. Connecting

Start the service:

```powershell
python -m vaani serve
```

It prints the port it bound (`--port 8765` by default; a free port is picked automatically and
reported if that one is busy) and where it wrote the per-launch session file:

```
Vaani backend listening on http://127.0.0.1:8765
Health check (no auth): http://127.0.0.1:8765/health
Session token written to C:\Users\<you>\AppData\Roaming\Vaani\session.json
Press Ctrl+C to stop.
```

Read that file to get the token and the actual port -- do not hardcode the port or ask the user for
the token. `session.json` appears once the service's own startup is under way, an instant before it is
guaranteed to be accepting connections -- if your very first request gets a connection-refused error
right after you see the file appear, retry a few times with a short delay (a few times at 100ms apart is
plenty) rather than treating it as a real failure; this is the normal "a just-spawned server's listening
socket is not open yet" race, not a bug.

```json
{
  "token": "o8f0g2k1h7q9j3m5n6b8c0d2e4f6g8h0",
  "host": "127.0.0.1",
  "port": 8765
}
```

- The token is random per launch (`secrets.token_urlsafe`) and changes every time the service starts.
- The service only ever binds `127.0.0.1` -- it is never reachable from another machine.
- `session.json` is overwritten on every launch and deleted again on a clean shutdown (Ctrl+C/the
  process being asked to stop); if your UI is already running when the user restarts the backend, poll
  for a new file or just read it again on reconnect rather than caching it for the process lifetime.

Every request except `GET /health` needs the token:

```
Authorization: Bearer <token>
```

A missing or wrong token gets `401 {"error": "unauthorized", "detail": "..."}`.

### CORS

Only these origins are allowed by default (the Tauri webview and the Vite dev server):
`tauri://localhost`, `http://tauri.localhost`, `https://tauri.localhost`, `http://localhost:5173`.
A browser tab opened directly at `http://127.0.0.1:<port>/health` still works (CORS only restricts
cross-origin `fetch`/`XHR`/WebSocket calls, not a plain navigation), but calling the REST API from
arbitrary JavaScript on another origin will be blocked by the browser.

### Error shape

Every error response (auth failures, validation errors, not-found, and anything unexpected) is JSON:

```json
{"error": "bad_request", "detail": "human-readable reason"}
```

`error` is one of `bad_request`, `unauthorized`, `forbidden`, `not_found`, `method_not_allowed`,
`conflict`, `payload_too_large`, `validation_error`, `internal_error`. `internal_error`'s `detail` is
always the fixed string `"internal server error"` -- the real exception is logged server-side only and
never reaches the response body (this is deliberate: an earlier bug leaked a server temp-file path into
a `/transcribe-file` error message before it was fixed; see docs/OVERNIGHT_LOG.md's P5C entry).

## 2. `GET /health` -- no auth

Use this to check the service is up before you even have a token (e.g. right after spawning the
process, poll this until it responds).

```
GET /health
```

```json
{"ok": true, "version": "0.1.0"}
```

## 3. Engine status and control

The "engine" is the dictation engine: hotkey listener, microphone, Whisper, clean-up, typing into the
active app. It is a separate thing from the API server itself -- the server can be up with the engine
stopped (e.g. `python -m vaani serve --no-engine`, for UI development without touching the hotkey/mic).

### `GET /status`

```
GET /status
Authorization: Bearer <token>
```

```json
{
  "state": "idle",
  "model": "small",
  "llm_available": true,
  "llm_loading": false,
  "commands_available": true,
  "last_error": null,
  "mic": "default"
}
```

`llm_available` is true once AI clean-up has passed its start-up speed test. The engine reaches
`idle` as soon as Whisper is loaded; Ollama's warm-up and speed test then run in the background,
and `llm_loading` is true until they finish (dictation works meanwhile, with rule-based clean-up).

`state` is one of:

| state | meaning |
|---|---|
| `stopped` | engine not running (also what `--no-engine` always reports) |
| `starting` | `POST /engine/start` was called (or `/restart`, including one sent while it was still loading), the engine is loading Whisper |
| `idle` | running, hotkey not currently held |
| `dictating` | hotkey held, recording (dictation or a voice-edit command's instruction capture) |
| `processing` | hotkey released, transcribing/cleaning up/typing |
| `paused` | running but `POST /engine/pause` was called -- the hotkey is ignored until resumed |
| `error` | the engine stopped on its own (e.g. repeated microphone errors) -- see `last_error` |

Poll this (or subscribe to `/events`, section 6) to show live status in the UI; it is safe to call at
any time, including while `state` is `stopped`.

### `POST /engine/start` / `/stop` / `/restart` / `/pause` / `/resume`

Each takes no body and returns the new `GET /status` shape. All are idempotent (calling `start` while
already running, or `stop` while already stopped, is a no-op, not an error).

```
POST /engine/start
Authorization: Bearer <token>
```

```json
{"state": "starting", "model": "small", "llm_available": false, "commands_available": false, "last_error": null, "mic": "default"}
```

`start`/`stop`/`restart` return immediately -- they do not wait for the engine to actually finish
loading Whisper; poll `/status` (or watch `/events`'s `state` events) to see it reach `idle`.
`pause`/`resume` only ever affect the hotkey: if the hotkey is already held when you call `pause`, that
utterance is still allowed to finish (nothing is stranded mid-recording).

### `GET /devices`

Lists input microphones (`sounddevice.query_devices()`, filtered to input-capable devices).

```
GET /devices
Authorization: Bearer <token>
```

```json
{
  "devices": [
    {"index": 0, "name": "Microphone Array (Realtek)", "default": true},
    {"index": 3, "name": "USB Headset", "default": false}
  ]
}
```

## 4. Settings

`GET /settings` returns `settings.json`'s own contents (defaults filled in for anything not yet set) --
not the fully merged value the running engine might actually be using (which can also be influenced by
environment variables or `python -m vaani serve`'s own `--lang`/`--no-llm` flags for that one launch).
`PATCH /settings` only ever edits `settings.json` itself, so this is the view that always matches what
a `PATCH` can actually change.

### `GET /settings`

```
GET /settings
Authorization: Bearer <token>
```

```json
{
  "hotkey": "ctrl+win",
  "hotkey_mode": "hold",
  "command_hotkey": "right_alt",
  "mic_device": null,
  "beeps": true,
  "language": null,
  "llm_enabled": true,
  "llm_model": "llama3.2:3b",
  "llm_timeout_s": 1.5,
  "llm_fewshot": 2,
  "llm_min_words": 8,
  "whisper_model": "small",
  "commands_enabled": true,
  "tone_profile_overrides": {},
  "history_enabled": true
}
```

### `PATCH /settings`

Send only the fields you want to change. Unknown field names are rejected (400), as is any value that
fails validation (e.g. an unknown `hotkey_mode`) -- nothing is written in that case.

```
PATCH /settings
Authorization: Bearer <token>
Content-Type: application/json

{"whisper_model": "base", "llm_enabled": false}
```

```json
{
  "settings": { "...": "the full merged settings.json, same shape as GET /settings" },
  "needs_restart": true
}
```

`needs_restart` is `true` iff a field you changed is one that requires tearing down and rebuilding the
engine to take effect (`hotkey`, `hotkey_mode`, `command_hotkey`, `mic_device`, `whisper_model`) *and*
its value actually changed. Show the user a "restart to apply" prompt and call `POST /engine/restart`
when they confirm; every other field (language, LLM model/timeout/on-off, commands on/off, tone
overrides, history on/off) takes effect without a restart.

`tone_profile_overrides` is a map of executable name to one of `vaani.dictation.profiles.PROFILES`
(`"neutral"`, `"formal"`, `"casual"`, `"verbatim"`), e.g. `{"Code.exe": "formal", "slack.exe":
"casual"}`.

## 5. Dictionary

Custom words/names the dictation pipeline is biased toward and fuzzy-matches against (`vaani.dictation.
dictionary.Dictionary`). This works even while the engine is stopped.

### `GET /dictionary?language=`

`language` is optional (`en`/`hi`/`gu`); omit it to list every term.

```
GET /dictionary?language=hi
Authorization: Bearer <token>
```

```json
{"terms": ["Parikshitsinh", "Gohil", "Vaani"]}
```

### `POST /dictionary`

```
POST /dictionary
Authorization: Bearer <token>
Content-Type: application/json

{"term": "Parikshitsinh", "language": "en", "source": "manual"}
```

`language` and `source` are optional (`source` defaults to `"manual"`; the pipeline itself adds terms
with `source="learned"` once a word has been corrected `promote_after` times).

```json
{"added": "Parikshitsinh"}
```

### `DELETE /dictionary?term=...&language=...`

```
DELETE /dictionary?term=Parikshitsinh
Authorization: Bearer <token>
```

```json
{"removed": "Parikshitsinh"}
```

404 (`{"error": "not_found", ...}`) if no such term existed.

## 6. History

Every completed utterance (dictation, and a voice-edit command's own verbatim instruction capture) is
recorded here if `history_enabled` is true (`PATCH /settings` to turn it off). Retention: the most
recent 1000 entries only.

### `GET /history?limit=50&offset=0&query=`

Most-recent-first. `query` (optional) does a case-insensitive substring search over `final_text` only.

```
GET /history?limit=20&query=meeting
Authorization: Bearer <token>
```

```json
{
  "entries": [
    {
      "id": 42,
      "created_at": "2026-12-19T09:30:01.123456+00:00",
      "app": null,
      "language": "en",
      "raw_text": "um let's uh meeting at three",
      "final_text": "Meeting at three.",
      "path": "llm",
      "timings": {"vad_ms": 1.2, "stt_ms": 410.5, "llm_ms": 180.0}
    }
  ]
}
```

`path` is which clean-up stage produced `final_text`: `"llm"`, `"rules"` (rule-based fallback),
`"verbatim"` (no clean-up, e.g. a voice-edit command's own instruction capture), or `"none"`. `app` is
always `null` today -- the foreground application is not yet threaded through to history (a known gap,
see docs/DECISIONS.md's "P5B: FinalEvent's app-level history scope").

### `DELETE /history/{id}`

```
DELETE /history/42
Authorization: Bearer <token>
```

```json
{"deleted": 42}
```

404 if no entry with that id existed.

### `DELETE /history`

Clears everything.

```json
{"cleared": true}
```

## 7. `POST /transcribe-file` -- run the pipeline on a WAV file, no microphone needed

For testing the pipeline (and for a UI "import a recording" feature) without holding the hotkey. Builds
a fresh, one-shot session per call -- it works even while the engine itself is stopped, and always
reloads Whisper, so expect multi-second latency, not a quick round trip.

```
POST /transcribe-file
Authorization: Bearer <token>
Content-Type: multipart/form-data

file=@clip.wav
lang=hi          (optional query/form param, forces a language)
profile=formal   (optional, forces a tone profile instead of the app-default one)
```

Example with `httpx`:

```python
import httpx

with open("clip.wav", "rb") as f:
    response = httpx.post(
        "http://127.0.0.1:8765/transcribe-file",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("clip.wav", f, "audio/wav")},
    )
response.raise_for_status()
print(response.json())
```

16-bit PCM WAV only, 20 MB limit (`413 {"error": "payload_too_large", ...}` above that). A file that
is not a readable 16-bit PCM WAV gets a fixed `400` message (never a server file path, even though this
endpoint saves your upload to a temporary file internally).

```json
{
  "raw_text": "um let's uh meeting at three",
  "final_text": "Meeting at three.",
  "language": "en",
  "path": "llm",
  "timings_ms": {"vad_ms": 1.2, "stt_ms": 410.5, "llm_ms": 180.0},
  "segments": 1,
  "fallback_reason": null
}
```

## 8. `WS /events` -- live events

Every state change, partial/final transcript, mic level and command result the engine produces, pushed
out as JSON frames, one object per message, `{"type": "...", ...}`.

### Connecting and authenticating

Preferred: pass the token as a query parameter (works with every WebSocket client, including a plain
browser `WebSocket`):

```js
const ws = new WebSocket(`ws://127.0.0.1:${port}/events?token=${token}`);
ws.onmessage = (msg) => console.log(JSON.parse(msg.data));
```

If you cannot set a query parameter (some client libraries), connect with no token in the URL and send
it as your first text frame instead, within 5 seconds of connecting -- either the bare token string, or
JSON `{"token": "..."}`:

```python
import json
import websockets  # any RFC 6455 client works; this is illustrative, not a project dependency

async with websockets.connect(f"ws://127.0.0.1:{port}/events") as ws:
    await ws.send(json.dumps({"token": token}))
    async for message in ws:
        event = json.loads(message)
        print(event)
```

A wrong or missing token (query param mismatch, or no valid first message within 5 seconds) closes the
connection with WebSocket close code `1008` (policy violation) -- there is no HTTP-style 401 for a
WebSocket handshake, so treat any close before you have seen your first real event as an auth failure.

Once connected, you can send anything (a ping, or nothing at all) -- the server does not require or
reply to client frames, it only reads and discards them so a client's keep-alive ping never causes an
error.

### Event payloads

Every event has a `type` field. These are the ones you will see on `/events` (exact shapes, taken
directly from each event class's own `to_dict()`):

| `type` | fields | meaning |
|---|---|---|
| `state` | `state` | controller state: `idle`\|`dictating`\|`processing`\|`stopped` (a smaller vocabulary than `/status`'s `state` -- no `starting`/`paused`/`error` here) |
| `mic_level` | `level` | peak int16 frame RMS while capturing, throttled to at most 10/s |
| `vad` | `speaking` (bool) | speech/silence from the VAD, mid-utterance |
| `partial` | `segment_id`, `text` | a streamed, not-yet-final transcript for one segment |
| `final` | `result` (the same object `GET /history`'s entries and `/transcribe-file`'s response use: `raw_text`, `final_text`, `language`, `path`, `timings_ms`, `segments`, `fallback_reason`) | one utterance finished (dictation, or a voice-edit command's verbatim instruction capture) |
| `error` | `code`, `message` | something failed (mic, injection, etc.) -- does not necessarily stop the engine |
| `command_result` | `kind`, `ok` (bool), `reason` (string or null) | a voice-edit command's transform outcome (separate from the instruction's own `final` event) |

Example frames:

```json
{"type": "state", "state": "dictating"}
{"type": "mic_level", "level": 2140.5}
{"type": "partial", "segment_id": 3, "text": "meeting at"}
{"type": "final", "result": {"raw_text": "um meeting at three", "final_text": "Meeting at three.", "language": "en", "path": "llm", "timings_ms": {"stt_ms": 410.5}, "segments": 1, "fallback_reason": null}}
{"type": "command_result", "kind": "rewrite", "ok": true, "reason": null}
```

Multiple clients can subscribe at once (each gets its own bounded event queue; a slow/disconnected
subscriber drops its own oldest events rather than ever blocking the engine).

## 9. Quick end-to-end example (curl)

```bash
# 1. Start the service in one terminal:
python -m vaani serve

# 2. In another shell, read the token (PowerShell: Get-Content / ConvertFrom-Json):
TOKEN=$(python -c "import json; print(json.load(open('/path/to/session.json'))['token'])")
PORT=$(python -c "import json; print(json.load(open('/path/to/session.json'))['port'])")

curl http://127.0.0.1:$PORT/health
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:$PORT/status
curl -X POST -H "Authorization: Bearer $TOKEN" http://127.0.0.1:$PORT/engine/start
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:$PORT/devices
```

On Windows, `%APPDATA%\Vaani\session.json` is the file to read (PowerShell: `Get-Content
"$env:APPDATA\Vaani\session.json" | ConvertFrom-Json`).
