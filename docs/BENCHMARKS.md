# Benchmarks

How long Doji itself takes, offline. No model, no network, no real desktop and no real input: the requests go through
the same gate, guard, action log and tiers as a real one, against the fake desktop and the fake Codex of the tests.
The model's own time is added to these numbers, and so is the speech-to-text time.

```sh
python3 script/bench_speed.py              # a table
python3 script/bench_speed.py --markdown   # this page
```

30 runs each after 3 that are not counted, on x86_64, AMD Ryzen 5 3500X 6-Core Processor, Python 3.14.10. Rerunning measures the code you have:
numbers from another computer differ.

## Instant: no model

From the request reaching the agent service to its answer, with the actions themselves answering at once. Not in
these numbers: the real calls to Hyprland (one `hyprctl` call takes about 10 ms on this computer), the real mouse or
key event, and the time to turn speech into words.

| Request | p50 | p95 |
|---|---:|---:|
| scroll down | 0.33 ms | 0.34 ms |
| scroll up a bit | 0.35 ms | 0.43 ms |
| press ctrl+t | 0.34 ms | 0.35 ms |
| open firefox | 0.33 ms | 0.34 ms |
| switch to workspace 2 | 0.36 ms | 0.51 ms |
| volume up | 0.25 ms | 0.26 ms |
| pause the music | 0.28 ms | 0.29 ms |
| type hello | 0.34 ms | 0.35 ms |
| take a screenshot | 0.30 ms | 0.41 ms |
| buksan ang firefox | 0.40 ms | 0.44 ms |

## Choosing the tier

How long it takes to say whether a request is instant, an answer, a quick task or a task.

| Request | p50 | p95 |
|---|---:|---:|
| scroll down (instant) | 0.10 ms | 0.11 ms |
| who invented linux? (answer) | 0.34 ms | 0.35 ms |
| click the blue button (quick) | 0.35 ms | 0.42 ms |
| accept only the needed cookies, then open Pricing (task) | 0.38 ms | 0.39 ms |

## Work on the screen: Doji's part

A model that answers at once, so this is only what Doji adds to the wait: the engine, one click through the gate and
the guard, the wait after the click and the answer. A real model's time to first token comes on top.

| Request | p50 | p95 |
|---|---:|---:|
| click the blue button, with the 250 ms wait for the screen to react | 252.18 ms | 252.80 ms |
| click the blue button, without that wait | 1.57 ms | 1.64 ms |

The wait is on purpose: after a click the engine gives the screen time to react before it takes the next picture
(`SETTLE` in `doji_linux/agent/screen_hands.py`). It is most of Doji's part of every step on the screen.

