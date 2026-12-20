# ipymini.term

Live IO sink, display metadata hook, and stream adapters for `ipymini`:

- `streams.py`: `LineBuffer` and `MiniStream`, line-buffered live stream adapters sharing ordering across stdout and stderr.
- `display.py`: `full_metadata` (registered via `shell.register_metadata`) and `LiveSink`, bridging `ipycore`'s ContextVar `IOSink` stack to `kernmini`.
