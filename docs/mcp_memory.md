# Measuring memory in a long-running MCP server

Loading a portfolio allocates temporary objects for XML parsing, SQLite and DataFrames. After a successful load, the MCP server runs Python's [cyclic garbage collector](https://docs.python.org/3/library/gc.html#gc.collect). On Linux it also calls [`malloc_trim(0)`](https://man7.org/linux/man-pages/man3/malloc_trim.3.html) if the process exports that function. The allocator can then return unused pages to the OS. The amount it releases depends on the allocator and the layout of live objects.

A changed XML checksum triggers another load on the next request. The server replaces the portfolio and drops both cached indexes before cleanup. Requests that reuse the same portfolio skip this step. Price and transaction queries build indexes on demand and keep them available for later requests.

Allow space for the peak during parsing and reload, when the old portfolio can still be live. Collection and trimming take time and may increase the latency of the request that triggers a reload. The process can grow again when it builds indexes or serializes large responses.

## Reproduce the measurement

Run the following command on Linux from an installed checkout with the patched `ppxml2db` submodule.

```sh
uv run python scripts/measure_mcp_memory.py
```

The script copies the bundled `kommer.ids.xml` example into a temporary directory and adds 24 synthetic securities with 4,096 prices each. Use `--extra-securities 0` for the original example. The example, its cache and the checksum change are confined to the temporary directory.

Each run starts a fresh process, loads the portfolio, requests all securities transactions and retrieves all historical prices in batches of eight securities. A trailing newline changes the XML checksum. A benchmark query triggers the reload, then the script repeats the bulk requests and checks both row counts. The calls use the MCP SDK in-process. Transport and client memory are outside the measurement.

The columns show resident memory (RSS), the process high-water mark to date, swap usage in MiB and elapsed seconds for the phase. The first row is a starting point after Python imports and fixture generation. Compare equivalent phases across fresh processes. Use the same input, CPU and allocator settings, Python version and dependencies. Report the median of multiple runs and note any swap activity.

For a comparison against a separate baseline checkout with the same dependencies, set `BASE` to its absolute path. Both checkouts need the patched submodule. Run the same script and interpreter for both revisions from the updated checkout.

```sh
PYTHONPATH="$BASE" .venv/bin/python scripts/measure_mcp_memory.py
PYTHONPATH="$PWD" .venv/bin/python scripts/measure_mcp_memory.py
```

## Optional container settings

These environment variables apply to the whole process. Set them in the MCP service before startup if appropriate for a small host.

```yaml
environment:
  MALLOC_ARENA_MAX: "2"
  OPENBLAS_NUM_THREADS: "1"
  NUMEXPR_MAX_THREADS: "1"
```

- [glibc allocator arenas](https://sourceware.org/glibc/manual/latest/html_node/Memory-Allocation-Tunables.html) can retain free pages. Limiting their number can increase contention.
- [OpenBLAS](https://www.openmathlib.org/OpenBLAS/docs/runtime_variables/) uses this thread limit for non-OpenMP builds.
- [NumExpr](https://numexpr.readthedocs.io/en/latest/user_guide.html#threadpool-configuration) uses its limit when the module is loaded.

Limiting parallelism can slow down numerical workloads. The server leaves these variables under the operator's control. Test the settings separately from the cleanup change.
