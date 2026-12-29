# Service routes

Regenerate from the service directory with `python -m scripts.route_inventory`.
See [the contract](CONTRACT.md) for behavior and the running server's `/openapi.json` for HTTP schemas.

| Path | Methods |
| --- | --- |
| `/alarms` | GET, POST |
| `/alarms/{key}` | DELETE, PATCH |
| `/approvals/{approval_id}` | POST |
| `/apps/{toolkit}/choices/{field}` | GET |
| `/apps/{toolkit}/events` | GET |
| `/attachments/preview` | GET |
| `/automations` | GET, POST |
| `/automations/draft` | POST |
| `/automations/{rule_id}` | DELETE, GET, PATCH |
| `/automations/{rule_id}/run` | POST |
| `/browser` | GET |
| `/browser/live` | WebSocket |
| `/browser/passwords` | GET, POST |
| `/browser/passwords/captured` | GET |
| `/browser/passwords/{site}` | DELETE |
| `/browser/shot/{owner_id}/{key}` | GET |
| `/browser/sign-out` | POST |
| `/browser/stop` | POST |
| `/calls/start` | POST |
| `/calls/{call_id}/ask` | POST |
| `/calls/{call_id}/end` | POST |
| `/calls/{call_id}/message` | POST |
| `/composio/webhook` | POST |
| `/computers` | GET |
| `/computers/commands` | GET |
| `/computers/pair` | POST |
| `/computers/prefs` | PATCH |
| `/computers/requests/{rid}` | GET, POST |
| `/computers/{computer_id}` | DELETE, PATCH |
| `/computers/{computer_id}/apps/close` | POST |
| `/computers/{computer_id}/live` | GET |
| `/connections` | GET |
| `/connections/{toolkit}` | DELETE, POST |
| `/desktop` | GET |
| `/desktop/tubelight-desktop.deb` | GET |
| `/drive` | GET |
| `/drive/files` | GET |
| `/drive/files/{file_id}` | DELETE, PATCH |
| `/drive/files/{file_id}/open` | GET |
| `/drive/files/{file_id}/preview` | GET |
| `/drive/files/{file_id}/vault` | POST |
| `/drive/folders` | POST |
| `/drive/upload` | POST |
| `/event-rules/{rule_id}/test` | POST |
| `/events/{webhook_token}` | POST |
| `/faces/{seed}.png` | GET |
| `/followups` | GET |
| `/followups/{followup_id}` | DELETE, PATCH |
| `/followups/{followup_id}/now` | POST |
| `/garage/runs` | GET |
| `/health` | GET |
| `/images/model` | GET, PUT |
| `/memories` | DELETE, GET, PATCH, POST |
| `/memories/all` | GET |
| `/memory/agent` | POST |
| `/memory/graph` | GET |
| `/memory/overview` | GET |
| `/messages/{message_id}/react` | POST |
| `/messages/{message_id}/retry` | POST |
| `/models` | GET |
| `/notifications/prefs` | GET, PATCH |
| `/people` | GET |
| `/people/facts/{fid}/wrong` | POST |
| `/people/{eid}` | DELETE, GET |
| `/phone/notifications` | POST |
| `/phone/register` | POST |
| `/phone/result` | POST |
| `/phone/status` | POST |
| `/phone/step` | POST |
| `/preview` | POST |
| `/projects/{project_id}/computers` | GET, PUT |
| `/projects/{project_id}/repo` | GET, PUT |
| `/projects/{project_id}/repo/brief` | PATCH |
| `/projects/{project_id}/repo/reindex` | POST |
| `/reminders` | GET, POST |
| `/reminders/{key}` | DELETE, PATCH |
| `/runner/claim` | POST |
| `/runner/done` | POST |
| `/runner/hello` | POST |
| `/runner/link-confirm` | POST |
| `/runner/link-status` | POST |
| `/runner/poll` | POST |
| `/runner/result` | POST |
| `/runner/sync/{folder_id}` | POST |
| `/runner/unlink` | POST |
| `/runner/voice` | POST |
| `/runner/voice/task` | POST |
| `/runner/voice/transcript` | POST |
| `/runner/voice/work` | POST |
| `/runner/{name}` | GET |
| `/runs/{run_id}/cancel` | POST |
| `/teammates/enhance` | POST |
| `/teammates/{teammate_id}/knowledge` | GET, PUT |
| `/templates` | GET |
| `/threads/{thread_id}/followups` | GET |
| `/threads/{thread_id}/messages` | POST |
| `/todo-labels` | GET, POST |
| `/todo-labels/{key}` | DELETE, PATCH |
| `/todos` | GET, POST |
| `/todos/{todo_id}` | DELETE, PATCH |
| `/toolkits` | GET |
| `/usage` | GET |
| `/v1/attachments` | POST |
| `/v1/attachments/content/{ticket}` | GET |
| `/v1/attachments/link` | POST |
| `/v1/instance` | GET |
| `/v1/pairing` | POST |
| `/v1/pairing/redeem` | POST |
| `/v1/pairing/{pairing_id}` | DELETE |
| `/v1/profile` | GET, PATCH |
| `/v1/profile/webhook-token` | POST |
| `/v1/projects` | POST |
| `/v1/projects/{project_id}` | DELETE, PATCH |
| `/v1/projects/{project_id}/members` | POST |
| `/v1/projects/{project_id}/members/{teammate_id}` | DELETE |
| `/v1/push/{operation}` | POST |
| `/v1/session` | GET |
| `/v1/threads` | POST |
| `/v1/threads/{thread_id}` | DELETE, PATCH |
| `/v1/threads/{thread_id}/approvals` | GET |
| `/v1/threads/{thread_id}/messages` | GET, POST |
| `/v1/threads/{thread_id}/read` | PUT |
| `/v1/workspace` | GET |
| `/vault` | GET |
| `/vault/f/{owner_id}/{item_id}` | GET |
| `/vault/folders` | POST |
| `/vault/save` | POST |
| `/vault/sync` | POST |
| `/vault/sync/dirs` | GET |
| `/vault/sync/{folder_id}/now` | POST |
| `/vault/upload` | POST |
| `/vault/{item_id}` | DELETE, PATCH |
| `/vault/{item_id}/preview` | GET |
| `/vault/{item_id}/send` | POST |
| `/voice/dictate` | POST |
| `/voice/live` | POST |
| `/voice/transcript` | POST |
