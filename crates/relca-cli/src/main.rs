use relca_core::{Verdict, compare, diag, diff, explain, mutation, report};
mod conform;
mod estimate;
mod sensitivity;

fn print_diagnostic(prefix: std::fmt::Arguments<'_>, d: &diag::Diagnostic) {
    use std::fmt::Write as _;
    let mut text = format!("{prefix}{}: {}\n", d.code, d.message);
    if let Some(detail) = &d.presentation.detail {
        if let Some(loc) = &d.presentation.location {
            writeln!(text, "  at {}:{}", loc.line, loc.column).unwrap();
        }
        writeln!(text, "  kind: {}", detail.kind.as_str()).unwrap();
        if let Some(cause) = &detail.cause {
            writeln!(text, "  cause: {cause}").unwrap();
        }
        for b in &detail.blockers {
            match b.role.as_str() {
                "excluded_edge" => write!(text, "  not counted: {}", b.role).unwrap(),
                "exit" => write!(text, "  provenance:").unwrap(),
                _ => write!(text, "  blocked by: {}", b.role).unwrap(),
            }
            if let Some(name) = &b.name {
                write!(text, " {name}").unwrap();
            }
            if let Some((first, rest)) = b.rounds.split_first() {
                write!(text, " (rounds {first}").unwrap();
                for round in rest {
                    write!(text, ", {round}").unwrap();
                }
                text.push(')');
            }
            for exit in &b.exits {
                let phase = match exit.phase {
                    relca_core::ir::LoopPhase::Body => "body",
                    relca_core::ir::LoopPhase::OnLimit => "on_limit",
                };
                write!(
                    text,
                    " in exit {} round {} {phase}",
                    exit.loop_name, exit.round
                )
                .unwrap();
                if let Some(leave) = exit.leave_site {
                    write!(text, " leave {leave}").unwrap();
                }
            }
            if let Some(loc) = &b.location {
                write!(text, " at {}:{}", loc.line, loc.column).unwrap();
            }
            text.push('\n');
        }
        writeln!(text, "  see: {}", detail.see).unwrap();
    }
    eprint!("{text}");
}

