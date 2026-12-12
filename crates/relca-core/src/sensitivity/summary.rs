//! I12: extrema over the declared, complete finite points only. A scheduler
//! range is not a model interval; simulation CIs are never scalar extrema.
use super::input::{Mode, Target};
use crate::{metrics::MetricNumber, probability::ProbabilityRange};
use serde::{Deserialize, Serialize};
fn nullable<'de, D: serde::Deserializer<'de>, T: Deserialize<'de>>(
    d: D,
) -> Result<Option<T>, D::Error> {
    Option::deserialize(d)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Summary {
    pub id: String,
    pub point_ids: Vec<String>,
    pub points: Vec<PointReference>,
    pub kind: SummaryKind,
    pub status: SummaryStatus,
    #[serde(deserialize_with = "nullable")]
    pub reason: Option<SummaryReason>,
    #[serde(deserialize_with = "nullable")]
    pub value: Option<Extrema>,
    pub min_point_ids: Vec<String>,
    pub max_point_ids: Vec<String>,
    pub limitation: String,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Extrema {
    pub min: MetricNumber,
    pub max: MetricNumber,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PointReference {
    pub id: String,
    #[serde(deserialize_with = "nullable")]
    pub at: Option<String>,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SummaryKind {
    FinitePointExtrema,
    FiniteMeanExtrema,
    SimulationPointwise,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SummaryStatus {
    Available,
    Unavailable,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SummaryReason {
    IncompletePoints,
    SimulationPointwise,
}

pub(super) struct Input {
    pub id: String,
    pub evaluated: bool,
    pub report: Option<serde_json::Value>,
}
fn range(row: &serde_json::Value, mean: bool) -> Option<Extrema> {
    if mean {
        let v = &row["value"];
        if !v["reason"].is_null()
            || !matches!(v["basis"].as_str(), Some("exact" | "per_case_relaxation"))
        {
            return None;
        }
        let min = serde_json::from_value(v["lower"].clone()).ok()?;
        let max = serde_json::from_value(v["upper"].clone()).ok()?;
        return (min <= max).then_some(Extrema { min, max });
    }
    let p: ProbabilityRange = serde_json::from_value(row["probability"].clone()).ok()?;
    Some(Extrema {
        min: MetricNumber(p.min.0),
        max: MetricNumber(p.max.0),
    })
}

pub(super) fn collect(mode: Mode, targets: &[Target], points: &[Input]) -> Vec<Summary> {
    targets
        .iter()
        .map(|target| summarize(mode, target, points))
        .collect()
}

fn summarize(mode: Mode, target: &Target, points: &[Input]) -> Summary {
    let mean = target.kind == "mean";
    let (path, key) = if mean {
        ("/quality/means", "name")
    } else {
        ("/properties", "id")
    };
    let mut ranges = Vec::new();
    let references = points
        .iter()
        .enumerate()
        .map(|(i, p)| {
            let host = p.report.as_ref();
            let row = host
                .and_then(|h| h.pointer(path)?.as_array())
                .and_then(|rows| rows.iter().enumerate().find(|(_, q)| q[key] == target.id));
            if p.evaluated
                && host.is_some_and(|h| h["bounds"]["truncated"] == false)
                && let Some((_, q)) = row
                && let Some(value) = range(q, mean)
            {
                ranges.push((&p.id, value));
            }
            PointReference {
                id: p.id.clone(),
                at: row.map(|(j, _)| format!("/points/{i}/report{path}/{j}")),
            }
        })
        .collect();
    let complete = mode == Mode::Exhaustive && !points.is_empty() && ranges.len() == points.len();
    let value = complete.then(|| Extrema {
        min: ranges.iter().map(|(_, r)| &r.min).min().unwrap().clone(),
        max: ranges.iter().map(|(_, r)| &r.max).max().unwrap().clone(),
    });
    let mut min_point_ids = Vec::new();
    let mut max_point_ids = Vec::new();
    if let Some(v) = &value {
        for (id, r) in ranges {
            if r.min == v.min {
                min_point_ids.push(id.clone());
            }
            if r.max == v.max {
                max_point_ids.push(id.clone());
            }
        }
    }
    let kind = match mode {
        Mode::Simulation => SummaryKind::SimulationPointwise,
        Mode::Exhaustive if mean => SummaryKind::FiniteMeanExtrema,
        Mode::Exhaustive => SummaryKind::FinitePointExtrema,
    };
    let reason = if complete {
        None
    } else if mode == Mode::Simulation
        && points.iter().all(|p| {
            p.evaluated
                && p.report.as_ref().is_some_and(|r| {
                    r["bounds"]["truncated"] == false
                        && r["simulation"]["replications"].as_u64().is_some_and(|n| {
                            n > 0 && r["simulation"]["completed_replications"] == n
                        })
                })
        })
    {
        Some(SummaryReason::SimulationPointwise)
    } else {
        Some(SummaryReason::IncompletePoints)
    };
    let limitation = match kind {
        SummaryKind::FinitePointExtrema => {
            "enumerated_points_only; scheduler_endpoints_may_come_from_different_schedules; no_continuous_region_or_robust_guarantee"
        }
        SummaryKind::FiniteMeanExtrema => {
            "enumerated_points_only; bounds_may_be_per_case_relaxations; no_continuous_region_or_robust_guarantee"
        }
        SummaryKind::SimulationPointwise => {
            "pointwise_suite_adjusted_sampling_error_only; not_model_or_aleatory_width; no_continuous_region_or_robust_guarantee"
        }
    };
    Summary {
        id: target.id.clone(),
        point_ids: points.iter().map(|p| p.id.clone()).collect(),
        points: references,
        kind,
        status: if complete {
            SummaryStatus::Available
        } else {
            SummaryStatus::Unavailable
        },
        reason,
        value,
        min_point_ids,
        max_point_ids,
        limitation: limitation.into(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    const BASE: &str = include_str!("../../tests/data/sensitivity/base.relca");
    fn point(id: &str, source: &str) -> Input {
        Input {
            id: id.into(),
            evaluated: true,
            report: Some(json!(crate::report::check(source))),
        }
    }
    fn targets() -> Vec<Target> {
        vec![Target {
            kind: "probability_query".into(),
            id: "probability reached #1".into(),
        }]
    }
    #[test]
    fn finite_extrema_keep_all_sources_and_never_impute_an_unexecuted_point() {
        let mut points = vec![
            point("base", BASE),
            point(
                "high",
                include_str!("../../tests/data/sensitivity/high.relca"),
            ),
            point(
                "miss",
                include_str!("../../tests/data/sensitivity/miss.relca"),
            ),
        ];
        let s = collect(Mode::Exhaustive, &targets(), &points);
        assert_eq!(json!(s[0].value), json!({"min":"1/250","max":"1/125"}));
        assert_eq!(s[0].max_point_ids, vec!["high"]);
        assert_eq!(s[0].points.len(), 3);
        points[2].evaluated = false;
        points[2].report = None;
        let s = collect(Mode::Exhaustive, &targets(), &points);
        assert_eq!(s[0].reason, Some(SummaryReason::IncompletePoints));
        assert!(s[0].value.is_none());
        points[2] = point("cut", &BASE.replace("clock 4min", "clock 0min"));
        assert!(
            collect(Mode::Exhaustive, &targets(), &points)[0]
                .value
                .is_none()
        );
    }
}
