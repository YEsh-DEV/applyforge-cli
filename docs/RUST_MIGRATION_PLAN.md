# ApplyForge Rust-Native Migration Plan

**Branch:** `feat/rust-native-migration`  
**Target:** Rust-native CLI (`applyforge`) + STDIO MCP (`applyforge-mcp`) paired with a constrained Node.js Playwright sidecar (`sidecar/playwright/`), eliminating Python from production execution paths while preserving full YAML, SQLite, LaTeX template, Agent Skill, and security parity.

---

## 1. Workspace Layout (12 Crates + Playwright Sidecar)

| Crate | Package Name | Responsibilities |
|---|---|---|
| `crates/domain` | `applyforge-domain` | Shared types, FactBank/Claim structs, Policy/State enums, Form taxonomy, VisualQA & Dogfooding schemas |
| `crates/profile` | `applyforge-profile` | Load/validate `profile.yaml`, `facts/*.yaml`, `answer-memory.yaml`, PII/secret guards, POSIX `0700`/`0600` perms |
| `crates/policy` | `applyforge-policy` | `evaluate_portal_policy`, `validate_transition`, SHA-256 `ApprovalSnapshot` & `FormReviewToken` |
| `crates/store` | `applyforge-store` | `rusqlite` SQLite WAL store preserving existing tables, migrations + automatic pre-migration backup |
| `crates/sources` | `applyforge-sources` | Greenhouse/Lever/Ashby board APIs, `?gh_jid=` custom domain fetch, ATS questions, HTTP liveness |
| `crates/intelligence` | `applyforge-intelligence` | Prompt-injection guard, dedup, fit score (`S = 0.30K+0.25P+0.20E+0.15R+0.10L`), scam classifier, research, form mapping |
| `crates/documents` | `applyforge-documents` | Grounded reverse-chrono resume + formal CL generator, `tera` `.tex.j2` renderer, `pdflatex`/`tectonic`/pure-Rust PDF, verifier + PNG QA |
| `crates/llm` | `applyforge-llm` | NVIDIA/Gemini/OpenAI/Anthropic client with P0 `SanitizedLlmPayload` (zero contact PII/sensitive answers) & consent flag |
| `crates/browser-client` | `applyforge-browser-client` | Typed JSON-lines STDIO client to `sidecar/playwright/` enforcing Rust-owned policy decisions |
| `crates/workflow` | `applyforge-workflow` | Single authoritative orchestrator for search, guided `apply <URL>`, verify, review, `--prefill-only`, failure logs |
| `crates/cli` | `applyforge-cli` | Rust `applyforge` binary (`search`, `apply`, `doctor`, `status`, `history`, `profile`, `application`, `dogfood-report`, etc.) |
| `crates/mcp` | `applyforge-mcp` | Rust STDIO JSON-RPC 2.0 MCP server exposing all 17 tools backed directly by `applyforge-workflow` |

---

## 2. Execution Phases

1. **Phase 1–3 (Core Foundation & Storage Continuity):** Build `domain`, `profile`, `policy`, `store`, verify loading existing `~/.autoapply/autoapply.db` & `profile/` without losing data or promoting unverified facts.
2. **Phase 4–5 (Privacy P0, Intelligence, Sources, Documents & Sidecar):** Build `sources`, `intelligence` (in parallel worker), `documents`, `llm` (with P0 contact stripping + explicit consent gate), and `sidecar/playwright/` + `browser-client`.
3. **Phase 6–8 (Workflow, CLI, MCP & `--prefill-only`):** Build `workflow`, `cli`, `mcp` with visible `--inspect-browser --prefill-only` (SHA-256 `FormReviewToken`, never clicks Submit).
4. **Phase 9 (Parity & Full Verification):** Run Python-vs-Rust golden parity suite, `cargo fmt --check`, `cargo clippy --workspace --all-targets -- -D warnings`, `cargo test --workspace`, `cargo build --release`, live runtime smokes, safety boundary assertions, and produce all final reports cleanly on `feat/rust-native-migration`.
