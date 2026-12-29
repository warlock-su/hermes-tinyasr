# hermes-tinyasr

[Установка и настройка](GUIDE.md) · [MIT](LICENSE)

`hermes-tinyasr` is a speech-to-text bridge between [Hermes Agent](https://github.com/NousResearch/hermes-agent) and a self-hosted [TinyASR](https://github.com/dkaraush/tinyasr) server. It sends a recording to the server and returns the transcript to Hermes. Multiple agents can share one server without installing a model on each machine.

**This is the client, not the speech server.** You need an HTTP service implementing the contract below. The TinyASR library or model files alone do not provide this endpoint. The client needs no shell wrapper, extra Python packages or changes to Hermes.

## Check the server first

From the machine running Hermes, try a short recording. Replace `127.0.0.1` with the server's private IPv4 address if it runs on another host. Use a file you are comfortable sending to that server.

```sh
curl --noproxy '*' --fail --show-error \
  -F 'file=@voice.ogg' \
  http://127.0.0.1:8090/v1/audio/transcriptions
```

The service must accept a multipart `POST` to `/v1/audio/transcriptions` on port `8090` with a binary `file` field. It must choose the TinyASR model by default and return HTTP 200 with a JSON object containing a string `text`. An empty string means silence. A server that requires an API key, an explicit model name or a different URL needs an adapter.

If Hermes supplies `stt.language`, the bridge sends the lowercase primary code in the `language` field. The server decides which codes it accepts. Without a hint, the bridge omits the field and the server uses its default. If your server requires a hint, add `--form-string "language=$CODE"` to the request and run `hermes config set stt.language "$CODE"` with `CODE` set to a supported primary code.

## Install in the target Hermes profile

Tested with Hermes Agent 1.1.1 on Linux. Use a build with `hermes_sdk.providers.TranscriptionProvider` and `Plugin.speech`. Note your current STT settings before changing them. For a remote server, substitute the same IP you tested above.

```sh
hermes plugins install warlock-su/hermes-tinyasr --no-enable
hermes plugins enable hermes-tinyasr --no-allow-tool-override
hermes config set plugins.entries.hermes-tinyasr.settings.host 127.0.0.1
hermes config set stt.enabled true
hermes config set stt.provider tinyasr
```

Restart the gateway from a separate terminal and reconnect Desktop to that profile. Send a Telegram voice note or finish a Desktop recording. Recognition runs **after** recording, not as live captions. The plugin does not change text-to-speech.

- **Privacy:** HTTP is unencrypted and unauthenticated. Use only a trusted LAN or loopback. Restrict incoming connections on the server. The plugin accepts an explicit RFC 1918 IPv4 address or `127.0.0.1`, bypasses system proxies and does not follow redirects. It sends the original audio, not the local file name. Hermes and the server have their own retention policies.
- **Limits:** 25 MiB per file, 1 MiB per response. The server must decode the supplied format. Only HTTP 429 can trigger retries (up to 10). The client waits 1–5 seconds for numeric `Retry-After` values of 0–5, rounding zero up to one second. A missing header defaults to 3 seconds. A network error or invalid reply is not a transcript.

To switch back, restore your previous `stt.provider`, `stt.language` and `stt.enabled`, run `hermes plugins disable hermes-tinyasr`, then restart the gateway.

## Development

```sh
hermes plugins validate --require-sdk .
python3 -m unittest discover -s tests -v
```

To run the two optional integration tests, start a compatible server on `127.0.0.1:8090` and set `TINYASR_SAMPLE` to the path of a short speech recording before running the tests. Optionally set `TINYASR_LANGUAGE` to supply a hint and `TINYASR_EXPECTED` to check a phrase in the transcript. The tests send the recording and a generated silent WAV to the local server.

[MIT](LICENSE) covers this plugin. Hermes Agent, TinyASR and model weights are separate projects and are not bundled.