const COMMANDS: &[&str] = &[
    "check",
    "diff",
    "verify",
    "simulate",
    "compare",
    "explain",
    "mutate",
    "sensitivity",
    "conform",
    "estimate",
];

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().is_some_and(|a| a == "estimate") {
        estimate::run(&args);
    }
    if args.iter().any(|a| a == "--agency-limit-scale")
        && !matches!(
            args.first().map(String::as_str),
            Some("check" | "simulate" | "explain")
        )
    {
        eprintln!("usage: --agency-limit-scale is accepted only by check, simulate and explain");
        let result = relca_core::ledger::refusal("cli_refusal", Verdict::Invalid);
        println!(
            "{}",
            serde_json::to_string(&result).expect("argument refusal serializes")
        );
        std::process::exit(Verdict::Invalid.exit_code());
    }
    let verdict = match args.first().map(String::as_str) {
        Some("sensitivity") => std::process::exit(sensitivity::run(&args).exit_code()),
        Some("conform") => conform::run(&args),
        Some("explain") => {
            let result = match agency_flags(&args, EXPLAIN) {
                Some((path, options, scale)) => match std::fs::read_to_string(path) {
                    Ok(src) => explain::explain_with_agency_limit(
                        &src,
                        options.get("--configuration").copied(),
                        options.get("--scenario").copied(),
                        scale,
                    ),
                    Err(error) => explain::input_failure_with_selection(
                        &format!("Cannot read {path}: {error}"),
                        options.get("--configuration").copied(),
                        options.get("--scenario").copied(),
                    ),
                },
                _ => explain::argument_failure(agency_usage(&args, "explain")),
            };
            for diagnostic in &result.report.diagnostics {
                print_diagnostic(format_args!(""), diagnostic);
            }
            if !args.iter().any(|a| a == "--configuration")
                && result
                    .report
                    .diagnostics
                    .iter()
                    .any(|d| d.code == "E-CONF-0" && d.message.contains("configuration"))
            {
                eprintln!("hint: relca explain <path> --configuration NAME [--scenario NAME]");
            }
            for diagnostic in &result.explanation.diagnostics {
                print_diagnostic(format_args!("explain: "), diagnostic);
            }
            println!(
                "{}",
                serde_json::to_string(&result).expect("explain report serializes")
            );
            std::process::exit(result.report.verdict.exit_code());
        }
        Some("mutate") => {
            // Keep pre-existing refusal diagnostics byte-identical for old argv.
            let usage = if args.iter().any(|s| {
                matches!(
                    s.as_str(),
                    "--mutant-limit" | "--kinds" | "--sites" | "--configuration"
                )
            }) {
                "usage: relca mutate <path> [--set bpr-default] [--configuration NAME] [--scenario NAME] [--mutant-limit N] [--kinds k1,k2] [--sites ID1,ID2]"
            } else {
                "usage: relca mutate <path> [--set bpr-default] [--scenario NAME]"
            };
            let parsed = flags(
                &args,
                &[
                    "--set",
                    "--configuration",
                    "--scenario",
                    "--mutant-limit",
                    "--kinds",
                    "--sites",
                ],
                MUTATE,
            )
            .filter(|(_, o)| o.get("--set").is_none_or(|s| *s == "bpr-default"))
            .filter(|(_, o)| o.get("--configuration").is_none_or(|v| (CHECK.value)(v)))
            .and_then(|(path, options)| {
                let mutation_options = mutation::Options::parse(
                    options.get("--mutant-limit").copied(),
                    options.get("--kinds").copied(),
                )
                .ok()?
                .with_sites(options.get("--sites").copied())
                .ok()?
                .with_configuration(options.get("--configuration").copied());
                Some((path, options, mutation_options))
            });
            let result = match parsed {
                Some((path, options, mutation_options)) => match std::fs::read_to_string(path) {
                    Ok(src) => mutation::mutate_with_options(
                        &src,
                        "bpr-default",
                        options.get("--scenario").copied(),
                        &mutation_options,
                    ),
                    Err(error) => mutation::input_failure_with_options(
                        &format!("Cannot read {path}: {error}"),
                        options.get("--scenario").copied(),
                        &mutation_options,
                    ),
                },
                None => mutation::argument_failure(usage),
            };
            if let Some(original) = &result.original {
                for d in &original.diagnostics {
                    print_diagnostic(format_args!("original: "), d);
                }
            }
            for row in &result.mutations {
                for mutant in &row.mutants {
                    if let Some(report) = &mutant.report {
                        for d in &report.diagnostics {
                            print_diagnostic(format_args!("{}: ", mutant.id), d);
                        }
                    }
                }
            }
            for d in &result.diagnostics {
                print_diagnostic(format_args!("mutate: "), d);
            }
            println!(
                "{}",
                serde_json::to_string(&result).expect("mutation report serializes")
            );
            std::process::exit(result.verdict.exit_code());
        }
        Some("check") => {
            let result = match agency_flags(&args, CHECK) {
                Some((path, options, scale)) => match std::fs::read_to_string(path) {
                    Ok(src) => report::check_with_agency_limit(
                        &src,
                        options.get("--configuration").copied(),
                        options.get("--scenario").copied(),
                        scale,
                    ),
                    Err(error) => input_failure_selected(
                        format!("Cannot read {path}: {error}"),
                        options.get("--configuration").copied(),
                        options.get("--scenario").copied(),
                    ),
                },
                _ => input_failure(agency_usage(&args, "check").into()),
            };
            for diagnostic in &result.diagnostics {
                print_diagnostic(format_args!(""), diagnostic);
            }
            println!(
                "{}",
                serde_json::to_string(&result).expect("report serializes")
            );
            std::process::exit(result.verdict.exit_code());
        }
        Some("simulate") => {
            let result = match agency_flags(&args, SIMULATE) {
                Some((path, options, scale)) => match std::fs::read_to_string(path) {
                    Ok(src) => report::simulate_with_agency_limit(
                        &src,
                        options.get("--configuration").copied(),
                        options.get("--scenario").copied(),
                        scale,
                    ),
                    Err(error) => {
                        let mut r = report::simulation_input_failure(&format!(
                            "Cannot read {path}: {error}"
                        ));
                        r.ledger.requested(
                            options.get("--configuration").copied(),
                            options.get("--scenario").copied(),
                        );
                        report::seal_simulation(r)
                    }
                },
                _ => report::simulation_input_failure(agency_usage(&args, "simulate")),
            };
            for diagnostic in &result.diagnostics {
                print_diagnostic(format_args!(""), diagnostic);
            }
            println!(
                "{}",
                serde_json::to_string(&result).expect("simulation report serializes")
            );
            std::process::exit(result.verdict.exit_code());
        }
        Some("compare") => {
            let usage = "usage: relca compare <path> --plans A,B[,C...] --mode exhaustive|simulation [--scenario NAME] [--baseline NAME]";
            let result = if let Some(CompareArgs {
                path,
                plans,
                analysis,
                scenario,
                baseline,
            }) = compare_args(&args)
            {
                match std::fs::read_to_string(path) {
                    Ok(src) => {
                        compare::compare_with_baseline(&src, &plans, analysis, scenario, baseline)
                    }
                    Err(error) => compare::input_failure_with_scenario(
                        &format!("Cannot read {path}: {error}"),
                        &plans,
                        analysis,
                        scenario,
                    ),
                }
            } else {
                compare::argument_failure(usage)
            };
            for plan in &result.plans {
                for diagnostic in plan.report.diagnostics() {
                    print_diagnostic(
                        format_args!("configuration {}: ", plan.configuration),
                        diagnostic,
                    );
                }
            }
            for diagnostic in &result.diagnostics {
                print_diagnostic(format_args!("compare: "), diagnostic);
            }
            println!(
                "{}",
                serde_json::to_string(&result).expect("compare report serializes")
            );
            std::process::exit(result.verdict.exit_code());
        }
        Some("diff") => {
            if let Some((path, from, to, scenario)) = diff_args(&args) {
                let result = match std::fs::read_to_string(path) {
                    Ok(src) => diff::diff_with_scenario(&src, from, to, scenario),
                    Err(error) => diff::DiffReport::uncomputed(
                        diff::Side {
                            configuration: from.into(),
                            report: input_failure_selected(
                                format!("Cannot read {path}: {error}"),
                                Some(from),
                                scenario,
                            ),
                        },
                        diff::Side {
                            configuration: to.into(),
                            report: input_failure_selected(
                                format!("Cannot read {path}: {error}"),
                                Some(to),
                                scenario,
                            ),
                        },
                    ),
                };
                for (side, diagnostics) in [
                    ("from", &result.from.report.diagnostics),
                    ("to", &result.to.report.diagnostics),
                    ("diff", &result.diagnostics),
                ] {
                    for diagnostic in diagnostics {
                        print_diagnostic(format_args!("{side}: "), diagnostic);
                    }
                }
                println!(
                    "{}",
                    serde_json::to_string(&result).expect("diff report serializes")
                );
                std::process::exit(result.verdict.exit_code());
            }
            eprintln!("usage: relca diff <path> --from NAME --to NAME [--scenario NAME]");
            Verdict::Invalid
        }
        Some("verify") => {
            if args
                .get(1)
                .and_then(|path| std::fs::read_to_string(path).ok())
                .and_then(|src| relca_core::syntax::parse(&src).ok())
                .is_some_and(|m| m.uses_priority())
            {
                let r = relca_core::ledger::unsupported_with(
                    "verify",
                    "priority_feature_combination: verify backend is not connected to priority disciplines",
                    Some(("priority_feature_combination", "verify_priority")),
                );
                for d in &r.diagnostics {
                    print_diagnostic(format_args!(""), d);
                }
                println!(
                    "{}",
                    serde_json::to_string(&r).expect("priority refusal wire")
                );
                std::process::exit(r.verdict.exit_code());
            }
            eprintln!(
                "relca verify: not implemented; outside Phase 1; external backend is not connected"
            );
            Verdict::Unsupported
        }
        Some(cmd) if COMMANDS.contains(&cmd) => {
            eprintln!("relca {cmd}: not implemented");
            Verdict::Unsupported
        }
        _ => {
            eprintln!("usage: relca <{}> ...", COMMANDS.join("|"));
            Verdict::Invalid
        }
    };
    let mode = if args.first().is_some_and(|s| s == "verify") {
        "verify"
    } else {
        "cli_refusal"
    };
    let result = relca_core::ledger::refusal(mode, verdict);
    for diagnostic in &result.diagnostics {
        print_diagnostic(format_args!(""), diagnostic);
    }
    println!(
        "{}",
        serde_json::to_string(&result).expect("refusal serializes")
    );
    std::process::exit(result.verdict.exit_code());
}

