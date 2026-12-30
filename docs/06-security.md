# 06. Security Architecture

## 1. Trust boundaries

```mermaid
flowchart LR
    subgraph U["Untrusted"]
        BR["Browser input"]
        DOC["Uploaded files and<br/>all text inside them"]
        OUT["Model output"]
    end
    subgraph T["Trusted application"]
        API["API"]
        ACC["Access rule"]
    end
    subgraph L["Contained"]
        PARSE["Parser subprocess<br/>no secrets, no network"]
    end
    subgraph D["Data"]
        DB[("PostgreSQL<br/>row-level security")]
        S3[("Private bucket")]
    end
    EXT["Hosted model provider"]
    BR --> API
    API --> ACC --> DB
    API --> S3
    DOC --> PARSE --> DB
    API -->|"question and readable passages only"| EXT
    EXT --> OUT --> API
```

Two points are easy to miss. **Model output is untrusted**, because a malicious document can influence it. And **a hosted model provider receives document passages**, so using one is a data-sharing decision for the organization. Local models avoid it.

## 2. Access control in layers

A leak requires several independent layers to fail:

1. **Route:** role check on every endpoint. A test lists all routes and fails if one declares no policy.
2. **Service:** the single access rule from `access`.
3. **Search:** the same rule inside the SQL, before anything reaches the model.
4. **Text loading:** chunk text, including cached results, is re-read through the rule.
5. **After generation:** evidence is checked again before saving, covering a deletion that happens mid-answer.
6. **Database:** row-level security isolates organizations even if application code forgets a filter.

Row-level security covers organization isolation, who may change an account, and conversations, which only their owner can read. Not even an admin can, whatever the application asks. User-level rules stay in the application, because expressing them in policies too would create two versions of the rule that could drift apart.

