# ipymini.term

Live IO sink, display formatter, and stream adapters for `ipymini`:

- `streams.py`: `MiniStream`, a line-buffered live stream adapter.
- `display.py`: `MiniDisplayFormatter` (`full` metadata and MRO-merged `type_metadata`) and `LiveSink`, bridging `ipycore`'s ContextVar `IOSink` stack to `kernmini`.
