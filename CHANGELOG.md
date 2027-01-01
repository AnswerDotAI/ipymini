# Release notes

<!-- do not remove -->

## 0.1.44

### New Features

- Drop removed `user` argument when installing kernelspecs ([#72](https://github.com/AnswerDotAI/ipymini/pull/72)), thanks to [@jph00](https://github.com/jph00)


## 0.1.43

### Bug Fixes

- Send Python output through Kernmini's publish API ([#71](https://github.com/AnswerDotAI/ipymini/pull/71)), thanks to [@jph00](https://github.com/jph00)


## 0.1.42

### New Features

- Dispatch kernel operations from execute metadata ([#70](https://github.com/AnswerDotAI/ipymini/pull/70)), thanks to [@jph00](https://github.com/jph00)


## 0.1.41

### New Features

- Use Kernmini for interruptible awaits and Jety for signature help ([#69](https://github.com/AnswerDotAI/ipymini/pull/69)), thanks to [@jph00](https://github.com/jph00)


## 0.1.40

### Bug Fixes

- Preserve rich debugger values and recognize FullString reprs ([#68](https://github.com/AnswerDotAI/ipymini/pull/68)), thanks to [@jph00](https://github.com/jph00)


## 0.1.39

### New Features

- Share output contexts between execution and comm callbacks ([#67](https://github.com/AnswerDotAI/ipymini/pull/67)), thanks to [@jph00](https://github.com/jph00)


## 0.1.38

### Bug Fixes

- Disconnect the debugger without starting an idle adapter ([#66](https://github.com/AnswerDotAI/ipymini/pull/66)), thanks to [@jph00](https://github.com/jph00)


## 0.1.37

### New Features

- Keep completion and inspection responsive while a cell is running ([#65](https://github.com/AnswerDotAI/ipymini/pull/65)), thanks to [@jph00](https://github.com/jph00)


## 0.1.36

### Bug Fixes

- Remove duplicate modules from the debugger ([#64](https://github.com/AnswerDotAI/ipymini/pull/64)), thanks to [@jph00](https://github.com/jph00)


## 0.1.35

### Bug Fixes

- Fix debugger module paging and port selection ([#63](https://github.com/AnswerDotAI/ipymini/pull/63)), thanks to [@jph00](https://github.com/jph00)


## 0.1.34

### New Features

- Adopt ipycore native Shell/Session API and kernmini NativeKernel/CommandGroup ([#62](https://github.com/AnswerDotAI/ipymini/pull/62)), thanks to [@jph00](https://github.com/jph00)


## 0.1.33

### New Features

- Replace upstream IPython and Jedi with single-shell ipycore and jety ([#61](https://github.com/AnswerDotAI/ipymini/pull/61)), thanks to [@jph00](https://github.com/jph00)


## 0.1.32

### New Features

- Add guarded execute hook and MRO display type_metadata ([#60](https://github.com/AnswerDotAI/ipymini/pull/60)), thanks to [@jph00](https://github.com/jph00)


## 0.1.31

### New Features

- Display only top-level expressions under ast_node_interactivity='all' ([#59](https://github.com/AnswerDotAI/ipymini/pull/59)), thanks to [@jph00](https://github.com/jph00)


## 0.1.30

### New Features

- add `set_env` ([#58](https://github.com/AnswerDotAI/ipymini/issues/58))


## 0.1.29

### New Features

- Return Monaco-compatible signature help from inspect with full signature labels, Markdown documentation and activeParameter ([#57](https://github.com/AnswerDotAI/ipymini/issues/57))

### Bugs Squashed

- add dialoghelper DisplayObject patches ([#55](https://github.com/AnswerDotAI/ipymini/pull/55)), thanks to [@ncoop57](https://github.com/ncoop57)


## 0.1.28

### New Features

- Patch IPython display on import: preserve full metadata, content-bearing DisplayObject reprs, treat positional text display strings as literal ([#56](https://github.com/AnswerDotAI/ipymini/issues/56))


## 0.1.27

### New Features

- Use fastcore FullString for full output metadata so PrettyString stays compactable ([#54](https://github.com/AnswerDotAI/ipymini/issues/54))


## 0.1.26

### New Features

- Preserve obj.full as full metadata for expression results, display() and display updates via shared IPython formatter hook ([#53](https://github.com/AnswerDotAI/ipymini/issues/53))


## 0.1.25

### New Features

- Add schemas/call/eval kernel ops, completion ranks and signature help, filter debugger vars, use kernmini `user_code`, switch to setuptools ([#52](https://github.com/AnswerDotAI/ipymini/issues/52))


## 0.1.24

### New Features

- Use IPython StdinNotImplementedError instead of a local redefinition ([#51](https://github.com/AnswerDotAI/ipymini/issues/51))
- Move `execution_count` ownership to caller: execute() accepts `execution_count` to set IPython counter, drop it from snapshot and shell property ([#50](https://github.com/AnswerDotAI/ipymini/issues/50))


## 0.1.23

### New Features

- Change kernelspec default name to `py` and auto install a kernelspec ([#49](https://github.com/AnswerDotAI/ipymini/issues/49))


## 0.1.22

### New Features

- Publish `execute_result` per expression through iopub as results occur, flushing pending stream output first ([#48](https://github.com/AnswerDotAI/ipymini/issues/48))


## 0.1.21

### New Features

- Adopt persistent sidecar execution for reentrant work ([#47](https://github.com/AnswerDotAI/ipymini/pull/47)), thanks to [@jph00](https://github.com/jph00)
- Move debugpy DAP transport to kernmini Rust DapClient ([#46](https://github.com/AnswerDotAI/ipymini/issues/46))



## 0.1.19

### Bugs Squashed

- emit stderr for tracebacks shown during a cell that did not fail it (nested `run_cell`, %tb, showtraceback) ([#45](https://github.com/AnswerDotAI/ipymini/issues/45))


## 0.1.18

### New Features

- Defer debugpy imports in debug/dap.py to their call sites so the module no longer imports debugpy at load time ([#44](https://github.com/AnswerDotAI/ipymini/issues/44))


## 0.1.17

### New Features

- Extract protocol core to kernmini: ipymini keeps IPython layer, shell contract, DAP debugger; `IPYMINI_`* env flags renamed `KERNMINI_`* ([#43](https://github.com/AnswerDotAI/ipymini/issues/43))
- retry undeliverable stdin `input_requests`, add `IPYMINI_IOPUB_XPUB` toggle, and migrate tests to ConKernelClient ([#42](https://github.com/AnswerDotAI/ipymini/issues/42))
- iopub: use XPUB with `XPUB_VERBOSE` to send JEP 65 `iopub_welcome` to every new subscriber ([#41](https://github.com/AnswerDotAI/ipymini/issues/41))


## 0.1.15

### New Features

- Share subshell history, capture comm-callback output via `output_context`, and add `get_parent` for ipywidgets ([#39](https://github.com/AnswerDotAI/ipymini/issues/39))

### Bugs Squashed

- Fix subshell history namespace decoupling from parent shell ([#38](https://github.com/AnswerDotAI/ipymini/pull/38)), thanks to [@ncoop57](https://github.com/ncoop57)


## 0.1.14

### New Features

- Support `comm_manager`; replace per-subshell parent ContextVars and `comm_context` with shared module-level vars and `set_kernel` binding; stop echoing inbound comms on IOPub ([#37](https://github.com/AnswerDotAI/ipymini/issues/37))


## 0.1.13

### New Features

- Add SIGTERM handler ([#36](https://github.com/AnswerDotAI/ipymini/issues/36))


## 0.1.12

### New Features

- Shut down nested ipymini kernels when their launcher exits via `JPY_PARENT_PID` watcher ([#35](https://github.com/AnswerDotAI/ipymini/issues/35))


## 0.1.11

### New Features

- Add Concurrent execution helpers ([#34](https://github.com/AnswerDotAI/ipymini/issues/34))


## 0.1.10

### New Features

- Run router send and recv concurrently (kill ~40ms reply latency) ([#33](https://github.com/AnswerDotAI/ipymini/pull/33)), thanks to [@PiotrCzapla](https://github.com/PiotrCzapla)
- De-slop AsyncRouterThread.`run_async` ([#32](https://github.com/AnswerDotAI/ipymini/pull/32)), thanks to [@PiotrCzapla](https://github.com/PiotrCzapla)
- Propagate thread-local IO context through ThreadPoolExecutor.submit ([#27](https://github.com/AnswerDotAI/ipymini/issues/27))
- Add unlock() and subshell() opt-ins for concurrent in-cell execution ([#26](https://github.com/AnswerDotAI/ipymini/issues/26))


## 0.1.9

### New Features

- Add concurrent execution support via WorkTracker/ScopeGroup; isolate display hook per-context ([#25](https://github.com/AnswerDotAI/ipymini/issues/25))
- Interrupt handling: wake async scopes, add SIGUSR1 faulthandler dump, tighten subshell lifecycle ([#23](https://github.com/AnswerDotAI/ipymini/issues/23))


## 0.1.8

- Refactor using microio


## 0.1.7

### New Features

- Propagate contextvars to user-launched threads for correct output routing ([#22](https://github.com/AnswerDotAI/ipymini/issues/22))


## 0.1.6

### New Features

- Set kernel attr ([#21](https://github.com/AnswerDotAI/ipymini/issues/21))


## 0.1.5

### Bugs Squashed

- Fix debugger start state for gutter breakpoints ([#20](https://github.com/AnswerDotAI/ipymini/pull/20)), thanks to [@jph00](https://github.com/jph00)


## 0.1.4

### New Features

- Reduce LoC ([#18](https://github.com/AnswerDotAI/ipymini/pull/18)), thanks to [@jph00](https://github.com/jph00)
- Suppress planned shutdown warnings ([#17](https://github.com/AnswerDotAI/ipymini/pull/17)), thanks to [@jph00](https://github.com/jph00)
- async-zmq poller + review fixes ([#15](https://github.com/AnswerDotAI/ipymini/pull/15)), thanks to [@jph00](https://github.com/jph00)
- Delete PR branch after merge ([#14](https://github.com/AnswerDotAI/ipymini/pull/14)), thanks to [@jph00](https://github.com/jph00)
- Fix async eval + loop cleanup ([#12](https://github.com/AnswerDotAI/ipymini/pull/12)), thanks to [@jph00](https://github.com/jph00)
- Tighten exceptions and debug deps ([#11](https://github.com/AnswerDotAI/ipymini/pull/11)), thanks to [@jph00](https://github.com/jph00)
- Use iopub proxy everywhere ([#10](https://github.com/AnswerDotAI/ipymini/pull/10)), thanks to [@jph00](https://github.com/jph00)
- Rename pytests to tests and streamline iopub send ([#9](https://github.com/AnswerDotAI/ipymini/pull/9)), thanks to [@jph00](https://github.com/jph00)
- Refine timeout helpers and tests ([#5](https://github.com/AnswerDotAI/ipymini/pull/5)), thanks to [@jph00](https://github.com/jph00)
- Improve kernel interrupt handling and tests ([#4](https://github.com/AnswerDotAI/ipymini/pull/4)), thanks to [@jph00](https://github.com/jph00)
- Respect display_page pager config ([#3](https://github.com/AnswerDotAI/ipymini/pull/3)), thanks to [@jph00](https://github.com/jph00)
### Bugs Squashed

- fix `display_page` ([#19](https://github.com/AnswerDotAI/ipymini/issues/19))
- Harden router/iopub delivery and expand kernel tests ([#16](https://github.com/AnswerDotAI/ipymini/pull/16)), thanks to [@jph00](https://github.com/jph00)
- Fix interrupt handling and main-thread execution ([#2](https://github.com/AnswerDotAI/ipymini/pull/2)), thanks to [@jph00](https://github.com/jph00)
