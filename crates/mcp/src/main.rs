#![forbid(unsafe_code)]

use anyhow::Result;
use applyforge_documents::render_latex_package;
use applyforge_domain::{CanonicalFormField, TailoredBullet};
use applyforge_intelligence::{build_form_plan, wrap_untrusted_content};
use applyforge_llm::{RemoteLlmConsent, SanitizedLlmPayload, generate_with_sanitized_fallback};
use applyforge_policy::{PolicySignals, evaluate_portal_policy};
use applyforge_profile::{
    load_answer_memory, load_fact_bank, load_profile, resolve_data_dir, resolve_user_paths,
};
use applyforge_sources::{
    SearchFilter, check_job_liveness, fetch_job_from_url, search_public_ats_boards,
};
use applyforge_store::SqliteStore;
use applyforge_workflow::{
    analyze_posting, get_profile_summary_safe, prepare_application_package,
    research_employer_and_save, review_and_approve_application, score_application,
    verify_and_record_application,
};
use serde_json::{Value, json};
use std::io::{self, BufRead, Write};

fn open_store() -> Result<SqliteStore> {
    let db_path = resolve_data_dir(None).join("autoapply.db");
    Ok(SqliteStore::open(db_path)?)
}

fn tool_schema(properties: Value, required: &[&str]) -> Value {
    json!({
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": true
    })
}

fn tool_definitions() -> Value {
    let specs: Vec<(&str, &str, Value)> = vec![
        (
            "job_get_context",
            "Get verified non-secret candidate profile & FactBank summary",
            tool_schema(json!({}), &[]),
        ),
        (
            "job_check_policy",
            "Evaluate portal policy and safety boundaries",
            tool_schema(
                json!({
                    "url": { "type": "string" },
                    "platform": { "type": "string" },
                    "site_terms_verified": { "type": "boolean" }
                }),
                &["url"],
            ),
        ),
        (
            "job_search_public_ats",
            "Search public Greenhouse/Lever/Ashby boards",
            tool_schema(
                json!({
                    "boards": { "type": "array", "items": { "type": "string" } },
                    "limit": { "type": "integer" }
                }),
                &["boards"],
            ),
        ),
        (
            "job_fetch_url",
            "Fetch public posting and isolate external text",
            tool_schema(json!({ "url": { "type": "string" } }), &["url"]),
        ),
        (
            "job_check_liveness",
            "Check job posting HTTP liveness",
            tool_schema(json!({ "url": { "type": "string" } }), &["url"]),
        ),
        (
            "job_render_latex_package",
            "Render Markdown resume & cover letter to .tex and PDF",
            tool_schema(
                json!({
                    "company": { "type": "string" },
                    "title": { "type": "string" },
                    "resume_markdown": { "type": "string" },
                    "cover_letter_text": { "type": "string" },
                    "template": { "type": "string" },
                    "job_id": { "type": "integer" }
                }),
                &["company", "title", "resume_markdown"],
            ),
        ),
        (
            "job_tailor_with_api",
            "Generate tailored draft via remote LLM (requires consent, PII-stripped)",
            tool_schema(
                json!({
                    "job_title": { "type": "string" },
                    "company": { "type": "string" },
                    "jd_text": { "type": "string" }
                }),
                &["job_title", "company", "jd_text"],
            ),
        ),
        (
            "job_answer_question",
            "Answer screening question using approved profile/answer-memory",
            tool_schema(json!({ "question": { "type": "string" } }), &["question"]),
        ),
        (
            "job_track_application",
            "Track manual application history without spoofing workflow states",
            tool_schema(
                json!({
                    "external_id": { "type": "string" },
                    "platform": { "type": "string" },
                    "job_title": { "type": "string" },
                    "company": { "type": "string" },
                    "location": { "type": "string" },
                    "apply_url": { "type": "string" },
                    "match_score": { "type": "integer" },
                    "status": { "type": "string" }
                }),
                &["job_title", "company", "apply_url"],
            ),
        ),
        (
            "job_list_applications",
            "List tracked applications from SQLite",
            tool_schema(json!({ "limit": { "type": "integer" } }), &[]),
        ),
        (
            "job_analyze",
            "Analyze URL/JD and transition NEW -> ANALYZED",
            tool_schema(
                json!({
                    "url": { "type": "string" },
                    "title": { "type": "string" },
                    "company": { "type": "string" },
                    "description": { "type": "string" },
                    "location": { "type": "string" },
                    "platform": { "type": "string" },
                    "requisition_id": { "type": "string" },
                    "check_liveness": { "type": "boolean" }
                }),
                &["url"],
            ),
        ),
        (
            "job_score",
            "Evaluate deterministic Fit Gate",
            tool_schema(
                json!({
                    "application_id": { "type": "integer" },
                    "description": { "type": "string" }
                }),
                &["application_id"],
            ),
        ),
        (
            "job_research",
            "Run source-tiered employer research",
            tool_schema(
                json!({
                    "company": { "type": "string" },
                    "official_domain": { "type": "string" },
                    "target_role": { "type": "string" },
                    "fetch_live": { "type": "boolean" }
                }),
                &["company"],
            ),
        ),
        (
            "job_prepare",
            "Prepare verified document package",
            tool_schema(
                json!({
                    "application_id": { "type": "integer" },
                    "resume_markdown": { "type": "string" },
                    "cover_letter_text": { "type": "string" },
                    "template": { "type": "string" }
                }),
                &["application_id", "resume_markdown"],
            ),
        ),
        (
            "job_verify",
            "Verify documents & PDF readability",
            tool_schema(
                json!({
                    "application_id": { "type": "integer" },
                    "resume_markdown": { "type": "string" },
                    "cover_letter_text": { "type": "string" }
                }),
                &["application_id", "resume_markdown"],
            ),
        ),
        (
            "job_form",
            "Classify form fields and prepare non-sensitive drafts",
            tool_schema(
                json!({
                    "application_id": { "type": "integer" },
                    "raw_fields": { "type": "array" }
                }),
                &["application_id", "raw_fields"],
            ),
        ),
        (
            "job_review",
            "Review package & record optional SHA-256 human approval",
            tool_schema(
                json!({
                    "application_id": { "type": "integer" },
                    "proposed_answers": { "type": "object" },
                    "approve": { "type": "boolean" }
                }),
                &["application_id"],
            ),
        ),
    ];
    let tools: Vec<Value> = specs
        .into_iter()
        .map(|(n, desc, schema)| {
            json!({
                "name": n,
                "description": desc,
                "inputSchema": schema
            })
        })
        .collect();
    json!({ "tools": tools })
}

