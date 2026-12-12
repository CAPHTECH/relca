//! Ordered comparisons of exact objective values from an exhaustive evaluation.
use crate::{
    evaluation::{Evaluation, ObjectiveCell, ObjectiveRow, PlanStatus},
    ir::Direction,
    metrics::MetricNumber,
};
use serde::Serialize;
use std::cmp::Ordering;

#[derive(Debug, Clone, Serialize)]
pub struct Series {
    pub objective: String,
    pub direction: Direction,
    pub baseline: String,
    pub baseline_status: &'static str,
    pub baseline_value: Option<MetricNumber>,
    pub points: Vec<Point>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Point {
    pub configuration: String,
    pub status: &'static str,
    pub value: Option<MetricNumber>,
    pub delta_from_baseline: Option<String>,
    pub delta_from_previous: Option<String>,
    pub relation: Relation,
    pub reversal: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Relation {
    Better,
    Worse,
    Equal,
    Undetermined,
}

pub(super) fn collect(evaluation: &Evaluation, baseline: &str) -> Vec<Series> {
    let baseline_index = evaluation
        .plans
        .iter()
        .position(|p| p.configuration == baseline)
        .expect("baseline validated against the requested plans");
    // Evaluation records are produced in report plan order.
    evaluation
        .objectives
        .iter()
        .map(|row| build_series(row, &evaluation.plans, baseline_index))
        .collect()
}

fn build_series(row: &ObjectiveRow, plans: &[PlanStatus], baseline_index: usize) -> Series {
    let baseline = &plans[baseline_index];
    let baseline_value = exact_value(row, baseline, baseline_index);
    let mut previous_value: Option<&MetricNumber> = None;
    let mut previous_side = None;
    let points = plans
        .iter()
        .enumerate()
        .filter(|(index, _)| *index != baseline_index)
        .map(|(index, plan)| {
            let value = exact_value(row, plan, index);
            let delta_from_baseline = value
                .zip(baseline_value)
                .map(|(current, baseline)| (&current.0 - &baseline.0).to_string());
            let delta_from_previous = value
                .zip(previous_value)
                .map(|(current, previous)| (&current.0 - &previous.0).to_string());
            let relation = match value.zip(baseline_value) {
                None => Relation::Undetermined,
                Some((current, baseline)) => {
                    let order = match row.direction {
                        Direction::Minimize => baseline.cmp(current),
                        Direction::Maximize => current.cmp(baseline),
                    };
                    match order {
                        Ordering::Greater => Relation::Better,
                        Ordering::Less => Relation::Worse,
                        Ordering::Equal => Relation::Equal,
                    }
                }
            };
            let reversal = match relation {
                Relation::Better | Relation::Worse => previous_side
                    .replace(relation)
                    .is_some_and(|side| side != relation),
                Relation::Equal => false,
                Relation::Undetermined => {
                    previous_side = None;
                    false
                }
            };
            previous_value = value;
            Point {
                configuration: plan.configuration.clone(),
                status: plan.status,
                value: value.cloned(),
                delta_from_baseline,
                delta_from_previous,
                relation,
                reversal,
            }
        })
        .collect();
    Series {
        objective: row.objective.clone(),
        direction: row.direction,
        baseline: baseline.configuration.clone(),
        baseline_status: baseline.status,
        baseline_value: baseline_value.cloned(),
        points,
    }
}

fn exact_value<'a>(
    row: &'a ObjectiveRow,
    plan: &PlanStatus,
    index: usize,
) -> Option<&'a MetricNumber> {
    match row.values.get(index)? {
        ObjectiveCell::Exhaustive {
            configuration,
            lower: Some(lower),
            upper: Some(upper),
            reason: None,
            ..
        } if configuration == &plan.configuration
            && plan.status == "admissible"
            && lower == upper =>
        {
            Some(lower)
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Verdict;
    use num_rational::BigRational;
    use serde_json::json;

    #[test]
    fn differences_and_reversals_respect_order_ties_and_gaps() {
        let inputs = [
            ("better", "admissible", 1, 1),
            ("equal", "admissible", 2, 2),
            ("baseline", "admissible", 2, 2),
            ("worse", "admissible", 3, 3),
            ("range", "admissible", 1, 3),
            ("better_again", "admissible", 1, 1),
            ("excluded", "excluded", 3, 3),
            ("worse_again", "admissible", 3, 3),
        ];
        let plans = inputs.map(|(name, status, _, _)| PlanStatus {
            configuration: name.to_owned(),
            verify_verdict: Verdict::Satisfied,
            hard_verdict: Verdict::Satisfied,
            status,
            reasons: vec![],
        });
        let number = |n: i64| MetricNumber(BigRational::new(n.into(), 2.into()));
        let mut row = ObjectiveRow {
            objective: "minimize work".into(),
            direction: Direction::Minimize,
            values: inputs
                .map(|(name, _, lo, hi)| ObjectiveCell::Exhaustive {
                    configuration: name.to_owned(),
                    lower: Some(number(lo)),
                    upper: Some(number(hi)),
                    basis: Some("path_range".into()),
                    reason: None,
                })
                .to_vec(),
        };
        let series = build_series(&row, &plans, 2);
        let result = serde_json::to_value(series).unwrap();
        assert_eq!(result["baseline"], "baseline");
        assert_eq!(result["baseline_value"], "1");
        let points = result["points"].as_array().unwrap();
        let fields = |field: &str| json!(points.iter().map(|p| &p[field]).collect::<Vec<_>>());
        assert_eq!(
            fields("configuration"),
            json!([
                "better",
                "equal",
                "worse",
                "range",
                "better_again",
                "excluded",
                "worse_again"
            ])
        );
        assert_eq!(
            fields("delta_from_baseline"),
            json!(["-1/2", "0", "1/2", null, "-1/2", null, "1/2"])
        );
        assert_eq!(
            fields("delta_from_previous"),
            json!([null, "1/2", "1/2", null, null, null, null])
        );
        assert_eq!(
            fields("relation"),
            json!([
                "better",
                "equal",
                "worse",
                "undetermined",
                "better",
                "undetermined",
                "worse"
            ])
        );
        assert_eq!(
            fields("reversal"),
            json!([false, false, true, false, false, false, false])
        );
        assert_eq!(points[5]["status"], "excluded");

        row.direction = Direction::Maximize;
        let series = build_series(&row, &plans, 2);
        assert_eq!(series.points[0].relation, Relation::Worse);
        assert_eq!(series.points[2].relation, Relation::Better);
        assert!(series.points[2].reversal);

        let series = build_series(&row, &plans, 6);
        assert_eq!(series.baseline_status, "excluded");
        assert!(series.baseline_value.is_none());
        assert!(series.points.iter().all(|point| {
            point.delta_from_baseline.is_none()
                && point.relation == Relation::Undetermined
                && !point.reversal
        }));
        assert_eq!(series.points[1].delta_from_previous.as_deref(), Some("1/2"));
    }
}