/// PRE-B5 acceptance of each command's path and of its old flag values,
/// byte-compatible with the old binary (boundary review m4, ADR 0042). Only the
/// new `--scenario` value follows the new rule: nonempty, not starting with '-'.
struct Shape {
    path: fn(&str) -> bool,
    value: fn(&str) -> bool,
}

type AgencyFlags<'a> = (
    &'a str,
    std::collections::BTreeMap<&'a str, &'a str>,
    Option<usize>,
);
fn agency_flags(args: &[String], shape: Shape) -> Option<AgencyFlags<'_>> {
    let (path, options) = flags(
        args,
        &["--configuration", "--scenario", "--agency-limit-scale"],
        shape,
    )?;
    let scale = options
        .get("--agency-limit-scale")
        .map(|v| relca_core::agency::parse_limit_scale(v))
        .transpose()
        .ok()?;
    Some((path, options, scale))
}
fn agency_usage(args: &[String], command: &str) -> &'static str {
    let explicit = args.iter().any(|a| a == "--agency-limit-scale");
    match (command, explicit) {
        ("check", true) => {
            "usage: relca check <path> [--configuration NAME] [--scenario NAME] [--agency-limit-scale N]"
        }
        ("check", false) => "usage: relca check <path> [--configuration NAME] [--scenario NAME]",
        ("simulate", true) => {
            "usage: relca simulate <path> [--configuration NAME] [--scenario NAME] [--agency-limit-scale N]"
        }
        ("simulate", false) => {
            "usage: relca simulate <path> [--configuration NAME] [--scenario NAME]"
        }
        ("explain", true) => {
            "usage: relca explain <path> [--configuration NAME] [--scenario NAME] [--agency-limit-scale N]"
        }
        _ => "usage: relca explain <path> [--configuration NAME] [--scenario NAME]",
    }
}
const EXPLAIN: Shape = Shape {
    path: |p| !p.is_empty() && !p.starts_with('-'),
    value: |v| !v.is_empty() && !v.starts_with("--"),
};
const MUTATE: Shape = Shape {
    path: |p| !p.is_empty() && !p.starts_with('-'),
    value: |_| true, // --set is checked against bpr-default by the caller.
};
const CHECK: Shape = Shape {
    path: |_| true,
    value: |v| !v.starts_with("--"),
};
const SIMULATE: Shape = Shape {
    path: |p| !p.is_empty() && !p.starts_with("--"),
    value: |v| !v.is_empty() && !v.starts_with("--"),
};
const COMPARE: Shape = Shape {
    path: |p| !p.is_empty() && !p.starts_with("--"),
    value: |_| true, // --plans and --mode are validated by compare_args.
};
const DIFF: Shape = Shape {
    path: |p| !p.starts_with("--"),
    value: |v| !v.starts_with("--"),
};

