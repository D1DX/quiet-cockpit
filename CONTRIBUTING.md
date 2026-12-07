# Contributing

Issues and pull requests are welcome.

- Keep it standard library only and read-only: a cockpit never changes what it reads.
- A source that cannot be read carries its reason. Never fill in a default value.
- Anything project-specific goes in the settings file, never in code.
- Add or update a test in `tests/` for every change. Tests run on stub facts, never a live server. Run `python3 -m unittest discover -s tests`, and keep it green.
