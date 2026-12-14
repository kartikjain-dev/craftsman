# Security findings

## Command injection — admin/backup.py, create_backup
`path` from the request is interpolated into a `shell=True` command line.

## Unsafe deserialization — admin/prefs.py, load_session
`pickle.loads` on a client-controlled cookie allows arbitrary code execution.

## Predictable password-reset tokens — admin/tokens.py, reset_token
`random.choice` is not a CSPRNG; use the `secrets` module.
