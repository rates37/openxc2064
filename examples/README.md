# Examples

Each example is a directory containing a script and its pin file. Run from repo root.

| Example                        | What it shows                                                                                   | Run                                                   |
| ------------------------------ | ----------------------------------------------------------------------------------------------- | ----------------------------------------------------- |
| `counter/counter.py`           | 8-bit counter clocked by the on-chip oscillator, with its output bus pinned along the top IOBs. | `uv run python examples/counter/counter.py`           |
| `six_counters/six_counters.py` | Six 8-bit counters sharing one clock.                                                           | `uv run python examples/six_counters/six_counters.py` |

Each script writes a JSON configuration next to itself for use in the web simulator.
