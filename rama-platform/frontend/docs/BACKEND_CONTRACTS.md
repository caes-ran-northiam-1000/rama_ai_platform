# Backend Integration Contracts

All API access is centralized in `src/lib/api/client.ts`. The current application routes adapter methods to the mock service. `VITE_API_BASE_URL` is a reserved configuration value, but setting it alone does not activate live HTTP calls. Replace the mock adapter methods with real HTTP calls as the backend is implemented.

## Conventions

- Base URL: `VITE_API_BASE_URL`
- Auth: send `Authorization: Bearer <token>` when available
- Content type: `application/json`
- IDs: opaque strings
- Timestamps: ISO 8601 UTC
- Errors: `{ "error": { "code": string, "message": string, "details": unknown } }`

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/chat/threads` | Create a conversation |
| GET | `/chat/threads` | List conversations |
| GET | `/chat/threads/:id` | Get conversation with messages |
| PATCH | `/chat/threads/:id` | Rename, pin, archive, or update conversation |
| DELETE | `/chat/threads/:id` | Delete conversation |
| POST | `/chat/threads/:id/messages` | Send user message |
| POST | `/chat/threads/:id/stream` | SSE stream for assistant response |
| POST | `/chat/threads/:id/regenerate` | Regenerate response / create branch |
| POST | `/chat/threads/:id/share` | Create share link |
| GET | `/sources?threadId=` | List sources for a thread |
| GET | `/sources/:id` | Source metadata and content |
| POST | `/sources/:id/ask` | Ask a question about one source |
| POST | `/sources/:id/annotations` | Add highlight or note |
| GET | `/projects` | List projects |
| POST | `/projects` | Create project |
| GET | `/projects/:id` | Project detail |
| GET | `/tasks?projectId=` | List tasks |
| POST | `/tasks` | Create task |
| PATCH | `/tasks/:id` | Update task |
| GET | `/artifacts?threadId=` | List artifacts |
| POST | `/artifacts` | Create artifact |
| GET | `/logs` | List logs |
| GET | `/logs/:id` | Log detail |
| GET | `/usage` | Usage and activity metrics |
| POST | `/exports` | Create export job |
| POST | `/uploads` | Upload file |
| GET | `/memory` | Get user memory/preferences |
| PATCH | `/memory` | Update memory/preferences |

## Streaming contract

`POST /chat/threads/:id/stream` should return `text/event-stream` with events:

```text
event: status
data: {"status":"searching_sources"}

event: citation
data: {"claimId":"c1","sourceId":"s1","quote":"..."}

event: token
data: {"text":"The "}

event: done
data: {"messageId":"m2","citations":[...]}
```

The frontend renders only appended tokens inside a layout-stable message container to prevent jitter.

## Adapter pattern

`src/lib/api/client.ts` exposes `api.chat`, `api.sources`, `api.projects`, `api.tasks`,
`api.artifacts`, `api.logs`, and `api.system`. Each adapter has a mock implementation in
`src/lib/api/mockServer.ts`. Replace adapter methods with `fetch` calls when your backend is ready.
