# Design notes

## Fail-closed link handling

A share preview can return HTML, JSON, a playlist, or a login-only host. Those responses are not files. The CLI therefore requires all of the following before downloading:

- HTTPS URL
- Host matching `dl-c-*.drive.quark.cn`
- Anonymous Range probe returning HTTP 206
- `Content-Range` total equal to the size reported by share detail
- Non-HTML, non-JSON content type

## Resume model

The output file is split into segment files under `<output>.parts/`. A segment whose size already matches its expected byte range is skipped on rerun. Segments are concatenated only after every part has the expected size.

## Privacy model

The CLI does not ask for Quark credentials and does not send cookies. A share passcode is used only for the current process and is not written to disk by the tool.
