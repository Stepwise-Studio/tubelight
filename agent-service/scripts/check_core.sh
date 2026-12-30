#!/usr/bin/env bash
# Priority 1 uses disposable databases and an isolated identity provider.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHON_DOTENV_DISABLED=1
unset TL_TEST_PG TL_TEST_BUDGET_DB TL_RECORD_SOCKET
python -m pytest -q tests/test_{secrets_contract,automations,memory,memory_evidence,ground,profile_consolidation,llm_budget,provider_policy,history,instabox,tasks_vault,storage_startup,degradation,portable_setup,attachment_transfer,storage_contract,identity,client_contract,message_retries,runs,push,approval_race}.py
python -m scripts.stage_contract
python -m scripts.restore_drill
cd ..
python deploy/portable/migration_check.py
python deploy/portable/keycloak_check.py
