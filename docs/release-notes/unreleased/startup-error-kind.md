## Startup diagnostics now say what kind of error stopped the engine

When Tavotto on Windows cannot start because its engine stopped before the editor opened, the startup diagnostics you can send from the error page now include one more fact: the kind of error that stopped it (blocked by a Windows policy, a missing module, a component that failed to load, a permission problem, another error, or no error at all — which usually means something else ended the process). It is one word from a fixed list; the error message, file names and paths are still never included.
