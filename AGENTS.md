# quiet-cockpit

Read-only cockpit pages that stay silent when all is well. Two kinds: a project page (`src/projects/`) and a server monitor (`src/servers/`). Both are driven by one settings file per project (`examples/settings.json`; reference: `docs/settings.md`). Python 3.11+, standard library only. Tests run on stub facts: `python3 -m unittest discover -s tests`.
