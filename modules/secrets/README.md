# Saved credentials v1

Install with `pip install ./agent-service/tubelight_secrets` on Python 3.10+
with cryptography 43 or newer. Run `bash modules/secrets/check.sh` with uv
to build and exercise the wheel outside the checkout. See [the independent
consumer](consumer.py) for a complete example.

A trusted caller supplies the owner, exact site, async Records adapter, key
provider and optional UTC clock. Reference is a lookup key, never authorization.
The adapter must isolate owners, restrict record access and atomically replace
one row. Only a trusted, authorized caller may resolve plaintext. Never pass
the result to models, traces or logs. The cipher factory receives True when
writing and False when reading. Never create a replacement key on a read.

Rotation overwrites the encrypted value under the same reference. Resolution
returns a username and password pair or None. Missing key files, authentication
failures and storage errors propagate. Blank references raise ValueError.
V1 preserves the hosted Fernet format and password namespace. Back up the
original key separately. The service stores last-use metadata separately to
avoid overwriting rotated secrets. Set TL_SAVED_LOGINS=0 to suppress new
captures and filling without deleting data. This is credential replacement,
not an encryption-key migration or an OS keychain.
