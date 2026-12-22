#![forbid(unsafe_code)]

use rust_decimal::{Decimal, RoundingStrategy};
use serde_json::Value;

use crate::error::{CoreError, CoreResult};

/// Parse a string into a finite `Decimal` (supporting both fixed and scientific forms).
/// Rejects empty strings, NaN, and Infinity.
pub fn parse_decimal_str(raw: &str, field_name: &str) -> CoreResult<Decimal> {
    let text = raw.trim();
    if text.is_empty() {
        return Err(CoreError::Validation(format!(
            "{field_name} cannot be empty"
        )));
    }
    let lower = text.to_ascii_lowercase();
    if matches!(
        lower.as_str(),
        "nan" | "+nan" | "-nan" | "inf" | "+inf" | "-inf" | "infinity" | "+infinity" | "-infinity"
    ) {
        return Err(CoreError::Validation(format!(
            "{field_name} must be finite"
        )));
    }
    if let Ok(d) = Decimal::from_str_exact(text) {
        return Ok(d);
    }
    if text.contains('e') || text.contains('E') {
        if let Ok(d) = Decimal::from_scientific(text) {
            return Ok(d);
        }
    }
    Err(CoreError::Validation(format!(
        "{field_name} is not a valid decimal: {raw:?}"
    )))
}

/// Parse a JSON value into a finite `Decimal` matching Python `metered/types.py::parse_decimal`.
/// Explicitly rejects booleans, null, non-finite floats, and non-numeric values.
pub fn parse_decimal(value: &Value, field_name: &str) -> CoreResult<Decimal> {
    match value {
        Value::Bool(_) => Err(CoreError::Validation(format!(
            "{field_name} cannot be boolean"
        ))),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                return Ok(Decimal::from(i));
            }
            if let Some(u) = n.as_u64() {
                return Ok(Decimal::from(u));
            }
            if let Some(f) = n.as_f64() {
                if !f.is_finite() {
                    return Err(CoreError::Validation(format!(
                        "{field_name} must be finite"
                    )));
                }
            }
            parse_decimal_str(&n.to_string(), field_name)
        }
        Value::String(s) => parse_decimal_str(s, field_name),
        _ => Err(CoreError::Validation(format!(
            "{field_name} must be numeric or string"
        ))),
    }
}

/// Parse an optional JSON value into `Option<Decimal>`.
pub fn optional_decimal(value: Option<&Value>, field_name: &str) -> CoreResult<Option<Decimal>> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) if s.trim().is_empty() => Ok(None),
        Some(v) => parse_decimal(v, field_name).map(Some),
    }
}

/// Quantize a monetary cost to 6 decimal places using banker's rounding (`ROUND_HALF_EVEN`).
pub fn quantize_cost_6dp(value: Decimal) -> Decimal {
    value.round_dp_with_strategy(6, RoundingStrategy::MidpointNearestEven)
}

/// Quantize a converted FX total to 2 decimal places using banker's rounding (`ROUND_HALF_EVEN`).
pub fn quantize_fx_2dp(value: Decimal) -> Decimal {
    value.round_dp_with_strategy(2, RoundingStrategy::MidpointNearestEven)
}

/// Format a `Decimal` canonically without scientific notation, stripping trailing zeros
/// and trailing decimal point, normalizing `-0` to `"0"` (matches Python `decimal_to_str`).
pub fn decimal_to_str(value: Decimal) -> String {
    if value.is_zero() {
        return "0".to_string();
    }
    value.normalize().to_string()
}

/// Optional wrapper around [`decimal_to_str`].
pub fn optional_decimal_to_str(value: Option<Decimal>) -> Option<String> {
    value.map(decimal_to_str)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn parse_decimal_rejects_bool_nan_inf() {
        assert!(parse_decimal(&json!(true), "x").is_err());
        assert!(parse_decimal(&json!(false), "x").is_err());
        assert!(parse_decimal(&json!("NaN"), "x").is_err());
        assert!(parse_decimal(&json!("Infinity"), "x").is_err());
        assert!(parse_decimal(&json!("-inf"), "x").is_err());
        assert!(parse_decimal(&json!(""), "x").is_err());
    }

    #[test]
    fn parse_quantize_and_format_match_python() -> CoreResult<()> {
        let tiny = parse_decimal(&json!("1e-6"), "cost")?;
        assert_eq!(decimal_to_str(tiny), "0.000001");

        let neg_zero = parse_decimal(&json!("-0.0000"), "cost")?;
        assert_eq!(decimal_to_str(neg_zero), "0");

        let two = parse_decimal(&json!("2.000"), "rate")?;
        assert_eq!(decimal_to_str(two), "2");

        // Banker's rounding (MidpointNearestEven) at 6dp and 2dp.
        let half_even_down = parse_decimal(&json!("0.0000025"), "cost")?;
        let half_even_up = parse_decimal(&json!("0.0000035"), "cost")?;
        assert_eq!(
            decimal_to_str(quantize_cost_6dp(half_even_down)),
            "0.000002"
        );
        assert_eq!(decimal_to_str(quantize_cost_6dp(half_even_up)), "0.000004");

        let fx_down = parse_decimal(&json!("12.345"), "fx")?;
        let fx_up = parse_decimal(&json!("12.355"), "fx")?;
        assert_eq!(decimal_to_str(quantize_fx_2dp(fx_down)), "12.34");
        assert_eq!(decimal_to_str(quantize_fx_2dp(fx_up)), "12.36");
        Ok(())
    }
}