fn dispatch_tool(name: &str, args: &Value) -> Result<Value> {
    let store = open_store()?;
    let eff_data = resolve_data_dir(None);
    let (prof_p, facts_d, mem_p) = resolve_user_paths(None);

    match name {
        "job_get_context" => Ok(serde_json::to_value(get_profile_summary_safe(None)?)?),
        "job_check_policy" => {
            let url = args.get("url").and_then(Value::as_str).unwrap_or("");
            let plat = args.get("platform").and_then(Value::as_str);
            let verified = args
                .get("site_terms_verified")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            Ok(serde_json::to_value(evaluate_portal_policy(
                url,
                plat,
                PolicySignals {
                    site_terms_verified: verified,
                    ..Default::default()
                },
            ))?)
        }
        "job_search_public_ats" => {
            let boards: Vec<String> = args
                .get("boards")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(|v| v.as_str().map(str::to_owned))
                .collect();
            let limit = args.get("limit").and_then(Value::as_u64).unwrap_or(20) as usize;
            let jobs = search_public_ats_boards(
                &boards,
                &SearchFilter {
                    limit,
                    ..Default::default()
                },
            );
            Ok(serde_json::to_value(jobs)?)
        }
        "job_fetch_url" => {
            let url = args.get("url").and_then(Value::as_str).unwrap_or("");
            match fetch_job_from_url(url) {
                Ok(raw) => {
                    let iso = wrap_untrusted_content(url, &raw.description);
                    Ok(json!({
                        "blocked": false,
                        "title": raw.title,
                        "company": raw.company,
                        "location": raw.location,
                        "platform": raw.platform,
                        "external_id": raw.external_id,
                        "apply_url": raw.apply_url,
                        "injection_detected": iso.injection_detected,
                        "description": iso.wrapped_text
                    }))
                }
                Err(e) => Ok(json!({ "blocked": true, "url": url, "reason": e.to_string() })),
            }
        }
        "job_check_liveness" => {
            let url = args.get("url").and_then(Value::as_str).unwrap_or("");
            Ok(serde_json::to_value(check_job_liveness(url))?)
        }
        "job_render_latex_package" => {
            let prof = load_profile(&prof_p)?;
            let paths = render_latex_package(
                args.get("company")
                    .and_then(Value::as_str)
                    .unwrap_or("Company"),
                args.get("title").and_then(Value::as_str).unwrap_or("Role"),
                args.get("resume_markdown")
                    .and_then(Value::as_str)
                    .unwrap_or(""),
                args.get("cover_letter_text")
                    .and_then(Value::as_str)
                    .unwrap_or(""),
                args.get("template")
                    .and_then(Value::as_str)
                    .unwrap_or("classic"),
                args.get("job_id").and_then(Value::as_i64),
                prof.as_ref(),
                &eff_data,
            )?;
            Ok(json!({
                "resume_pdf_path": paths.resume_pdf_path,
                "resume_compiler": paths.resume_compiler,
                "resume_sha256": paths.resume_sha256
            }))
        }
        "job_tailor_with_api" => {
            let fb = load_fact_bank(&facts_d)?;
            let payload = SanitizedLlmPayload::from_grounded(
                args.get("job_title")
                    .and_then(Value::as_str)
                    .unwrap_or("Role"),
                args.get("company")
                    .and_then(Value::as_str)
                    .unwrap_or("Company"),
                args.get("jd_text").and_then(Value::as_str).unwrap_or(""),
                &fb,
            );
            let (text, provider, model) = generate_with_sanitized_fallback(
                &payload,
                "Write a concise Markdown resume using ONLY verified_facts.",
                RemoteLlmConsent::from_env(),
            )?;
            Ok(json!({ "resume_markdown": text, "provider": provider, "model": model }))
        }
        "job_answer_question" => {
            let q = args.get("question").and_then(Value::as_str).unwrap_or("");
            let mem = load_answer_memory(&mem_p)?;
            let ans = applyforge_profile::find_matching_answer(&mem, q, "general")
                .map(|a| json!({ "answer": a.answer, "requires_confirmation": a.requires_user_confirmation }))
                .unwrap_or_else(|| json!({ "answer": null, "requires_confirmation": true }));
            Ok(ans)
        }
        "job_track_application" => {
            let status = args
                .get("status")
                .and_then(Value::as_str)
                .unwrap_or("manual_recorded");
            let upper = status.trim().to_ascii_uppercase();
            if matches!(
                upper.as_str(),
                "CONFIRMED"
                    | "SUBMISSION_ATTEMPTED"
                    | "HUMAN_SUBMISSION_APPROVAL"
                    | "APPLICATION_READY"
            ) {
                anyhow::bail!(
                    "Cannot spoof protected workflow lifecycle state '{status}' via tracking tool"
                );
            }
            let id = store.save_application(&applyforge_store::NewApplication {
                external_id: args
                    .get("external_id")
                    .and_then(Value::as_str)
                    .unwrap_or("manual"),
                platform: args
                    .get("platform")
                    .and_then(Value::as_str)
                    .unwrap_or("web_ats"),
                job_title: args
                    .get("job_title")
                    .and_then(Value::as_str)
                    .unwrap_or("Target Role"),
                company: args
                    .get("company")
                    .and_then(Value::as_str)
                    .unwrap_or("Company"),
                location: args.get("location").and_then(Value::as_str).unwrap_or(""),
                apply_url: args.get("apply_url").and_then(Value::as_str).unwrap_or(""),
                match_score: args.get("match_score").and_then(Value::as_i64).unwrap_or(0) as i32,
                status,
            })?;
            Ok(json!({ "application_id": id, "status": status }))
        }
        "job_list_applications" => {
            let limit = args.get("limit").and_then(Value::as_u64).unwrap_or(25) as usize;
            Ok(serde_json::to_value(
                store.list_applications(None, None, limit)?,
            )?)
        }
        "job_analyze" => Ok(serde_json::to_value(analyze_posting(
            &store,
            args.get("url").and_then(Value::as_str).unwrap_or(""),
            args.get("title").and_then(Value::as_str).unwrap_or(""),
            args.get("company").and_then(Value::as_str).unwrap_or(""),
            args.get("description")
                .and_then(Value::as_str)
                .unwrap_or(""),
            args.get("location").and_then(Value::as_str).unwrap_or(""),
            args.get("platform").and_then(Value::as_str).unwrap_or(""),
            args.get("requisition_id")
                .and_then(Value::as_str)
                .unwrap_or(""),
            args.get("check_liveness")
                .and_then(Value::as_bool)
                .unwrap_or(false),
        )?)?),
        "job_score" => {
            let app_id = args
                .get("application_id")
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let desc = args
                .get("description")
                .and_then(Value::as_str)
                .unwrap_or("");
            Ok(serde_json::to_value(score_application(
                &store, None, app_id, desc, None,
            )?)?)
        }
        "job_research" => Ok(serde_json::to_value(research_employer_and_save(
            &store,
            args.get("company").and_then(Value::as_str).unwrap_or(""),
            args.get("official_domain")
                .and_then(Value::as_str)
                .unwrap_or(""),
            args.get("target_role")
                .and_then(Value::as_str)
                .unwrap_or(""),
            args.get("fetch_live")
                .and_then(Value::as_bool)
                .unwrap_or(false),
        )?)?),
        "job_prepare" => {
            let app_id = args
                .get("application_id")
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let md = args
                .get("resume_markdown")
                .and_then(Value::as_str)
                .unwrap_or("");
            let cl = args
                .get("cover_letter_text")
                .and_then(Value::as_str)
                .unwrap_or("");
            let tpl = args
                .get("template")
                .and_then(Value::as_str)
                .unwrap_or("classic");
            let (paths, _b) = prepare_application_package(&store, None, app_id, md, cl, tpl)?;
            Ok(
                json!({ "resume_pdf_path": paths.resume_pdf_path, "resume_sha256": paths.resume_sha256 }),
            )
        }
        "job_verify" => {
            let app_id = args
                .get("application_id")
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let md = args
                .get("resume_markdown")
                .and_then(Value::as_str)
                .unwrap_or("");
            let cl = args
                .get("cover_letter_text")
                .and_then(Value::as_str)
                .unwrap_or("");
            Ok(serde_json::to_value(verify_and_record_application(
                &store,
                None,
                app_id,
                md,
                cl,
                &Vec::<TailoredBullet>::new(),
            )?)?)
        }
        "job_form" => {
            let app_id = args
                .get("application_id")
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let app = store
                .get_application(app_id)?
                .ok_or_else(|| anyhow::anyhow!("app not found"))?;
            let prof = load_profile(&prof_p)?;
            let mem = load_answer_memory(&mem_p)?;
            let fields: Vec<CanonicalFormField> = serde_json::from_value(
                args.get("raw_fields").cloned().unwrap_or_else(|| json!([])),
            )?;
            let plan = build_form_plan(
                &fields,
                &app.platform,
                &app.apply_url,
                prof.as_ref(),
                Some(&mem),
                app.resume_path.as_deref().unwrap_or(""),
                app.cover_letter_path.as_deref().unwrap_or(""),
            );
            Ok(serde_json::to_value(plan)?)
        }
        "job_review" => {
            let app_id = args
                .get("application_id")
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let answers = args
                .get("proposed_answers")
                .cloned()
                .unwrap_or_else(|| json!({}));
            let approve = args
                .get("approve")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            Ok(serde_json::to_value(review_and_approve_application(
                &store,
                app_id,
                &answers,
                approve,
                "mcp:job_review",
            )?)?)
        }
        _ => anyhow::bail!("Unknown tool: {name}"),
    }
}

