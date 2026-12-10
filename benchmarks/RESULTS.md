# EdgeStock benchmark results

- **Date:** 2026-12-10
- **Machine:** macOS-26.7.3-arm64-arm-64bit-Mach-O (arm64)
- **Python:** 3.14.8
- **Database:** postgresql
- **Method:** Django in-process test client (server-side time only, no network)
- **Caveat:** concurrency runs use threads in one Python process (GIL), so latency mixes lock waits and GIL waits; use a multi-process load test (e.g. gunicorn + Locust) for real capacity limits

| Benchmark | Setup | Result |
| --- | --- | --- |
| Delta vs full pull | 1,000 items, 1 changed | full 91.5 KB in 14 ms · delta 0.12 KB in 0.7 ms · 99.873% less data |
| Delta vs full pull | 10,000 items, 1 changed | full 944.0 KB in 42 ms · delta 0.12 KB in 1.3 ms · 99.987% less data |
| Delta vs full pull | 50,000 items, 1 changed | full 4,850.3 KB in 234 ms · delta 0.12 KB in 6.8 ms · 99.998% less data |
| Push throughput | 1,000 scans, batches of 100 | 242 scans/sec |
| Concurrency stress | 10 scanners, 1 item left | 1 applied · 9 conflicts · p50 70 ms · p95 76 ms · total 79 ms |
| Concurrency stress | 50 scanners, 1 item left | 1 applied · 49 conflicts · p50 206 ms · p95 236 ms · total 260 ms |
| Concurrency stress | 100 scanners, 1 item left | 1 applied · 99 conflicts · p50 414 ms · p95 487 ms · total 529 ms |
| Concurrency stress | 150 scanners, 1 item left | 1 applied · 45 conflicts · 104 errors: error (OperationalError) · p50 382 ms · p95 561 ms · total 855 ms |
