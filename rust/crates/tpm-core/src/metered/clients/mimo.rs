#![forbid(unsafe_code)]

//! Xiaomi MiMo Official balance (`/v1/platform/balance`) and daily billing
//! (`/v1/platform/billing/daily`) client.

use std::collections::HashSet;

use chrono::{DateTime, Duration, NaiveDate, Utc};

use crate::http::{HttpMethod, HttpTransport};
use crate::metered::clients::mimo_parser::{
    bill_fingerprint, check_error_envelope, mimo_next_page,
};
pub use crate::metered::clients::mimo_parser::{parse_mimo_balance, parse_mimo_daily_rows};
use crate::metered::clients::{request_json, require_json_object};
use crate::providers::models::{ProviderErrorDetail, ProviderResult};
use crate::providers::signing::rfc3986_encode;
use crate::schema::metered::MeteredAccountConfig;
use crate::schema::metered_ledger::{MeteredBalance, OfficialDailyBill};

pub const MIMO_BALANCE_URL: &str = "https://api.xiaomimimo.com/v1/platform/balance";
pub const MIMO_DAILY_BILL_URL: &str = "https://api.xiaomimimo.com/v1/platform/billing/daily";
pub const MAX_DAILY_SPAN_DAYS: i64 = 31;
pub const MAX_BILL_PAGES: usize = 20;

const SERVICE_NAME: &str = "小米 MiMo 官方";

pub struct XiaomiMiMoMeteredClient<'a, T: HttpTransport> {
    config: &'a MeteredAccountConfig,
    api_key: String,
    transport: &'a T,
    last_bills_truncated: bool,
}

impl<'a, T: HttpTransport> XiaomiMiMoMeteredClient<'a, T> {
    pub fn new(
        config: &'a MeteredAccountConfig,
        api_key: &str,
        transport: &'a T,
    ) -> ProviderResult<Self> {
        let clean = api_key.trim();
        if clean.is_empty() {
            return Err(ProviderErrorDetail::configuration(
                "小米 MiMo 按量 API Key 未配置",
            ));
        }
        Ok(Self {
            config,
            api_key: clean.to_string(),
            transport,
            last_bills_truncated: false,
        })
    }

    pub const fn last_bills_truncated(&self) -> bool {
        self.last_bills_truncated
    }

    fn headers(&self) -> Vec<(String, String)> {
        vec![
            (
                "Authorization".to_string(),
                format!("Bearer {}", self.api_key),
            ),
            ("Accept".to_string(), "application/json".to_string()),
        ]
    }

    pub fn fetch_balance(&self, now: DateTime<Utc>) -> ProviderResult<MeteredBalance> {
        let raw = request_json(
            self.transport,
            HttpMethod::Get,
            MIMO_BALANCE_URL,
            self.headers(),
            Vec::new(),
            SERVICE_NAME,
            "小米 MiMo API Key 无效（请确认使用 sk- 按量 Key，而非 tp- 套餐 Key）",
            now,
        )?;
        parse_mimo_balance(&raw, &self.config.currency, now)
    }

    pub fn fetch_daily_bills(
        &mut self,
        start_date: NaiveDate,
        end_date: NaiveDate,
        now: DateTime<Utc>,
    ) -> ProviderResult<Vec<OfficialDailyBill>> {
        self.last_bills_truncated = false;
        if end_date < start_date {
            return Ok(Vec::new());
        }
        let start_str = start_date.format("%Y-%m-%d").to_string();
        let end_str = end_date.format("%Y-%m-%d").to_string();
        let mut bills = Vec::new();
        let mut seen_fingerprints: HashSet<String> = HashSet::new();
        let mut cursor = start_date;

        while cursor <= end_date {
            let chunk_end = (cursor + Duration::days(MAX_DAILY_SPAN_DAYS - 1)).min(end_date);
            let mut page: usize = 1;
            let mut next_cursor = String::new();
            let mut seen_cursors: HashSet<String> = HashSet::new();

            for page_idx in 0..MAX_BILL_PAGES {
                let mut query_parts = vec![
                    format!("start_date={}", cursor.format("%Y-%m-%d")),
                    format!("end_date={}", chunk_end.format("%Y-%m-%d")),
                ];
                if !next_cursor.is_empty() {
                    query_parts.push(format!("cursor={}", rfc3986_encode(&next_cursor)));
                } else if page > 1 {
                    query_parts.push(format!("page={page}"));
                }
                let url = format!("{MIMO_DAILY_BILL_URL}?{}", query_parts.join("&"));
                let raw = request_json(
                    self.transport,
                    HttpMethod::Get,
                    &url,
                    self.headers(),
                    Vec::new(),
                    SERVICE_NAME,
                    "小米 MiMo 日账单查询鉴权失败",
                    now,
                )?;
                let obj = require_json_object(&raw, "小米 MiMo 日账单")?;
                check_error_envelope(
                    obj,
                    "日账单",
                    &["items", "records", "list", "daily_bills"],
                    true,
                )?;
                let page_rows = parse_mimo_daily_rows(obj, &self.config.account_id)?;
                if page_rows.is_empty() {
                    break;
                }
                let mut new_on_page = 0usize;
                for row in page_rows {
                    let fp = bill_fingerprint(&row);
                    if !seen_fingerprints.insert(fp) {
                        continue;
                    }
                    new_on_page += 1;
                    if row.date >= start_str && row.date <= end_str {
                        bills.push(row);
                    }
                }
                let (next_c, has_more) = mimo_next_page(obj, page);
                if new_on_page == 0
                    && (!has_more || next_c.is_empty() || seen_cursors.contains(&next_c))
                {
                    break;
                }
                if !has_more {
                    break;
                }
                if !next_c.is_empty() && !seen_cursors.insert(next_c.clone()) {
                    break;
                }
                if page_idx == MAX_BILL_PAGES - 1 {
                    self.last_bills_truncated = true;
                }
                next_cursor = next_c;
                page += 1;
            }
            cursor = chunk_end + Duration::days(1);
        }
        Ok(bills)
    }
}