fn handle_rpc_line(line: &str) -> Option<Value> {
    let req: Value = serde_json::from_str(line).ok()?;
    let id = req.get("id").cloned();
    let method = req.get("method").and_then(Value::as_str).unwrap_or("");
    id.as_ref()?;
    let result = match method {
        "initialize" => Ok(json!({
            "protocolVersion": "2024-11-05",
            "capabilities": { "tools": {} },
            "serverInfo": { "name": "applyforge-mcp", "version": env!("CARGO_PKG_VERSION") }
        })),
        "ping" => Ok(json!({})),
        "tools/list" => Ok(tool_definitions()),
        "tools/call" => {
            let params = req.get("params").cloned().unwrap_or_else(|| json!({}));
            let name = params.get("name").and_then(Value::as_str).unwrap_or("");
            let args = params
                .get("arguments")
                .cloned()
                .unwrap_or_else(|| json!({}));
            dispatch_tool(name, &args).map(|val| {
                json!({
                    "content": [{ "type": "text", "text": serde_json::to_string_pretty(&val).unwrap_or_default() }],
                    "isError": false
                })
            })
        }
        other => Err(anyhow::anyhow!("Method not supported: {other}")),
    };
    Some(match result {
        Ok(res) => json!({ "jsonrpc": "2.0", "id": id, "result": res }),
        Err(err) => {
            json!({ "jsonrpc": "2.0", "id": id, "error": { "code": -32000, "message": err.to_string() } })
        }
    })
}

fn main() -> Result<()> {
    let stdin = io::stdin();
    let mut stdout = io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        if let Some(resp) = handle_rpc_line(&line) {
            writeln!(stdout, "{resp}")?;
            stdout.flush()?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mcp_initializes_and_lists_17_tools() {
        let init = handle_rpc_line(r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}"#)
            .expect("resp");
        assert_eq!(init["result"]["serverInfo"]["name"], "applyforge-mcp");
        let list = handle_rpc_line(r#"{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}"#)
            .expect("resp");
        let tools = list["result"]["tools"].as_array().expect("arr");
        assert_eq!(tools.len(), 17);
        let analyze = tools
            .iter()
            .find(|t| t["name"] == "job_analyze")
            .expect("job_analyze");
        assert!(analyze["inputSchema"]["properties"]["url"].is_object());
    }
}