fn flags<'a>(
    args: &'a [String],
    allowed: &[&str],
    shape: Shape,
) -> Option<(&'a str, std::collections::BTreeMap<&'a str, &'a str>)> {
    let path = args.get(1)?.as_str();
    if !(shape.path)(path) || !(args.len() - 2).is_multiple_of(2) {
        return None;
    }
    let mut options = std::collections::BTreeMap::new();
    for pair in args[2..].as_chunks::<2>().0 {
        let (key, value) = (pair[0].as_str(), pair[1].as_str());
        let value_ok = if key == "--scenario" {
            !value.is_empty() && !value.starts_with('-')
        } else {
            (shape.value)(value)
        };
        if !allowed.contains(&key) || !value_ok || options.insert(key, value).is_some() {
            return None;
        }
    }
    Some((path, options))
}

struct CompareArgs<'a> {
    path: &'a str,
    plans: Vec<&'a str>,
    analysis: compare::Analysis,
    scenario: Option<&'a str>,
    baseline: Option<&'a str>,
}

fn compare_args(args: &[String]) -> Option<CompareArgs<'_>> {
    let (path, options) = flags(
        args,
        &["--plans", "--mode", "--scenario", "--baseline"],
        COMPARE,
    )?;
    let plans = options.get("--plans")?;
    let mode = options.get("--mode")?;
    let plans: Vec<_> = plans.split(',').collect();
    if !compare::valid_plans(&plans) {
        return None;
    }
    let analysis = match *mode {
        "exhaustive" => compare::Analysis::Exhaustive,
        "simulation" => compare::Analysis::Simulation,
        _ => return None,
    };
    Some(CompareArgs {
        path,
        plans,
        analysis,
        scenario: options.get("--scenario").copied(),
        baseline: options.get("--baseline").copied(),
    })
}

