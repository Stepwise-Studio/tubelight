# Tubelight local preview

## Packaged preview

Extract the entire archive, open a terminal in the extracted Tubelight folder and run `./Tubelight` on Linux. Keep the adjacent `_internal` directory in place. The package includes Python. There is no installer, login or hosted service. Close the terminal with Ctrl+C when finished. The browser tab alone does not stop the process.

To build on your own machine, run `uv run agent-service/scripts/package_desktop.py OUTPUT_DIRECTORY`. It writes an archive for the current operating system plus its SHA-256 checksum. Only the Linux x86-64 build has been smoke-tested. The preview is unsigned.

## Source checkout

From a source checkout with [uv](https://docs.astral.sh/uv/) installed, run

```sh
uv run agent-service/desktop.py
```

The launcher installs the small Python dependency set on first use and opens the system browser. Keep the terminal running. Stop it with Ctrl+C. A new launch opens a new session. Keep the private launch URL on this computer. This preview requires neither a hosted account nor Docker.

Choose **Add teammate**, enter a name and role, and send a message. Use **New chat** to select several teammates. One teammate responds per message, rotating through the group unless you mention someone by name. Without a model the preview stores your messages and makes no inference requests.

For replies, start Ollama, click **Choose local model**, select an installed model and save. The choice persists across launches. Choose **Save messages only** to turn inference off. You can also set a loopback OpenAI-compatible endpoint and default model before launching. For example, on Linux or macOS with an already installed Ollama model, replace the model name below with one from `ollama list`.

```sh
TL_LOCAL_MODEL_URL=http://127.0.0.1:11434/v1 TL_LOCAL_MODEL=gemma4:12b uv run agent-service/desktop.py
```

The endpoint must be on loopback. An optional `TL_LOCAL_MODEL_KEY` stays in the process. The endpoint receives the selected role and up to 24 recent chat messages. Check how your model server handles requests before sharing personal data.

Storage defaults to `~/.tubelight/desktop.sqlite`. Set `TL_LOCAL_DB` to choose a different file. Stop the launcher before copying the database and any adjacent WAL and SHM files. This preview stores unencrypted data on the local filesystem. Use a private account and a protected data directory.

This is a single-user browser client. It has its own database and API. It does not sync with the hosted app or run its tools, schedules, memory or approval engine. Native desktop installers and Android standalone mode remain separate roadmap items.

## To-dos, Vault and recovery

Use **To-dos** to add, finish and reopen tasks. **Vault** stores individual files up to 16 MiB in a private directory beside the database named `<database>.files`. Keep both together on a filesystem supporting hard links. On first launch, schema v2 verifies and migrates legacy inline files. Click the filename to download it. Files with duplicate names remain separate. Teammates do not automatically receive access.

Export a consistent snapshot, including messages, tasks and Vault files. Restore into a new path and open that path to verify it before switching over.

```sh
uv run agent-service/desktop.py --backup my-backup.sqlite
TL_LOCAL_DB=restored.sqlite uv run agent-service/desktop.py --restore my-backup.sqlite
TL_LOCAL_DB=restored.sqlite uv run agent-service/desktop.py
```

The backup command exports a self-contained SQLite archive including files. Pause writes and retry if files change during export. Existing destinations are never overwritten. Store backups privately. Model weights and environment variables are separate.