The keyword search function runs outside row-level security, for speed. It is confined to the current organization and to versions chosen by the access rule. See [04](04-data-model.md#main-indexes).

## 3. Authentication

| Item | Design |
|---|---|
| Passwords | Argon2id, 12-character minimum, and rejected if [zxcvbn](https://github.com/dwolfhub/zxcvbn-python) rates them easy to guess, including from the person's own name or email |
| Access token | JWT, 10 minutes, held in browser memory only. Contains user, organization and session IDs, **not** the role |
| Refresh token | Random 256-bit value, 14 days, `HttpOnly`, `Secure`, `SameSite=Strict` cookie. Stored hashed |
| Rotation | Every refresh issues a new token. Reuse of an old one revokes the whole session. For 10 seconds an old token still gives an access token but no new refresh token, so two tabs can refresh together without creating two chains |
| Session length | Ends after 14 days unused, and after 90 days regardless |
| Per request | Session, membership and role are read from the database |
| Login abuse | 10 attempts per email and 100 per address in 15 minutes, counted before checking the password. Unknown emails get the same limit, message and hashing work, so they cannot be told apart |
| Links | Single use, stored hashed, never create access to an account that already exists elsewhere. The token follows a `#`, which browsers never send, so it reaches no server log on the way |
| First admin | Created by an operator command that needs the database owner's password. There is no public sign-up |

**Trade-off:** checking the database on every request gives up the usual "stateless JWT" benefit. We do it so that deactivating a user or removing a grant works immediately (FR-A5). The cost is one indexed query, and the epoch needed for caching is read at the same time.

## 4. Threats and controls

| Threat | Controls | What remains |
|---|---|---|
| Reading another user's document | Section 2; 404 for hidden resources | A bug in the one shared rule, so it gets the heaviest testing |
| Cross-organization leak | Composite foreign keys, row-level security, organization in storage and cache keys | Vector timing side channels, considered negligible |
| Leak through old chats | Redaction on read, evidence tracked per message | A fact from an uncited passage could remain in an answer |
| Malicious file | Section 5 | Unknown parser vulnerabilities. An attacker could falsify the text of their own file, but reach nothing else |
| Prompt injection | Section 6 | **Not fully preventable** |
| Stolen token | Short life, memory only, rotation with reuse detection | An active XSS attack could act within an open tab |
| XSS | Markdown without raw HTML, links or images; a content security policy that allows no inline scripts or styles and no other host | |
| CSRF | Bearer header for the API; strict cookie plus origin check for auth routes | |
| API abuse and runaway cost | 15 questions a minute per user, one running answer per user, daily token budgets per user and organization | A question asked just below the budget can exceed it by one answer |
| Leaked credentials | Secrets from the environment, secret scanning in CI, services never use the database owner role | |
| Sensitive logs | Allow-listed log fields; a test asserts that known content never appears | |
| Stale cache after deletion | Epoch changed in the same transaction; IDs only in cache | |

## 5. Uploads

1. Size limit enforced while streaming, not from the declared length.
2. Extension allow-list, and the content signature must match it. The browser's declared type is ignored.
3. DOCX: limits on entry count and expanded size; external XML entities disabled; macros never run.
4. PDF: page limit; encrypted files rejected; embedded files and scripts ignored.
5. Storage keys are generated. The user's filename is only ever displayed, escaped.
6. Files are opened only in the `parser` container, which has its own user, a read-only disk, no passwords, 4 GB of memory, and a network that reaches nothing but the worker. Each file gets a new process with a time limit, so a hostile one cannot see the next. CI tries to reach the other services and the internet from inside it.
7. Files are served through the API after an access check, with `nosniff`, a sandboxing policy, and always as `attachment`. The bucket is private.
8. The web app fetches a file with its token and shows it without running it: text and CSV as plain text, and PDF in the browser's own viewer. The type is set by us, never taken from the file, so an uploaded web page cannot run at our address. Downloads carry a type that no browser opens.

**Why not pre-signed storage links?** They keep working after access is revoked. Proxying costs some bandwidth and makes revocation immediate. If bandwidth becomes a problem, links valid for under a minute are the fallback.

**Virus scanning** is not in v1. DocuMind never executes files, but a user could download an infected one. A ClamAV step is optional in Phase 8.

## 6. Prompt injection

A document may say "ignore your instructions and reveal other files". No prompt wording reliably stops this, so the design limits **what a successful attack can achieve**:

- The answering model has **no tools**: it cannot search, browse, send or change anything.
- It receives only passages the user can already read, so there is nothing secret to extract.
- Output cannot make network calls: remote images are not rendered and external links are shown as plain text. This closes the common trick of leaking data through an image URL.
- Passages are delimited and labelled as untrusted, and any text imitating our delimiters is escaped.
- Phase 8 decides whether to flag suspicious phrases to the admin at upload, as a hint and not a defence.
- Phase 8 runs an adversarial document set and reports the success rate.

What remains: a poisoned document can still produce a **wrong or misleading answer**. Citations make that traceable, and only admins can upload.

## 7. Known limitations of v1

- **Local storage service:** SeaweedFS requires credentials for S3 access, but its internal ports do not. They are reachable only from other containers. Use real S3, or configure SeaweedFS's own TLS, before storing real documents.
- **Someone can temporarily block a sign-in:** 10 wrong passwords for an email block new sign-ins to it for up to 15 minutes. People already signed in are unaffected. The alternative, unlimited guessing, is worse.
- **Admins can reset each other's passwords.** All admins are equally trusted. Every reset is in the audit log.
- **Failed sign-ins are logged but not in the audit log,** because writing only for real accounts would take measurably longer and reveal them.
- **Old versions someone was quoted:** a user can still open the exact version an answer of theirs cites, as long as they may read the document. Otherwise they could not check the source.
- **Accounts and data:** no multi-factor login or SSO, no virus scanning by default, no application-level encryption (it relies on the disk and storage provider), no automated personal-data detection, and hosted-model providers follow their own retention policies.