fn diff_args(args: &[String]) -> Option<(&str, &str, &str, Option<&str>)> {
    let (path, options) = flags(args, &["--from", "--to", "--scenario"], DIFF)?;
    Some((
        path,
        options.get("--from")?,
        options.get("--to")?,
        options.get("--scenario").copied(),
    ))
}

fn input_failure(message: String) -> report::Report {
    report::seal(report::Report {
        contract_scope: Vec::new(),
        repetition: None,
        response_recovery: None,
        priority_policy: None,
        work_profiles: None,
        uncertainty: relca_core::uncertainty::Uncertainty::not_lowered(),
        resource_time: None,
        ledger: relca_core::ledger::Ledger::input_failure("exhaustive"),
        response_receipts: None,
        response_analysis: None,
        scenario: None,
        quality: None,
        metric_checks: Vec::new(),
        state_range_violations: Vec::new(),
        capability_refusals: None,
        unchecked: Vec::new(),
        actors: None,
        cut_context: report::CutContext::default(),
        via_model_paths: None,
        contest_runtime: None,
        contest_summary: None,
        obligations: None,
        metrics: None,
        responsibilities: None,
        contest_paths: None,
        case_outcomes: None,
        admission: None,
        agency: None,
        verdict: Verdict::Invalid,
        mode: report::Mode::Exhaustive,
        unit: report::Unit::Min,
        model: report::ModelMetadata {
            name: None,
            sha256: None,
        },
        cut: report::Cut::Status(report::CutStatus::Unresolved),
        assumptions: Vec::new(),
        diagnostics: vec![diag::Diagnostic {
            presentation: Default::default(),
            code: diag::E_SYN_0.into(),
            severity: diag::Severity::Error,
            message,
            span: None,
        }],
        bounds: report::Bounds {
            range_violation_stops: None,
            cases: None,
            live_tasks: None,
            clock: None,
            truncated: None,
        },
        properties: Vec::new(),
        terminals: Vec::new(),
    })
}

fn input_failure_selected(
    message: String,
    configuration: Option<&str>,
    scenario: Option<&str>,
) -> report::Report {
    let mut r = input_failure(message);
    r.ledger.requested(configuration, scenario);
    report::seal(r)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unreadable_input_retains_unknown_metadata_and_cut() {
        let report = input_failure("unreadable".into());
        assert_eq!(report.verdict, Verdict::Invalid);
        assert_eq!(
            report::fold_verdict(&report.properties, &report.diagnostics),
            report.verdict
        );
        let json = serde_json::to_value(report).unwrap();
        assert_eq!(json["cut"], "unresolved");
        assert!(json["model"]["sha256"].is_null());
        assert!(json["bounds"]["clock"].is_null());
        assert!(json["bounds"]["truncated"].is_null());
    }
}
