## What changed

## How I checked it

- [ ] `python3 -m unittest discover -t . -s tests_linux` passes
- [ ] The tests I added or changed use fakes, not the real desktop or a real agent
- [ ] If it can type, send, buy or delete, `guard.py` has a rule and a test
- [ ] If it touches the instant path or the screen engine, I ran `python3 script/bench_speed.py` before and after
- [ ] If the user sees it, I read `docs/DESIGN.md` and added a screenshot

Nothing private is in this change: no keys, tokens, home-folder paths or personal settings.
