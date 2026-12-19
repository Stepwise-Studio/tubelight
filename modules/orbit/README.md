# Orbit tasks v1

The [Python package](../../agent-service/tubelight_orbit) requires Python 3.10+ and SQLite. The CLI and the desktop API share the same task operations. No agent, model, network or hosted account is required.

From the repository root, install in an active virtual environment and try a separate database.

```sh
python -m pip install ./agent-service/tubelight_orbit
id=$(python -m tubelight_orbit demo.sqlite add "Pick up groceries")
python -m tubelight_orbit demo.sqlite done "$id"
python -m tubelight_orbit demo.sqlite list
python -m tubelight_orbit demo.sqlite reopen "$id"
```

Use one private database per profile. The caller owns the connection and transactions. Calling `Tasks(db).migrate()` creates the existing desktop tasks table if missing. It preserves existing rows. Keep the database when disabling Orbit. This package covers task state only. Calendar events, notification scheduling and alarms are separate concerns.

- `add(text)` returns a UUID string. Blank text or more than 500 characters raises ValueError.
- `list()` returns dictionaries with id, text and integer done. Open tasks appear first, newest first within each group.
- `set_done(id, done)` accepts a boolean. Invalid types raise TypeError and missing IDs raise KeyError.
- SQLite errors propagate to the caller. The CLI reports errors on stderr with a nonzero exit code.

Run `python -m pytest tests/test_orbit_contract.py tests/test_local_runtime.py` from agent-service.
