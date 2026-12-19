# ipymini.debug

The DAP debugger: `Debugger` (`dap.py`) processes Debug Adapter Protocol requests in front of `debugpy`, using `kernmini`'s Rust `DapClient` for byte-framed TCP transport and event delivery, and holding a direct reference to the shared `ZMQInteractiveShell` so control-channel requests such as `inspectVariables` work outside cell execution.

`cells.py` implements `ipykernel`-compatible Murmur2 cell filenames so debugger frontends can map notebook cells to temporary Python files (`KERNMINI_CELL_NAME` overrides the path).
